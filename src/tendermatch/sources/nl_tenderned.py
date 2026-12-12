"""Netherlands: TenderNed, the Dutch government's tender platform.

Most Dutch public tenders, including many below the EU thresholds that never
reach TED, are published on TenderNed. This source reads the public JSON
publication feed that the TenderNed website uses (no key needed). That feed
isn't formally documented, so parsing is tolerant and the base URL can be
overridden with ``TENDERMATCH_TENDERNED_URL``. If TenderNed changes it,
please open an issue.

The list feed carries titles, buyers and dates but no CPV codes or closing
dates, so for each new call for tender in the window this source also reads
the publication's detail record (in parallel, with a cap). Awards, prior
information notices and market consultations are skipped before that step.
"""

from __future__ import annotations

import logging
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from typing import Any, Iterator

import requests

from ..models import Notice, normalise_cpv
from .uk_fts import wanted

BASE_URL = os.environ.get(
    "TENDERMATCH_TENDERNED_URL",
    "https://www.tenderned.nl/papi/tenderned-rs-tns/v2/publicaties",
)
NOTICE_URL = "https://www.tenderned.nl/aankondigingen/overzicht/{}"
PAGE_SIZE = 100
MAX_PAGES = 20
MAX_DETAILS = 250  # detail requests per fetch
DETAIL_WORKERS = 8

# Publication types that are not open calls for tender (Dutch labels).
SKIP_TYPES = ("gegund", "vooraankondiging", "marktconsultatie", "vroegtijdige beëindiging")

log = logging.getLogger("tendermatch")
_CPV_IN_TEXT = re.compile(r"\b(\d{8})(?:-\d)?\b")


def _date(value: Any) -> date | None:
    if not value or not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _text(value: Any) -> str:
    if isinstance(value, dict):
        return str(value.get("omschrijving") or value.get("description") or value.get("code") or "")
    return str(value or "")


def _walk(obj: Any, key_test, depth: int = 0) -> Iterator[Any]:
    """Yield values of every key (at any depth) whose lower-cased name passes key_test."""
    if depth > 8:
        return
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str) and key_test(k.lower()):
                yield v
            yield from _walk(v, key_test, depth + 1)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk(v, key_test, depth + 1)


def find_cpvs(detail: dict[str, Any]) -> list[str]:
    codes: set[str] = set()
    for value in _walk(detail, lambda k: "cpv" in k):
        for m in _CPV_IN_TEXT.finditer(str(value)):
            code = normalise_cpv(m.group(1))
            if code:
                codes.add(code)
    return sorted(codes)


def find_deadline(detail: dict[str, Any]) -> date | None:
    """The tender's closing date. Prefer ``sluitingsDatum`` itself over related dates
    such as ``sluitingsDatumMarktconsultatie`` (market consultation)."""
    for value in _walk(detail, lambda k: k == "sluitingsdatum"):
        d = _date(value) if isinstance(value, str) else None
        if d:
            return d
    for value in _walk(detail, lambda k: ("sluiting" in k and "marktconsultatie" not in k)
                       or k in ("deadline", "closingdate")):
        d = _date(value) if isinstance(value, str) else None
        if d:
            return d
    return None


def is_call_for_tender(item: dict[str, Any]) -> bool:
    kind = _text(item.get("typePublicatie")).lower()
    return not any(word in kind for word in SKIP_TYPES)


def parse_item(item: dict[str, Any], detail: dict[str, Any] | None = None) -> Notice | None:
    """Build a Notice from a list item plus its detail record (which has CPV and deadline)."""
    detail = detail or {}
    pid = str(item.get("publicatieId") or item.get("id") or "")
    if not pid:
        return None
    deadline = find_deadline(detail) or find_deadline(item)
    if deadline is None:
        return None
    link = item.get("link")
    url = link if isinstance(link, str) and link.startswith("https://") else NOTICE_URL.format(pid)
    return Notice(
        id=f"nl_tenderned:{pid}",
        source="nl_tenderned",
        title=_text(item.get("aanbestedingNaam") or detail.get("aanbestedingNaam")),
        description=_text(item.get("opdrachtBeschrijving") or detail.get("opdrachtBeschrijving")),
        buyer=_text(item.get("opdrachtgeverNaam") or detail.get("opdrachtgeverNaam")),
        country="NLD",
        cpv_codes=find_cpvs(detail) or find_cpvs(item),
        published=_date(item.get("publicatieDatum")),
        deadline=deadline,
        notice_type=_text(item.get("typePublicatie")),
        url=url,
        language="nl",
        raw={"list": item, "detail": detail},
    )


def _get_json(http, url: str, timeout: float, params: dict | None = None) -> Any:
    resp = http.get(url, params=params, timeout=timeout, headers={"Accept": "application/json"})
    resp.raise_for_status()
    return resp.json()


def _candidates(http, since: date, timeout: float) -> list[dict[str, Any]]:
    """Calls for tender published since ``since`` from the (newest-first) list feed."""
    out: list[dict[str, Any]] = []
    for page in range(MAX_PAGES):
        data = _get_json(http, BASE_URL, timeout, {"page": page, "size": PAGE_SIZE})
        items = data.get("content") if isinstance(data, dict) else data
        if not items:
            break
        oldest = None
        for item in items:
            published = _date(item.get("publicatieDatum"))
            if published:
                oldest = published if oldest is None else min(oldest, published)
            if published and published < since:
                continue
            if is_call_for_tender(item):
                out.append(item)
        if (oldest and oldest < since) or (isinstance(data, dict) and data.get("last") is True):
            break
    return out


def fetch(
    cpv_codes: list[str],
    days: int = 3,
    countries: list[str] | None = None,
    limit: int = 250,
    session: requests.Session | None = None,
    timeout: float = 30.0,
) -> Iterator[Notice]:
    if countries and "NLD" not in countries:
        return
    http = session or requests.Session()
    candidates = _candidates(http, date.today() - timedelta(days=days), timeout)
    if len(candidates) > MAX_DETAILS:
        log.warning("TenderNed: %d calls for tender in window, reading the newest %d",
                    len(candidates), MAX_DETAILS)
        candidates = candidates[:MAX_DETAILS]

    def detail(item: dict[str, Any]) -> dict[str, Any]:
        pid = item.get("publicatieId")
        try:
            d = _get_json(http, f"{BASE_URL}/{pid}", timeout)
            return d if isinstance(d, dict) else {}
        except (requests.RequestException, ValueError):
            return {}

    with ThreadPoolExecutor(max_workers=DETAIL_WORKERS) as pool:
        details = list(pool.map(detail, candidates))

    kept = no_cpv = 0
    for item, d in zip(candidates, details):
        n = parse_item(item, d)
        if n is None:
            continue
        if not n.cpv_codes:
            no_cpv += 1
            continue
        if wanted(n, cpv_codes):
            kept += 1
            yield n
            if kept >= limit:
                break
    log.info("TenderNed: %d calls for tender in window, %d without CPV codes, %d kept",
             len(candidates), no_cpv, kept)
    if candidates and details and not any(details):
        log.warning("TenderNed: no detail records could be read")
    elif details and details[0]:
        log.info("TenderNed detail keys: %s", sorted(details[0])[:30])
