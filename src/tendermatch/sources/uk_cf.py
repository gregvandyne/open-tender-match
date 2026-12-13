"""England: Contracts Finder, via its public OCDS search API (no key needed).

Contracts Finder carries English public sector opportunities from about
£12,000 (central government) and £30,000 (wider public sector), so it holds
the many smaller contracts that never reach Find a Tender. Docs:
https://www.contractsfinder.service.gov.uk/apidocumentation
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

import requests

from ..models import Notice
from . import ocds
from .cache import WindowCache

BASE_URL = "https://www.contractsfinder.service.gov.uk/Published/Notices/OCDS/Search"
NOTICE_URL = "https://www.contractsfinder.service.gov.uk/Notice/{}"
MAX_PAGES = 60  # x100 releases
log = logging.getLogger("tendermatch")
_GUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)


def _url(release: dict[str, Any]) -> str:
    m = _GUID.search(str(release.get("ocid") or release.get("id") or ""))
    return NOTICE_URL.format(m.group(0)) if m else "https://www.contractsfinder.service.gov.uk/Search"


def parse_release(release: dict[str, Any]) -> Notice | None:
    return ocds.parse_release(release, "uk_cf", _url)


def load(days: int, session: requests.Session | None = None, timeout: float = 30.0) -> list[Notice]:
    http = session or requests.Session()
    since = datetime.now(timezone.utc) - timedelta(days=days)
    url: str | None = BASE_URL
    params: dict[str, Any] | None = {
        "publishedFrom": since.strftime("%Y-%m-%dT%H:%M:%S"),
        "stages": "tender",
        "limit": 100,
    }
    latest: dict[str, Notice] = {}
    pages = seen = 0
    while url and pages < MAX_PAGES:
        resp = http.get(url, params=params, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
        pages += 1
        releases = ocds.releases_in(data)
        seen += len(releases)
        latest.update(ocds.keep_latest(parse_release(r) for r in releases))
        if pages == 1 and releases and not latest:
            ocds.describe_unparsed("Contracts Finder", releases)
        nxt = (data.get("links") or {}).get("next") if isinstance(data, dict) else None
        url = nxt if releases and nxt != url else None
        params = None
    if url:
        log.warning("Contracts Finder: stopped after %d pages; older notices may be missing", pages)
    log.info("Contracts Finder: %d open tenders from %d releases in the last %d days (%d pages)",
             len(latest), seen, days, pages)
    return list(latest.values())


CACHE = WindowCache(load)


def fetch(cpv_codes: list[str], days: int = 3, countries: list[str] | None = None, limit: int = 250,
          session: requests.Session | None = None, timeout: float = 30.0) -> Iterator[Notice]:
    if countries and "GBR" not in countries:
        return
    notices = load(days, session, timeout) if session is not None else CACHE.get(days)
    yield from [n for n in notices if ocds.wanted(n, cpv_codes)][:limit]
