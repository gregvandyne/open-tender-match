"""Scotland and Wales: Public Contracts Scotland and Sell2Wales.

Both portals run on the same platform and expose the same open API (no key
needed): ``/v1/Notices?dateFrom=mm-yyyy&noticeType=2&outputType=0`` returns
a month of contract notices as OCDS. They carry Scottish and Welsh public
sector contracts of every size. Docs:
https://api.publiccontractsscotland.gov.uk/v1 and https://api.sell2wales.gov.wales/v1
"""

from __future__ import annotations

import logging
import re
from datetime import date, timedelta
from typing import Any, Callable, Iterator

import requests

from ..models import Notice
from . import ocds, tls
from .cache import WindowCache

log = logging.getLogger("tendermatch")
_NOTICE_ID = re.compile(r"^[A-Z]{3}\d{5,7}$")


def months_back(days: int, today: date | None = None) -> list[str]:
    """``mm-yyyy`` for every month the last ``days`` days touch, newest first."""
    today = today or date.today()
    start = today - timedelta(days=days)
    out, y, m = [], today.year, today.month
    while (y, m) >= (start.year, start.month):
        out.append(f"{m:02d}-{y}")
        y, m = (y, m - 1) if m > 1 else (y - 1, 12)
    return out


class Portal:
    def __init__(self, name: str, label: str, api: str, site: str):
        self.name, self.label, self.api, self.site = name, label, api, site
        self.CACHE = WindowCache(self.load)

    def url(self, release: dict[str, Any]) -> str:
        for candidate in (release.get("id"), (release.get("tender") or {}).get("id")):
            rid = str(candidate or "").strip()
            if _NOTICE_ID.match(rid):
                return f"{self.site}/search/show/search_view.aspx?ID={rid}"
        return ocds.first_document_url(release) or f"{self.site}/search/search_mainpage.aspx"

    def parse_release(self, release: dict[str, Any]) -> Notice | None:
        return ocds.parse_release(release, self.name, self.url, require_tender_tag=False)

    def load(self, days: int, session: requests.Session | None = None, timeout: float = 45.0) -> list[Notice]:
        http = session or requests.Session()
        latest: dict[str, Notice] = {}
        seen = 0
        for month in months_back(days):
            resp = tls.get(http, f"{self.api}/v1/Notices",
                           params={"dateFrom": month, "noticeType": 2, "outputType": 0}, timeout=timeout)
            resp.raise_for_status()
            releases = ocds.releases_in(resp.json())
            seen += len(releases)
            before = len(latest)
            latest.update(ocds.keep_latest(self.parse_release(r) for r in releases))
            if releases and len(latest) == before:
                ocds.describe_unparsed(self.label, releases)
        log.info("%s: %d contract notices from %d releases in the last %d days", self.label, len(latest), seen, days)
        return list(latest.values())

    def fetch(self, cpv_codes: list[str], days: int = 3, countries: list[str] | None = None, limit: int = 250,
              session: requests.Session | None = None) -> Iterator[Notice]:
        if countries and "GBR" not in countries:
            return
        notices = self.load(days, session) if session is not None else self.CACHE.get(days)
        since = date.today() - timedelta(days=days)
        notices = [n for n in notices if n.published is None or n.published >= since]
        yield from [n for n in notices if ocds.wanted(n, cpv_codes)][:limit]


SCOTLAND = Portal("uk_pcs", "Public Contracts Scotland", "https://api.publiccontractsscotland.gov.uk",
                  "https://www.publiccontractsscotland.gov.uk")
WALES = Portal("uk_s2w", "Sell2Wales", "https://api.sell2wales.gov.wales", "https://www.sell2wales.gov.wales")

fetch_scotland: Callable[..., Iterator[Notice]] = SCOTLAND.fetch
fetch_wales: Callable[..., Iterator[Notice]] = WALES.fetch
