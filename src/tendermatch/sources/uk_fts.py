"""UK Find a Tender Service (FTS), via its public OCDS API.

Since 2021 UK public tenders above the thresholds are published here instead
of on TED. The API serves Open Contracting Data Standard (OCDS) release
packages and needs no key. Docs:
https://www.find-tender.service.gov.uk/Developer/Documentation

The API can't filter by CPV code, so this source pages through recently
updated tender-stage releases and filters them locally.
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

BASE_URL = "https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages"
NOTICE_URL = "https://www.find-tender.service.gov.uk/Notice/{}"
MAX_PAGES = 100  # x100 releases
log = logging.getLogger("tendermatch")

_NOTICE_ID = re.compile(r"^\d{6}-\d{4}$")


def _url(release: dict[str, Any]) -> str:
    rid = str(release.get("id", ""))
    return NOTICE_URL.format(rid) if _NOTICE_ID.match(rid) else "https://www.find-tender.service.gov.uk/Search"


def parse_release(release: dict[str, Any]) -> Notice | None:
    """Turn one OCDS release into a Notice, or None if it isn't an open tender."""
    return ocds.parse_release(release, "uk_fts", _url)


wanted = ocds.wanted


def load(days: int, session: requests.Session | None = None, timeout: float = 30.0) -> list[Notice]:
    """All open tenders updated in the last ``days`` days, any CPV code (latest release per procurement)."""
    http = session or requests.Session()
    since = datetime.now(timezone.utc) - timedelta(days=days)
    url: str | None = BASE_URL
    params: dict[str, Any] | None = {
        "updatedFrom": since.strftime("%Y-%m-%dT%H:%M:%S"),
        "stages": "tender",
        "limit": 100,
    }
    latest: dict[str, Notice] = {}
    pages = 0
    while url and pages < MAX_PAGES:
        resp = http.get(url, params=params, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
        pages += 1
        releases = data.get("releases") or []
        latest.update(ocds.keep_latest(parse_release(r) for r in releases))
        url = (data.get("links") or {}).get("next") if releases else None
        params = None  # the next link carries its own query string
    if url:
        log.warning("Find a Tender: stopped after %d pages; the newest notices may be missing", pages)
    log.info("Find a Tender: %d open tenders in the last %d days (%d pages)", len(latest), days, pages)
    return list(latest.values())


CACHE = WindowCache(load)


def fetch(
    cpv_codes: list[str],
    days: int = 3,
    countries: list[str] | None = None,
    limit: int = 250,
    session: requests.Session | None = None,
    timeout: float = 30.0,
) -> Iterator[Notice]:
    if countries and "GBR" not in countries:
        return
    notices = load(days, session, timeout) if session is not None else CACHE.get(days)
    yield from [n for n in notices if wanted(n, cpv_codes)][:limit]
