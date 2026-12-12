"""TED (Tenders Electronic Daily) source, via the public TED Search API v3.

No API key is needed for searching published notices. Docs:
https://docs.ted.europa.eu/api/latest/search.html

TED returns multilingual fields as ``{"eng": "...", "deu": "..."}`` maps (or
lists of strings), so parsing here is deliberately tolerant.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Iterator

import requests

from ..models import Notice, normalise_cpv

SEARCH_URL = "https://api.ted.europa.eu/v3/notices/search"

FIELDS = [
    "publication-number",
    "notice-title",
    "description-lot",
    "buyer-name",
    "buyer-country",
    "classification-cpv",
    "publication-date",
    "deadline-receipt-tender-date-lot",
    "notice-type",
    "estimated-value-cur-lot",
    "estimated-value-lot",
    "links",
]

PREFERRED_LANGS = ("eng", "ENG", "en")


def build_query(cpv_codes: list[str], since: date, countries: list[str] | None = None) -> str:
    """Expert-search query: notices published since ``since`` in the given CPV codes."""
    parts = [f"publication-date>={since.strftime('%Y%m%d')}"]
    if cpv_codes:
        # Broad codes like 72000000 are searched as given; TED matches the exact code,
        # so the profile should list the specific codes buyers actually use.
        parts.append("classification-cpv IN (" + " ".join(cpv_codes) + ")")
    if countries:
        parts.append("buyer-country IN (" + " ".join(countries) + ")")
    return " AND ".join(parts)


def _text(value: Any) -> str:
    """Pick one readable string out of a TED multilingual value."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return " ".join(_text(v) for v in value if v)
    if isinstance(value, dict):
        for lang in PREFERRED_LANGS:
            if value.get(lang):
                return _text(value[lang])
        for v in value.values():
            if v:
                return _text(v)
    return str(value)


def _first(value: Any) -> Any:
    if isinstance(value, list):
        return value[0] if value else None
    return value


def _date(value: Any) -> date | None:
    v = _first(value)
    if not v:
        return None
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def _float(value: Any) -> float | None:
    v = _first(value)
    try:
        return float(v) if v not in (None, "") else None
    except (TypeError, ValueError):
        return None


def parse_notice(item: dict[str, Any]) -> Notice:
    pub_no = _text(item.get("publication-number")) or str(item.get("ND", ""))
    links = item.get("links") or {}
    url = _text(links.get("html")) if isinstance(links, dict) else ""
    if not url and pub_no:
        url = f"https://ted.europa.eu/en/notice/-/detail/{pub_no}"
    cpvs = item.get("classification-cpv") or []
    if not isinstance(cpvs, list):
        cpvs = [cpvs]
    currency = _text(item.get("estimated-value-cur-lot")).split(" ")[0]
    value = _float(item.get("estimated-value-lot")) if currency in ("", "EUR") else None
    return Notice(
        id=f"ted:{pub_no}",
        source="ted",
        title=_text(item.get("notice-title")),
        description=_text(item.get("description-lot")),
        buyer=_text(item.get("buyer-name")),
        country=_text(_first(item.get("buyer-country"))).upper(),
        cpv_codes=sorted({c for c in (normalise_cpv(x) for x in cpvs) if c}),
        published=_date(item.get("publication-date")),
        deadline=_date(item.get("deadline-receipt-tender-date-lot")),
        notice_type=_text(item.get("notice-type")),
        value_eur=value,
        url=url,
        raw=item,
    )


def fetch(
    cpv_codes: list[str],
    days: int = 3,
    countries: list[str] | None = None,
    limit: int = 250,
    session: requests.Session | None = None,
    timeout: float = 30.0,
) -> Iterator[Notice]:
    """Yield notices published in the last ``days`` days matching the CPV codes."""
    http = session or requests.Session()
    query = build_query(cpv_codes, date.today() - timedelta(days=days), countries)
    page, seen = 1, 0
    while seen < limit:
        body = {
            "query": query,
            "fields": FIELDS,
            "page": page,
            "limit": min(100, limit - seen),
            "scope": "ACTIVE",
            "paginationMode": "PAGE_NUMBER",
        }
        resp = http.post(SEARCH_URL, json=body, timeout=timeout)
        resp.raise_for_status()
        items = resp.json().get("notices", [])
        if not items:
            break
        for item in items:
            yield parse_notice(item)
        seen += len(items)
        page += 1
