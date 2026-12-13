"""In-memory cache of a source's recent notices, independent of CPV codes.

Sources whose APIs can't filter by CPV (UK Find a Tender, TenderNed) load
everything published in a time window once, then every search filters that
list locally. A load for N days also answers any request for fewer days.
"""

from __future__ import annotations

import threading
import time
from datetime import date, timedelta
from typing import Callable

from ..models import Notice

DEFAULT_TTL = 30 * 60  # seconds


class WindowCache:
    def __init__(self, loader: Callable[[int], list[Notice]], ttl: float = DEFAULT_TTL):
        self.loader = loader
        self.ttl = ttl
        self._entries: dict[int, tuple[float, list[Notice]]] = {}
        self._lock = threading.Lock()  # guards _entries
        self._load_lock = threading.Lock()  # one load at a time per source
        self._failed = False

    def _store(self, days: int, notices: list[Notice]) -> None:
        with self._lock:
            self._entries = {d: e for d, e in self._entries.items() if d > days}
            self._entries[days] = (time.monotonic(), notices)
            self._failed = False

    def mark_failed(self) -> None:
        self._failed = True

    def status(self) -> dict:
        """For the coverage map: loaded or not, and open tenders held (largest window)."""
        with self._lock:
            if not self._entries:
                return {"state": "failed" if self._failed else "loading", "notices": 0}
            days = max(self._entries)
            notices = self._entries[days][1]
        return {"state": "ok", "notices": len(notices), "days": days}

    def _lookup(self, days: int) -> list[Notice] | None:
        now = time.monotonic()
        with self._lock:
            fresh = [(d, n) for d, (t, n) in self._entries.items() if d >= days and now - t < self.ttl]
        if not fresh:
            return None
        _, notices = min(fresh, key=lambda e: e[0])
        since = date.today() - timedelta(days=days)
        return [n for n in notices if n.published is None or n.published >= since]

    def get(self, days: int) -> list[Notice]:
        hit = self._lookup(days)
        if hit is not None:
            return hit
        with self._load_lock:
            hit = self._lookup(days)  # another thread may have loaded it meanwhile
            if hit is not None:
                return hit
            try:
                notices = self.loader(days)
            except Exception:
                self._failed = True
                raise
            self._store(days, notices)
            return notices

    def refresh(self, days: int) -> int:
        """Reload ``days`` now (used by the background warm-up). Returns the notice count."""
        with self._load_lock:
            notices = self.loader(days)
            self._store(days, notices)
        return len(notices)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
