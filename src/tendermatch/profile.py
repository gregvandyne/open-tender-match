"""Vendor search profiles: what you sell, where, and what you can prove."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .models import normalise_cpv

BUNDLED_PROFILES = Path(__file__).resolve().parent / "profiles"


@dataclass
class Profile:
    name: str
    description: str = ""
    countries: list[str] = field(default_factory=list)  # empty = all
    cpv_codes: list[str] = field(default_factory=list)
    keywords: list[str] = field(default_factory=list)  # any language; matched case-insensitively
    exclude_keywords: list[str] = field(default_factory=list)
    capabilities_held: list[str] = field(default_factory=list)  # requirement ids, see requirements.py
    min_score: float = 0.25  # below this a notice is not a match
    go_score: float = 0.55  # at or above this, with no gaps, a notice is a "go"
    weights: dict[str, float] = field(
        default_factory=lambda: {"cpv": 0.45, "keyword": 0.35, "semantic": 0.20}
    )

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Profile":
        d = dict(d)
        d["cpv_codes"] = [c for c in (normalise_cpv(x) for x in d.get("cpv_codes", [])) if c]
        d["countries"] = [c.upper() for c in d.get("countries", [])]
        known = set(cls.__dataclass_fields__)
        unknown = set(d) - known
        if unknown:
            raise ValueError(f"Unknown profile fields: {', '.join(sorted(unknown))}")
        return cls(**d)

    @classmethod
    def load(cls, path_or_name: str | Path) -> "Profile":
        path = Path(path_or_name)
        if not path.exists():
            candidate = BUNDLED_PROFILES / f"{path_or_name}.yaml"
            if candidate.exists():
                path = candidate
            else:
                raise FileNotFoundError(f"Profile not found: {path_or_name}")
        with path.open(encoding="utf-8") as fh:
            return cls.from_dict(yaml.safe_load(fh))
