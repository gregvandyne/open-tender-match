"""Germany: Bekanntmachungsservice (oeffentlichevergabe.de).

Since 2024 German federal, state and municipal buyers publish their notices
through the federal Bekanntmachungsservice, including the many tenders
below the EU thresholds that never reach TED. Its open data interface
serves one zip of eForms XML notices per publication day (CC0, no key):
``/api/notice-exports?pubDay=YYYY-MM-DD&format=eforms.zip``. A day's export
appears the following morning.

Past days don't change, so each day is downloaded once and kept; a refresh
only fetches days it doesn't have yet. Override the base URL with
``TENDERMATCH_DE_URL``.
"""

from __future__ import annotations

import io
import logging
import os
import threading
import xml.etree.ElementTree as ET
import zipfile
from datetime import date, timedelta
from typing import Iterator

import requests

from ..models import Notice, normalise_cpv
from . import ocds
from .cache import WindowCache

BASE_URL = os.environ.get("TENDERMATCH_DE_URL", "https://oeffentlichevergabe.de/api/notice-exports")
SITE = "https://oeffentlichevergabe.de"
MAX_DESCRIPTION = 1500
log = logging.getLogger("tendermatch")

_days: dict[date, list[Notice]] = {}
_days_lock = threading.Lock()


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(el: ET.Element | None, *path: str) -> ET.Element | None:
    for name in path:
        if el is None:
            return None
        el = next((c for c in el if _local(c.tag) == name), None)
    return el


def _children(el: ET.Element | None, name: str) -> list[ET.Element]:
    return [c for c in el if _local(c.tag) == name] if el is not None else []


def _text(el: ET.Element | None, *path: str) -> str:
    found = _child(el, *path)
    return (found.text or "").strip() if found is not None and found.text else ""


def _find_all(el: ET.Element, name: str) -> list[ET.Element]:
    return [x for x in el.iter() if _local(x.tag) == name]


def parse_notice(xml: bytes) -> Notice | None:
    """One eForms notice. Only calls for competition (ContractNotice) are kept."""
    root = ET.fromstring(xml)
    if _local(root.tag) != "ContractNotice":
        return None
    project = _child(root, "ProcurementProject")
    lots = _children(root, "ProcurementProjectLot")

    cpv: set[str] = set()
    for scope in [project, *(_child(lot, "ProcurementProject") for lot in lots)]:
        if scope is None:
            continue
        for cls in ("MainCommodityClassification", "AdditionalCommodityClassification"):
            for c in _children(scope, cls):
                code = normalise_cpv(_text(c, "ItemClassificationCode"))
                if code:
                    cpv.add(code)

    deadlines = [ocds.to_date(_text(lot, "TenderingProcess", "TenderSubmissionDeadlinePeriod", "EndDate"))
                 for lot in lots]
    deadlines = [d for d in deadlines if d]

    buyer = ""
    for company in _find_all(root, "Company"):
        buyer = _text(company, "PartyName", "Name")
        if buyer:
            break  # the buyer is listed first (ORG-0001)

    url = ""
    for lot in lots:
        url = _text(lot, "TenderingTerms", "CallForTendersDocumentReference", "Attachment",
                    "ExternalReference", "URI")
        if url:
            break
    if not url:
        uri = _child(_child(root, "ContractingParty"), "BuyerProfileURI")
        url = (uri.text or "").strip() if uri is not None and uri.text else SITE

    amount = _text(project, "RequestedTenderTotal", "EstimatedOverallContractAmount")
    try:
        value = float(amount) if amount else None
    except ValueError:
        value = None

    notice_id = _text(root, "ID")
    return Notice(
        id=f"de_bkms:{notice_id}",
        source="de_bkms",
        title=_text(project, "Name") or next((_text(_child(lot, "ProcurementProject"), "Name") for lot in lots), ""),
        description=_text(project, "Description")[:MAX_DESCRIPTION],
        buyer=buyer,
        country="DEU",
        cpv_codes=sorted(cpv),
        published=ocds.to_date(_text(root, "IssueDate")),
        deadline=min(deadlines) if deadlines else None,
        notice_type=_text(root, "NoticeTypeCode") or "ContractNotice",
        value_eur=value,
        url=url if url.startswith("http") else SITE,
        language="de",
    ) if notice_id else None


def load_day(day: date, session: requests.Session | None = None, timeout: float = 60.0) -> list[Notice] | None:
    """Notices published on ``day``, or None if that day's export isn't out yet."""
    http = session or requests.Session()
    resp = http.get(BASE_URL, params={"pubDay": day.isoformat(), "format": "eforms.zip"}, timeout=timeout)
    if resp.status_code in (204, 400, 404):
        return None  # 400: the API refuses days it hasn't exported yet (e.g. today)
    resp.raise_for_status()
    out: list[Notice] = []
    files = 0
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        for name in zf.namelist():
            if not name.lower().endswith(".xml"):
                continue
            files += 1
            try:
                n = parse_notice(zf.read(name))
            except ET.ParseError:
                continue
            if n:
                out.append(n)
    if files and not out:
        log.warning("Bekanntmachungsservice: %s had %d notices but no calls for competition", day, files)
    return out


def load(days: int, session: requests.Session | None = None, timeout: float = 60.0) -> list[Notice]:
    today = date.today()
    # Today's export only exists after the day ends, so start from yesterday.
    wanted = [today - timedelta(days=i) for i in range(1, days + 1)]
    fetched = 0
    for day in wanted:
        with _days_lock:
            have = day in _days
        if have and session is None:
            continue
        notices = load_day(day, session, timeout)
        if notices is None:
            continue  # not published yet (today, or a delay)
        fetched += 1
        if session is None:
            with _days_lock:
                _days[day] = notices
        else:  # tests: don't touch the shared cache
            return notices
    with _days_lock:
        for old in [d for d in _days if d < wanted[-1]]:
            del _days[old]
        result = [n for d in wanted for n in _days.get(d, [])]
    log.info("Bekanntmachungsservice (DE): %d calls for competition in the last %d days (%d new day exports)",
             len(result), days, fetched)
    return result


CACHE = WindowCache(load)


def fetch(cpv_codes: list[str], days: int = 3, countries: list[str] | None = None, limit: int = 250,
          session: requests.Session | None = None) -> Iterator[Notice]:
    if countries and "DEU" not in countries:
        return
    notices = load(days, session) if session is not None else CACHE.get(days)
    yield from [n for n in notices if ocds.wanted(n, cpv_codes)][:limit]
