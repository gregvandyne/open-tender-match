"""UK Find a Tender Service (FTS), via its public OCDS API.

Since 2021 UK public tenders above the thresholds are published here instead
of on TED. The API serves Open Contracting Data Standard (OCDS) release
packages and needs no key. Docs:
https://www.find-tender.service.gov.uk/Developer/Documentation

The API can't filter by CPV code, so this source pages through recently
updated tender-stage releases and filters them locally.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterator

import requests

from ..matching import cpv_similarity
from ..models import Notice, normalise_cpv

BASE_URL = "https://www.find-tender.service.gov.uk/api/1.0/ocdsReleasePackages"
NOTICE_URL = "https://www.find-tender.service.gov.uk/Notice/{}"
MAX_PAGES = 30  # x100 releases; keeps a 30-day search bounded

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
    http = session or requests.Session()
    since = datetime.now(timezone.utc) - timedelta(days=days)
    url: str | None = BASE_URL
    params: dict[str, Any] | None = {
        "updatedFrom": since.strftime("%Y-%m-%dT%H:%M:%S"),
        "stages": "tender",
        "limit": 100,
    }
    latest: dict[str, Notice] = {}
    for _ in range(MAX_PAGES):
        if not url:
            break
        resp = http.get(url, params=params, timeout=timeout)
        resp.raise_for_status()
        data = resp.json()
        for release in data.get("releases") or []:
            n = parse_release(release)
            if n and wanted(n, cpv_codes):
                latest[n.id] = n  # later releases of the same procurement win
        url = (data.get("links") or {}).get("next")
        params = None  # the next link carries its own query string
        if not data.get("releases"):
            break
    yield from list(latest.values())[:limit]
