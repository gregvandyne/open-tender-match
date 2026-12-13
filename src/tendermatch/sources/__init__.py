"""Notice sources and a combined fetcher that queries them in parallel.

Each source module exposes ``fetch(cpv_codes, days, countries, limit)`` and
returns nothing when the requested countries exclude it. National portals
whose APIs can't filter by CPV keep a CPV-independent cache (see cache.py)
that ``warm()`` refreshes in the background.
"""

from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from ..models import Notice

log = logging.getLogger("tendermatch")

# Shared pool: a source that outlives a request's time budget keeps running here
# and fills its cache for the next search.
_POOL = ThreadPoolExecutor(max_workers=10, thread_name_prefix="source")
DEFAULT_BUDGET = 60.0  # seconds to wait for all sources


@dataclass(frozen=True)
class SourceInfo:
    label: str
    country: str | None  # None: multi-country (TED)
    scope: str  # what this portal adds, shown on the coverage map
    site: str


SOURCE_INFO: dict[str, SourceInfo] = {
    "ted": SourceInfo("TED (EU)", None,
                      "Tenders above the EU thresholds from every EU and EEA country", "https://ted.europa.eu"),
    "uk_fts": SourceInfo("Find a Tender (UK)", "GBR",
                         "UK tenders above the procurement thresholds", "https://www.find-tender.service.gov.uk"),
    "uk_cf": SourceInfo("Contracts Finder (England)", "GBR",
                        "Smaller English contracts, from about £12,000", "https://www.contractsfinder.service.gov.uk"),
    "uk_pcs": SourceInfo("Public Contracts Scotland", "GBR",
                         "Scottish public contracts of every size", "https://www.publiccontractsscotland.gov.uk"),
    "uk_s2w": SourceInfo("Sell2Wales", "GBR",
                         "Welsh public contracts of every size", "https://www.sell2wales.gov.wales"),
    "nl_tenderned": SourceInfo("TenderNed (NL)", "NLD",
                               "Dutch tenders, including many below the EU thresholds", "https://www.tenderned.nl"),
    "de_bkms": SourceInfo("Bekanntmachungsservice (DE)", "DEU",
                          "German federal, state and municipal tenders, including below the EU thresholds",
                          "https://oeffentlichevergabe.de"),
    "es_placsp": SourceInfo("Contratación del Sector Público (ES)", "ESP",
                            "Spanish state, regional and local tenders, most below the EU thresholds",
                            "https://contrataciondelsectorpublico.gob.es"),
    "pl_bzp": SourceInfo("BZP e-Zamówienia (PL)", "POL",
                         "Polish tenders below the EU thresholds", "https://ezamowienia.gov.pl"),
}

# Kept for callers that only need the label and country.
SOURCES: dict[str, tuple[str, str | None]] = {k: (v.label, v.country) for k, v in SOURCE_INFO.items()}

# Countries TED doesn't cover (since Brexit, UK tenders are on Find a Tender).
NOT_ON_TED = {"GBR"}


def _module_fetch(name: str) -> Callable[..., Iterable[Notice]]:
    return {
        "ted": ted.fetch,
        "uk_fts": uk_fts.fetch,
        "uk_cf": uk_cf.fetch,
        "uk_pcs": proactis.SCOTLAND.fetch,
        "uk_s2w": proactis.WALES.fetch,
        "nl_tenderned": nl_tenderned.fetch,
        "de_bkms": de_bkms.fetch,
        "es_placsp": es_placsp.fetch,
        "pl_bzp": pl_bzp.fetch,
    }[name]


def caches() -> dict[str, Any]:
    """The CPV-independent cache of each national source."""
    return {
        "uk_fts": uk_fts.CACHE,
        "uk_cf": uk_cf.CACHE,
        "uk_pcs": proactis.SCOTLAND.CACHE,
        "uk_s2w": proactis.WALES.CACHE,
        "nl_tenderned": nl_tenderned.CACHE,
        "de_bkms": de_bkms.CACHE,
        "es_placsp": es_placsp.CACHE,
        "pl_bzp": pl_bzp.CACHE,
    }


@dataclass
class FetchResult:
    notices: list[Notice] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)  # source -> notices kept
    errors: dict[str, str] = field(default_factory=dict)  # source -> message
    duplicates: int = 0


def relevant_sources(countries: list[str] | None, names: Iterable[str] = SOURCES) -> list[str]:
    out = []
    for name in names:
        country = SOURCES[name][1]
        if country is None:
            # TED: skip if the user only picked countries TED doesn't cover
            if countries and all(c in NOT_ON_TED for c in countries):
                continue
        elif countries and country not in countries:
            continue
        out.append(name)
    return out


_WORDS = re.compile(r"[^\w]+")


def _dedupe_key(n: Notice) -> tuple[str, str, str]:
    title = _WORDS.sub(" ", n.title.lower()).strip()[:90]
    return n.country, title, _WORDS.sub(" ", n.buyer.lower()).strip()[:40]


def dedupe(notices: list[Notice]) -> tuple[list[Notice], int]:
    """Drop the same tender published on two portals (e.g. TED and a national portal).

    The copy with a closing date and more CPV codes wins, so the result keeps
    the most useful record. Notices without a title are never merged.
    """
    best: dict[tuple[str, str, str], Notice] = {}
    out: list[Notice] = []
    for n in notices:
        key = _dedupe_key(n)
        if not key[1]:
            out.append(n)
            continue
        cur = best.get(key)
        if cur is None or (n.deadline is not None, len(n.cpv_codes)) > (cur.deadline is not None, len(cur.cpv_codes)):
            best[key] = n
    merged = out + list(best.values())
    return merged, len(notices) - len(merged)


def fetch_all(
    cpv_codes: list[str],
    days: int = 3,
    countries: list[str] | None = None,
    limit: int = 250,
    names: Iterable[str] = SOURCES,
    fetchers: dict[str, Callable[..., Iterable[Notice]]] | None = None,
    budget: float = DEFAULT_BUDGET,
) -> FetchResult:
    """Fetch from every relevant source in parallel. One failing source doesn't fail the rest."""
    chosen = relevant_sources(countries, names)
    result = FetchResult()

    def run(name: str) -> tuple[str, list[Notice] | Exception]:
        fn = (fetchers or {}).get(name) or _module_fetch(name)
        ted_countries = [c for c in countries or [] if c not in NOT_ON_TED] or None
        try:
            return name, list(fn(cpv_codes, days=days,
                                 countries=ted_countries if name == "ted" else countries, limit=limit))
        except Exception as exc:  # network errors, changed formats, ...
            log.exception("Source %s failed", name)
            return name, exc

    futures = {_POOL.submit(run, name): name for name in chosen}
    done, pending = wait(futures, timeout=budget)
    collected: list[Notice] = []
    for fut in sorted(done, key=lambda f: chosen.index(futures[f])):
        name, outcome = fut.result()
        if isinstance(outcome, Exception):
            result.errors[name] = f"{SOURCES[name][0]} is unavailable right now"
        else:
            result.counts[name] = len(outcome)
            collected.extend(outcome)
            log.info("Source %s: %d notices", name, len(outcome))
    for fut in pending:
        name = futures[fut]
        result.errors[name] = f"{SOURCES[name][0]} is still loading, search again in a minute"
        log.warning("Source %s exceeded the %.0fs budget", name, budget)
    result.notices, result.duplicates = dedupe(collected)
    return result


# Imported eagerly (not inside worker threads) so parallel fetches never see a
# half-initialised module.
from . import de_bkms, es_placsp, nl_tenderned, pl_bzp, proactis, ted, uk_cf, uk_fts  # noqa: E402


def cache_status() -> dict[str, dict[str, Any]]:
    """Per national source: whether its cache is loaded and how many open tenders it holds."""
    out = {}
    for name, cache in caches().items():
        out[name] = cache.status()
    return out


def warm(days: int = 30) -> None:
    """Load the CPV-independent caches so searches don't wait for them (in parallel)."""
    def one(name: str, cache: Any) -> None:
        try:
            cache.refresh(days)
        except Exception:
            cache.mark_failed()
            log.exception("Warming %s failed", name)

    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="warm") as pool:
        list(pool.map(lambda item: one(*item), caches().items()))
