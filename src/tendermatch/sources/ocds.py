"""Helpers for portals that publish Open Contracting Data Standard (OCDS) releases.

The UK portals (Find a Tender, Contracts Finder, Public Contracts Scotland,
Sell2Wales) all serve OCDS, so they share this parser.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any, Callable, Iterable

from ..matching import cpv_similarity
from ..models import Notice, normalise_cpv

log = logging.getLogger("tendermatch")


def to_date(value: Any) -> date | None:
    if not value or not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def cpvs(tender: dict[str, Any]) -> list[str]:
    found: list[Any] = []
    cls = tender.get("classification") or {}
    if str(cls.get("scheme") or "CPV").upper() == "CPV":
        found.append(cls.get("id"))
    for item in tender.get("items") or []:
        for c in [item.get("classification") or {}, *(item.get("additionalClassifications") or [])]:
            if c and str(c.get("scheme") or "CPV").upper() == "CPV":
                found.append(c.get("id"))
    return sorted({c for c in (normalise_cpv(str(x)) for x in found if x) if c})


def buyer(release: dict[str, Any]) -> str:
    if (release.get("buyer") or {}).get("name"):
        return release["buyer"]["name"]
    for p in release.get("parties") or []:
        if "buyer" in (p.get("roles") or []):
            return p.get("name", "")
    return ""


def releases_in(data: Any) -> list[dict[str, Any]]:
    """Releases from a release package, a record package, or a bare list."""
    if isinstance(data, list):
        return [r for r in data if isinstance(r, dict)]
    if not isinstance(data, dict):
        return []
    if isinstance(data.get("releases"), list):
        return [r for r in data["releases"] if isinstance(r, dict)]
    out = []
    for rec in data.get("records") or []:
        rel = rec.get("compiledRelease") or (rec.get("releases") or [None])[-1]
        if isinstance(rel, dict):
            out.append(rel)
    return out


def parse_release(
    release: dict[str, Any],
    source: str,
    url: Callable[[dict[str, Any]], str],
    country: str = "GBR",
    require_tender_tag: bool = True,
) -> Notice | None:
    """Turn one OCDS release into a Notice, or None if it isn't an open tender."""
    tags = release.get("tag") or []
    if isinstance(tags, str):
        tags = [tags]
    if require_tender_tag and not any(t in ("tender", "tenderUpdate") for t in tags):
        return None
    tender = release.get("tender") or {}
    status = str(tender.get("status") or "").lower()
    if status in ("complete", "cancelled", "unsuccessful", "withdrawn"):
        return None
    value = tender.get("value") or {}
    amount = value.get("amount") if value.get("currency") in (None, "", "EUR") else None
    return Notice(
        id=f"{source}:{release.get('ocid') or release.get('id', '')}",
        source=source,
        title=str(tender.get("title") or ""),
        description=str(tender.get("description") or ""),
        buyer=buyer(release),
        country=country,
        cpv_codes=cpvs(tender),
        published=to_date(release.get("date")),
        deadline=to_date((tender.get("tenderPeriod") or {}).get("endDate")),
        notice_type=",".join(map(str, tags)),
        value_eur=float(amount) if isinstance(amount, (int, float)) else None,
        url=url(release),
        language="en",
        raw=release,
    )


def first_document_url(release: dict[str, Any]) -> str | None:
    for doc in (release.get("tender") or {}).get("documents") or []:
        if isinstance(doc, dict) and str(doc.get("url", "")).startswith("http"):
            return doc["url"]
    return None


def wanted(notice: Notice, cpv_codes: list[str]) -> bool:
    """Keep notices whose CPV codes sit under one of the requested codes."""
    return any(cpv_similarity(p, n) == 1.0 for p in cpv_codes for n in notice.cpv_codes)


def keep_latest(notices: Iterable[Notice | None]) -> dict[str, Notice]:
    latest: dict[str, Notice] = {}
    for n in notices:
        if n:
            n.raw = {}  # keep caches small
            latest[n.id] = n  # later releases of the same procurement win
    return latest


def describe_unparsed(name: str, items: list[Any]) -> None:
    """Log the shape of a feed that returned items we couldn't use (helps fix format changes)."""
    sample = items[0] if items else None
    keys = sorted(sample)[:30] if isinstance(sample, dict) else type(sample).__name__
    log.warning("%s: %d items but none usable; first item keys: %s", name, len(items), keys)
