"""Notice sources and a combined fetcher that queries them in parallel.

Each source module exposes ``fetch(cpv_codes, days, countries, limit)`` and
returns nothing when the requested countries exclude it.
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, Iterable

from ..models import Notice

log = logging.getLogger("tendermatch")

# name -> (label, country it covers or None for multi-country, module path)
SOURCES: dict[str, tuple[str, str | None]] = {
    "ted": ("TED (EU)", None),
    "uk_fts": ("Find a Tender (UK)", "GBR"),
    "nl_tenderned": ("TenderNed (NL)", "NLD"),
}


def _module_fetch(name: str) -> Callable[..., Iterable[Notice]]:
    return {"ted": ted.fetch, "uk_fts": uk_fts.fetch, "nl_tenderned": nl_tenderned.fetch}[name]


@dataclass
class FetchResult:
    notices: list[Notice] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)  # source -> notices kept
    errors: dict[str, str] = field(default_factory=dict)  # source -> message


def relevant_sources(countries: list[str] | None, names: Iterable[str] = SOURCES) -> list[str]:
    out = []
    for name in names:
        country = SOURCES[name][1]
        if country is None:
            # TED: skip if the user only picked countries TED doesn't cover here
            if countries and all(c == "GBR" for c in countries):
                continue
        elif countries and country not in countries:
            continue
        out.append(name)
    return out


def fetch_all(
    cpv_codes: list[str],
    days: int = 3,
    countries: list[str] | None = None,
    limit: int = 250,
    names: Iterable[str] = SOURCES,
    fetchers: dict[str, Callable[..., Iterable[Notice]]] | None = None,
) -> FetchResult:
    """Fetch from every relevant source in parallel. One failing source doesn't fail the rest."""
    chosen = relevant_sources(countries, names)
    result = FetchResult()

    def run(name: str) -> tuple[str, list[Notice] | Exception]:
        fn = (fetchers or {}).get(name) or _module_fetch(name)
        ted_countries = [c for c in countries or [] if c != "GBR"] or None
        try:
            return name, list(fn(cpv_codes, days=days,
                                 countries=ted_countries if name == "ted" else countries, limit=limit))
        except Exception as exc:  # network errors, changed formats, ...
            log.exception("Source %s failed", name)
            return name, exc

    with ThreadPoolExecutor(max_workers=max(1, len(chosen))) as pool:
        for name, outcome in pool.map(run, chosen):
            if isinstance(outcome, Exception):
                result.errors[name] = f"{SOURCES[name][0]} is unavailable right now"
            else:
                result.counts[name] = len(outcome)
                result.notices.extend(outcome)
                log.info("Source %s: %d notices", name, len(outcome))
    return result


# Imported eagerly (not inside worker threads) so parallel fetches never see a
# half-initialised module.
from . import nl_tenderned, ted, uk_fts  # noqa: E402
