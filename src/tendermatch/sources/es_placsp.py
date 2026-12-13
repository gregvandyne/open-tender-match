"""Spain: Plataforma de Contratación del Sector Público (PLACSP).

PLACSP publishes every tender on the contracting profiles it hosts (state,
regional and local bodies, most below the EU thresholds) as an open Atom
feed of CODICE XML, 500 entries per file, newest first, each file linking
to the next older one. This source walks back through those files until it
passes the requested window and keeps tenders that are still open
(status ``PUB``). Docs: "Especificación del mecanismo de sindicación",
https://www.hacienda.gob.es/es-ES/GobiernoAbierto/Datos%20Abiertos/Paginas/LicitacionesContratante.aspx
"""

from __future__ import annotations

import io
import logging
import os
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterator

import requests

from ..models import Notice, normalise_cpv
from . import ocds
from .cache import WindowCache

BASE_URL = os.environ.get(
    "TENDERMATCH_PLACSP_URL",
    "https://contrataciondelsectorpublico.gob.es/sindicacion/sindicacion_643/licitacionesPerfilesContratanteCompleto3.atom",
)
SITE = "https://contrataciondelsectorpublico.gob.es"
MAX_PAGES = 40  # x500 entries
OPEN_STATUSES = {"PUB"}  # en plazo: still accepting tenders
log = logging.getLogger("tendermatch")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(el: ET.Element | None, *path: str) -> ET.Element | None:
    for name in path:
        if el is None:
            return None
        el = next((c for c in el if _local(c.tag) == name), None)
    return el


def _text(el: ET.Element | None, *path: str) -> str:
    found = _child(el, *path)
    return (found.text or "").strip() if found is not None else ""


def parse_entry(entry: ET.Element) -> Notice | None:
    status = _child(entry, "ContractFolderStatus")
    if status is None:
        return None
    code = _text(status, "ContractFolderStatusCode")
    if code and code not in OPEN_STATUSES:
        return None
    project = _child(status, "ProcurementProject")
    cpv: set[str] = set()
    if project is not None:
        for el in project.iter():
            if _local(el.tag) == "ItemClassificationCode" and el.text:
                c = normalise_cpv(el.text)
                if c:
                    cpv.add(c)
    amount = _text(project, "BudgetAmount", "TaxExclusiveAmount") or _text(project, "BudgetAmount", "EstimatedOverallContractAmount")
    try:
        value = float(amount) if amount else None
    except ValueError:
        value = None
    link = next((c.get("href") for c in entry if _local(c.tag) == "link" and c.get("href")), None)
    folder = _text(status, "ContractFolderID")
    entry_id = _text(entry, "id")
    return Notice(
        id=f"es_placsp:{entry_id or folder}",
        source="es_placsp",
        title=_text(project, "Name") or _text(entry, "title"),
        description=_text(project, "Description") or _text(entry, "summary"),
        buyer=_text(status, "LocatedContractingParty", "Party", "PartyName", "Name"),
        country="ESP",
        cpv_codes=sorted(cpv),
        published=ocds.to_date(_text(entry, "updated")),
        deadline=ocds.to_date(_text(status, "TenderingProcess", "TenderSubmissionDeadlinePeriod", "EndDate")),
        notice_type=code or "PUB",
        value_eur=value,
        url=link or SITE,
        language="es",
    )


def parse_feed(content: bytes) -> tuple[list[ET.Element], str | None]:
    root = ET.parse(io.BytesIO(content)).getroot()
    entries = [c for c in root if _local(c.tag) == "entry"]
    nxt = next((c.get("href") for c in root if _local(c.tag) == "link" and c.get("rel") == "next"), None)
    return entries, nxt


def load(days: int, session: requests.Session | None = None, timeout: float = 60.0) -> list[Notice]:
    http = session or requests.Session()
    since = (datetime.now(timezone.utc) - timedelta(days=days)).date()
    url: str | None = BASE_URL
    found: dict[str, Notice] = {}
    pages = seen = 0
    while url and pages < MAX_PAGES:
        resp = http.get(url, timeout=timeout)
        resp.raise_for_status()
        entries, nxt = parse_feed(resp.content)
        pages += 1
        seen += len(entries)
        oldest: date | None = None
        for entry in entries:
            updated = ocds.to_date(_text(entry, "updated"))
            oldest = updated if oldest is None or (updated and updated < oldest) else oldest
            n = parse_entry(entry)
            key = _text(_child(entry, "ContractFolderStatus"), "ContractFolderID") or (n.id if n else "")
            if n and key and key not in found:  # newest entry per tender wins
                found[key] = n
        if pages == 1 and entries and not found:
            log.warning("PLACSP: %d entries but no open tenders on the first page; first entry tags: %s",
                        len(entries), [_local(c.tag) for c in entries[0]][:20])
        if oldest and oldest < since:
            break
        url = nxt if nxt != url else None
    else:
        if url:
            log.warning("PLACSP: stopped after %d pages; older notices may be missing", pages)
    log.info("PLACSP (ES): %d open tenders from %d entries in the last %d days (%d pages)",
             len(found), seen, days, pages)
    return list(found.values())


CACHE = WindowCache(load)


def fetch(cpv_codes: list[str], days: int = 3, countries: list[str] | None = None, limit: int = 250,
          session: requests.Session | None = None) -> Iterator[Notice]:
    if countries and "ESP" not in countries:
        return
    notices = load(days, session) if session is not None else CACHE.get(days)
    yield from [n for n in notices if ocds.wanted(n, cpv_codes)][:limit]
