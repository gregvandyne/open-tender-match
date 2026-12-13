"""Live, user-defined searches: validate a request, fetch from TED, match.

A search request carries the user's own CPV codes, countries, keywords and
certifications. Nothing is stored server-side except the fetched public
notices; saved searches live in the user's browser.
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

from . import requirements
from .models import Match, Notice
from .profile import Profile
from .reference import COUNTRIES
from .sources import FetchResult

MAX_CPV = 30
MAX_KEYWORDS = 30
MAX_KEYWORD_LEN = 60
ALLOWED_DAYS = (3, 7, 14, 30)
CACHE_TTL = 30 * 60  # seconds
CACHE_MAX = 200

_CPV_RE = re.compile(r"^\d{8}$")


class SearchError(ValueError):
    """Invalid search request (shown to the user)."""


class SourcesUnavailable(RuntimeError):
    """Every source that should have answered failed."""


@dataclass(frozen=True)
class SearchRequest:
    cpv_codes: tuple[str, ...]
    countries: tuple[str, ...] = ()
    keywords: tuple[str, ...] = ()
    certifications: tuple[str, ...] = ()
    days: int = 14

    @classmethod
    def parse(cls, body: dict[str, Any]) -> "SearchRequest":
        if not isinstance(body, dict):
            raise SearchError("Expected a JSON object.")

        def str_list(key: str) -> list[str]:
            value = body.get(key) or []
            if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
                raise SearchError(f"'{key}' must be a list of strings.")
            return [v.strip() for v in value if v.strip()]

        cpvs = []
        for raw in str_list("cpv_codes"):
            code = raw.split("-")[0].strip()
            if not _CPV_RE.match(code):
                raise SearchError(f"'{raw}' is not a CPV code. Use 8 digits, e.g. 48180000.")
            cpvs.append(code)
        cpvs = sorted(set(cpvs))
        if not cpvs:
            raise SearchError("Add at least one CPV code.")
        if len(cpvs) > MAX_CPV:
            raise SearchError(f"Use at most {MAX_CPV} CPV codes.")

        countries = sorted({c.upper() for c in str_list("countries")})
        unknown = [c for c in countries if c not in COUNTRIES]
        if unknown:
            raise SearchError(f"Unknown country code: {', '.join(unknown)}.")

        keywords = list(dict.fromkeys(str_list("keywords")))
        if len(keywords) > MAX_KEYWORDS or any(len(k) > MAX_KEYWORD_LEN for k in keywords):
            raise SearchError(f"Use at most {MAX_KEYWORDS} keywords of up to {MAX_KEYWORD_LEN} characters.")

        certs = sorted(set(str_list("certifications")))
        bad = [c for c in certs if c not in requirements.RULE_IDS]
        if bad:
            raise SearchError(f"Unknown certification: {', '.join(bad)}.")

        days = body.get("days", 14)
        if days not in ALLOWED_DAYS:
            raise SearchError(f"'days' must be one of {', '.join(map(str, ALLOWED_DAYS))}.")

        return cls(tuple(cpvs), tuple(countries), tuple(keywords), tuple(certs), days)

    def to_profile(self) -> Profile:
        # Notices are fetched by these CPV codes, so CPV overlap is strong for all
        # of them; keywords then separate the closest fits.
        weights = {"cpv": 0.55, "keyword": 0.45} if self.keywords else {"cpv": 1.0}
        return Profile(
            name="Your search",
            countries=list(self.countries),
            cpv_codes=list(self.cpv_codes),
            keywords=list(self.keywords),
            capabilities_held=list(self.certifications),
            weights=weights,
            go_score=0.7 if self.keywords else 0.55,
        )

    @property
    def fetch_key(self) -> tuple:
        return (self.cpv_codes, self.countries, self.days)


Fetcher = Callable[..., Iterable[Notice]]


@dataclass
class SearchService:
    fetcher: Fetcher
    on_fetched: Callable[[list[Notice]], Any] | None = None
    ttl: float = CACHE_TTL
    _cache: dict[tuple, tuple[float, FetchResult]] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def notices_for(self, req: SearchRequest) -> tuple[FetchResult, bool]:
        now = time.monotonic()
        with self._lock:
            hit = self._cache.get(req.fetch_key)
            if hit and now - hit[0] < self.ttl:
                return hit[1], True
        out = self.fetcher(list(req.cpv_codes), days=req.days,
                           countries=list(req.countries) or None, limit=250)
        result = out if isinstance(out, FetchResult) else FetchResult(notices=list(out))
        if result.errors and not result.counts:
            raise SourcesUnavailable(list(result.errors.values()))
        if not result.errors:  # don't cache partial results
            with self._lock:
                if len(self._cache) >= CACHE_MAX:
                    oldest = min(self._cache, key=lambda k: self._cache[k][0])
                    del self._cache[oldest]
                self._cache[req.fetch_key] = (now, result)
        if self.on_fetched:
            self.on_fetched(result.notices)
        return result, False

    def search(self, req: SearchRequest) -> tuple[list[Match], FetchResult, bool]:
        from .matching import match_notices

        result, cached = self.notices_for(req)
        return match_notices(result.notices, req.to_profile()), result, cached
