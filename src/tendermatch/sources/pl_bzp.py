"""Poland: Biuletyn Zamówień Publicznych (BZP) on the e-Zamówienia platform.

BZP is where Polish contracting authorities publish tenders below the EU
thresholds (above them they go to TED). The platform's notice board API is
open for reading without registration. Its format isn't formally
documented, so parsing is tolerant and the base URL can be overridden with
``TENDERMATCH_BZP_URL``.
"""

from __future__ import annotations

import logging
import os
import re
import time
from datetime import date, timedelta
from typing import Any, Iterator

import requests

from ..models import Notice, normalise_cpv
from . import ocds
from .cache import WindowCache

BASE_URL = os.environ.get("TENDERMATCH_BZP_URL", "https://ezamowienia.gov.pl/mo-board/api/v1/notice")
NOTICE_URL = "https://ezamowienia.gov.pl/mo-client-board/bzp/notice-details/id/{}"
SEARCH_URL = "https://ezamowienia.gov.pl/mo-client-board/bzp/list"
PAGE_SIZE = 500
MAX_PAGES_PER_DAY = 6
PAUSE = 0.5  # seconds between requests: the board refuses bursts with 403
log = logging.getLogger("tendermatch")
_CPV = re.compile(r"\b(\d{8})(?:-\d)?\b")


def _get(item: dict[str, Any], *names: str) -> Any:
    lower = {k.lower(): v for k, v in item.items()}
    for name in names:
        v = lower.get(name.lower())
        if v not in (None, ""):
            return v
    return None


def parse_notice(item: dict[str, Any]) -> Notice | None:
    kind = str(_get(item, "noticeType") or "ContractNotice")
    if kind != "ContractNotice":
        return None
    number = _get(item, "noticeNumber", "bzpNumber", "number")
    object_id = _get(item, "objectId", "id")
    if not (number or object_id):
        return None
    cpv_text = " ".join(str(x) for x in [_get(item, "cpvCode", "cpvCodes", "cpv")] if x)
    cpv = sorted({c for c in (normalise_cpv(m) for m in _CPV.findall(cpv_text)) if c})
    buyer = str(_get(item, "organizationName", "buyerName") or "")
    city = _get(item, "organizationCity")
    return Notice(
        id=f"pl_bzp:{number or object_id}",
        source="pl_bzp",
        title=str(_get(item, "orderObject", "title", "name") or ""),
        description=str(_get(item, "orderType", "tenderType") or ""),
        buyer=f"{buyer}, {city}" if buyer and city else buyer,
        country="POL",
        cpv_codes=cpv,
        published=ocds.to_date(_get(item, "publicationDate")),
        deadline=ocds.to_date(_get(item, "submittingOffersDate", "offersDeadline")),
        notice_type=kind,
        url=NOTICE_URL.format(object_id) if object_id else SEARCH_URL,
        language="pl",
    )


def _items(data: Any) -> list[dict[str, Any]]:
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict):
        for key in ("items", "notices", "content", "data", "results"):
            if isinstance(data.get(key), list):
                return [x for x in data[key] if isinstance(x, dict)]
    return []


def load(days: int, session: requests.Session | None = None, timeout: float = 45.0) -> list[Notice]:
    http = session or requests.Session()
    found: dict[str, Notice] = {}
    seen = 0
    today = date.today()
    stopped = None
    for back in range(days + 1):
        if stopped:
            break
        day = today - timedelta(days=back)
        for page in range(1, MAX_PAGES_PER_DAY + 1):
            resp = http.get(BASE_URL, params={
                "NoticeType": "ContractNotice",
                # a day either side: the API drops notices from the early hours otherwise
                "PublicationDateFrom": f"{day - timedelta(days=1)}T22:00:00",
                "PublicationDateTo": f"{day}T23:59:59",
                "PageSize": PAGE_SIZE,
                "PageNumber": page,
            }, timeout=timeout)
            if resp.status_code in (403, 429) and found:
                # Rate limited part way: keep the newer days we already have.
                stopped = day
                break
            resp.raise_for_status()
            if PAUSE and session is None:
                time.sleep(PAUSE)
            items = _items(resp.json())
            seen += len(items)
            before = len(found)
            for item in items:
                n = parse_notice(item)
                if n and n.id not in found:
                    found[n.id] = n
            if items and len(found) == before and back == 0 and page == 1:
                ocds.describe_unparsed("BZP (PL)", items)
            if len(items) < PAGE_SIZE or (page > 1 and len(found) == before):
                break  # last page, or the API ignores paging
    if stopped:
        log.warning("BZP (PL): the board refused more requests; notices before %s are missing", stopped)
    log.info("BZP (PL): %d contract notices from %d items in the last %d days", len(found), seen, days)
    return list(found.values())


CACHE = WindowCache(load)


def fetch(cpv_codes: list[str], days: int = 3, countries: list[str] | None = None, limit: int = 250,
          session: requests.Session | None = None) -> Iterator[Notice]:
    if countries and "POL" not in countries:
        return
    notices = load(days, session) if session is not None else CACHE.get(days)
    yield from [n for n in notices if ocds.wanted(n, cpv_codes)][:limit]
