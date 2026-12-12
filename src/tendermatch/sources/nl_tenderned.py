"""Netherlands: TenderNed, the Dutch government's tender platform.

Most Dutch public tenders, including many below the EU thresholds that never
reach TED, are published on TenderNed. This source reads the public JSON
publication feed that the TenderNed website uses (no key needed). That feed
isn't formally documented, so parsing is tolerant and the base URL can be
overridden with ``TENDERMATCH_TENDERNED_URL``. If TenderNed changes it,
please open an issue.

Only publications with a closing date (open calls for tender) are kept, and
CPV filtering happens locally.
"""

from __future__ import annotations

import logging
import os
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
log = logging.getLogger("tendermatch")
PAGE_SIZE = 100
MAX_PAGES = 20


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


def _cpvs(item: dict[str, Any]) -> list[str]:
    raw = item.get("cpvCodes") or item.get("cpvCode") or []
    if not isinstance(raw, list):
        raw = [raw]
    codes = []
    for c in raw:
        codes.append(c.get("code") if isinstance(c, dict) else c)
    return sorted({x for x in (normalise_cpv(c) for c in codes if c) if x})


def parse_item(item: dict[str, Any]) -> Notice | None:
    deadline = _date(item.get("sluitingsDatum") or item.get("sluitingsdatum"))
    if deadline is None:
        return None  # awards, corrections and market consultations have no closing date
    pid = str(item.get("publicatieId") or item.get("id") or "")
    if not pid:
        return None
    return Notice(
        id=f"nl_tenderned:{pid}",
        source="nl_tenderned",
        title=_text(item.get("aanbestedingNaam") or item.get("titel")),
        description=_text(item.get("opdrachtBeschrijving") or item.get("beschrijving")),
        buyer=_text(item.get("opdrachtgeverNaam") or item.get("opdrachtgever")),
        country="NLD",
        cpv_codes=_cpvs(item),
        published=_date(item.get("publicatieDatum")),
        deadline=deadline,
        notice_type=_text(item.get("typePublicatie")),
        url=NOTICE_URL.format(pid),
        language="nl",
        raw=item,
    )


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
    since = date.today() - timedelta(days=days)
    kept = 0
    for page in range(MAX_PAGES):
        resp = http.get(BASE_URL, params={"page": page, "size": PAGE_SIZE}, timeout=timeout,
                        headers={"Accept": "application/json"})
        resp.raise_for_status()
        data = resp.json()
        items = data.get("content") if isinstance(data, dict) else data
        if page == 0:
            # Shape diagnostics: the feed is undocumented, so log what it returned.
            first = items[0] if isinstance(items, list) and items else None
            log.info("TenderNed page 0: top-level=%s items=%s first-item-keys=%s",
                     sorted(data)[:15] if isinstance(data, dict) else type(data).__name__,
                     len(items) if isinstance(items, list) else None,
                     sorted(first)[:25] if isinstance(first, dict) else None)
        if not items:
            return
        oldest = None
        for item in items:
            published = _date(item.get("publicatieDatum"))
            if published:
                oldest = published if oldest is None else min(oldest, published)
            if published and published < since:
                continue
            n = parse_item(item)
            if n and wanted(n, cpv_codes):
                yield n
                kept += 1
                if kept >= limit:
                    return
        if oldest and oldest < since:
            return  # feed is newest first; we've gone past the window
        if isinstance(data, dict) and data.get("last") is True:
            return
