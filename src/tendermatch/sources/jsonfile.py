"""Load notices from a JSON file.

This is the integration point for any portal without a built-in source: write
a small scraper or export that produces a list of objects with the fields of
:class:`tendermatch.models.Notice` (``id``, ``title`` and ``source`` required)
and import it with ``tendermatch import notices.json``.
"""

from __future__ import annotations

import json
from pathlib import Path

from ..models import Notice


def load(path: str | Path) -> list[Notice]:
    with Path(path).open(encoding="utf-8") as fh:
        data = json.load(fh)
    if isinstance(data, dict):
        data = data.get("notices", [])
    notices = []
    for i, item in enumerate(data):
        if "id" not in item or "title" not in item:
            raise ValueError(f"Notice #{i} in {path} needs at least 'id' and 'title'")
        item.setdefault("source", "json")
        notices.append(Notice.from_dict(item))
    return notices
