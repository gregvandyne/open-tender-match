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
import threading
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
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


class _State:
    """Every tender seen so far, by contract folder: (last update, Notice if still open)."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.folders: dict[str, tuple[datetime, Notice | None]] = {}
        self.newest: datetime | None = None
        self.oldest: datetime | None = None  # how far back the feed has been read


_STATE = _State()


def _when(entry: ET.Element) -> datetime | None:
    raw = _text(entry, "updated")
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def load(days: int, session: requests.Session | None = None, timeout: float = 60.0,
         state: "_State | None" = None) -> list[Notice]:
    """Open tenders updated in the last ``days`` days.

    The feed is newest first. The first load reads back up to MAX_PAGES files;
    later loads stop at the newest entry already seen, so refreshes are cheap.
    """
    http = session or requests.Session()
    state = state or (_State() if session is not None else _STATE)  # tests get a fresh state
    since = datetime.now(timezone.utc) - timedelta(days=days)
    with state.lock:
        stop_at = state.newest if state.oldest is not None and state.oldest <= since else since
    url: str | None = BASE_URL
    pages = seen = 0
    newest = oldest = None
    updates: dict[str, tuple[datetime, Notice | None]] = {}
    while url and pages < MAX_PAGES:
        resp = http.get(url, timeout=timeout)
        resp.raise_for_status()
        entries, nxt = parse_feed(resp.content)
        pages += 1
        seen += len(entries)
        page_oldest = None
        for entry in entries:
            when = _when(entry)
            if when is None:
                continue
            newest = when if newest is None or when > newest else newest
            page_oldest = when if page_oldest is None or when < page_oldest else page_oldest
            folder = _text(_child(entry, "ContractFolderStatus"), "ContractFolderID") or _text(entry, "id")
            if folder and (folder not in updates or updates[folder][0] < when):
                updates[folder] = (when, parse_entry(entry))
        if pages == 1 and entries and not any(n for _, n in updates.values()):
            log.warning("PLACSP: %d entries but no open tenders on the first page; first entry tags: %s",
                        len(entries), [_local(c.tag) for c in entries[0]][:20])
        if page_oldest:
            oldest = page_oldest
        if page_oldest and stop_at and page_oldest <= stop_at:
            break
        url = nxt if nxt != url else None
    else:
        if url:
            log.warning("PLACSP: stopped after %d pages; older notices may be missing", pages)

    with state.lock:
        for folder, (when, notice) in updates.items():
            cur = state.folders.get(folder)
            if cur is None or cur[0] <= when:
                state.folders[folder] = (when, notice)
        if newest and (state.newest is None or newest > state.newest):
            state.newest = newest
        if oldest and (state.oldest is None or oldest < state.oldest):
            state.oldest = oldest
        horizon = datetime.now(timezone.utc) - timedelta(days=31)
        for folder in [f for f, (w, _) in state.folders.items() if w < horizon]:
            del state.folders[folder]
        found = [n for w, n in state.folders.values() if n is not None and w >= since]
        covered = state.oldest
    log.info("PLACSP (ES): %d open tenders in the last %d days (%d entries read, %d pages; feed read back to %s)",
             len(found), days, seen, pages, covered.date() if covered else "-")
    return found


CACHE = WindowCache(load)


def fetch(cpv_codes: list[str], days: int = 3, countries: list[str] | None = None, limit: int = 250,
          session: requests.Session | None = None) -> Iterator[Notice]:
    if countries and "ESP" not in countries:
        return
    notices = load(days, session) if session is not None else CACHE.get(days)
    yield from [n for n in notices if ocds.wanted(n, cpv_codes)][:limit]
