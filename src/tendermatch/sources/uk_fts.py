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
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterator

import requests

from ..matching import cpv_similarity
from ..models import Notice, normalise_cpv
from .cache import WindowCache

BASE_URL = "https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages"
NOTICE_URL = "https://www.find-tender.service.gov.uk/Notice/{}"
MAX_PAGES = 100  # x100 releases
log = logging.getLogger("tendermatch")

_NOTICE_ID = re.compile(r"^\d{6}-\d{4}$")


def _date(value: Any) -> date | None:
    if not value or not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _cpvs(tender: dict[str, Any]) -> list[str]:
    found: list[Any] = []
    cls = tender.get("classification") or {}
    if cls.get("scheme", "CPV").upper() == "CPV":
        found.append(cls.get("id"))
    for item in tender.get("items") or []:
        for c in [item.get("classification") or {}, *(item.get("additionalClassifications") or [])]:
            if c and c.get("scheme", "CPV").upper() == "CPV":
                found.append(c.get("id"))
    return sorted({c for c in (normalise_cpv(x) for x in found if x) if c})


def _buyer(release: dict[str, Any]) -> str:
    if (release.get("buyer") or {}).get("name"):
        return release["buyer"]["name"]
    for p in release.get("parties") or []:
        if "buyer" in (p.get("roles") or []):
            return p.get("name", "")
    return ""


def parse_release(release: dict[str, Any]) -> Notice | None:
    """Turn one OCDS release into a Notice, or None if it isn't an open tender."""
    tags = release.get("tag") or []
    if not any(t in ("tender", "tenderUpdate") for t in tags):
        return None
    tender = release.get("tender") or {}
    rid = str(release.get("id", ""))
    value = tender.get("value") or {}
    amount = value.get("amount") if value.get("currency") in (None, "", "EUR") else None
    return Notice(
        id=f"uk_fts:{release.get('ocid') or rid}",
        source="uk_fts",
        title=tender.get("title", "") or "",
        description=tender.get("description", "") or "",
        buyer=_buyer(release),
        country="GBR",
        cpv_codes=_cpvs(tender),
        published=_date(release.get("date")),
        deadline=_date((tender.get("tenderPeriod") or {}).get("endDate")),
        notice_type=",".join(tags),
        value_eur=float(amount) if isinstance(amount, (int, float)) else None,
        url=NOTICE_URL.format(rid) if _NOTICE_ID.match(rid) else "https://www.find-tender.service.gov.uk/Search",
        language="en",
        raw=release,
    )


def wanted(notice: Notice, cpv_codes: list[str]) -> bool:
    """Keep notices whose CPV codes sit under one of the requested codes."""
    return any(cpv_similarity(p, n) == 1.0 for p in cpv_codes for n in notice.cpv_codes)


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
        for release in releases:
            n = parse_release(release)
            if n:
                n.raw = {}  # keep the cache small
                latest[n.id] = n  # later releases of the same procurement win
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
