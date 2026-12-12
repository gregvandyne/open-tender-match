"""SQLite storage for fetched notices."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from .models import Notice

SCHEMA = """
CREATE TABLE IF NOT EXISTS notices (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    data TEXT NOT NULL,
    fetched_at TEXT NOT NULL
);
"""


class Store:
    def __init__(self, path: str | Path = "tendermatch.db"):
        self.path = str(path)
        with closing(self._connect()) as conn:
            conn.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path)

    def upsert(self, notices: list[Notice]) -> int:
        now = datetime.now(timezone.utc).isoformat()
        rows = [(n.id, n.source, json.dumps(n.to_dict(include_raw=True), default=str), now) for n in notices]
        with closing(self._connect()) as conn, conn:
            conn.executemany(
                "INSERT INTO notices (id, source, data, fetched_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET data=excluded.data, fetched_at=excluded.fetched_at",
                rows,
            )
        return len(rows)

    def all(self) -> list[Notice]:
        with closing(self._connect()) as conn:
            rows = conn.execute("SELECT data FROM notices").fetchall()
        return [Notice.from_dict(json.loads(r[0])) for r in rows]

    def get(self, notice_id: str) -> Notice | None:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT data FROM notices WHERE id = ?", (notice_id,)).fetchone()
        return Notice.from_dict(json.loads(row[0])) if row else None

    def count(self) -> int:
        with closing(self._connect()) as conn:
            return conn.execute("SELECT COUNT(*) FROM notices").fetchone()[0]
