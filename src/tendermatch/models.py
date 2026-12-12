"""Core data types shared by sources, matching, storage and the interfaces."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Any


@dataclass
class Notice:
    """One procurement notice, normalised across sources."""

    id: str  # unique across sources, e.g. "ted:123456-2026"
    source: str  # "ted", "json", ...
    title: str
    description: str = ""
    buyer: str = ""
    country: str = ""  # ISO 3166-1 alpha-3 as used by TED (e.g. "NLD"), or alpha-2
    cpv_codes: list[str] = field(default_factory=list)  # 8-digit codes, check digit stripped
    published: date | None = None
    deadline: date | None = None
    notice_type: str = ""
    value_eur: float | None = None
    url: str = ""
    language: str = ""
    raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def text(self) -> str:
        return f"{self.title}\n{self.description}"

    def to_dict(self, include_raw: bool = False) -> dict[str, Any]:
        d = asdict(self)
        d["published"] = self.published.isoformat() if self.published else None
        d["deadline"] = self.deadline.isoformat() if self.deadline else None
        if not include_raw:
            d.pop("raw", None)
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Notice":
        d = dict(d)
        for key in ("published", "deadline"):
            if d.get(key):
                d[key] = date.fromisoformat(str(d[key])[:10])
        d["cpv_codes"] = [normalise_cpv(c) for c in d.get("cpv_codes", []) if normalise_cpv(c)]
        known = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in d.items() if k in known})


def normalise_cpv(code: Any) -> str:
    """Return the 8-digit CPV code without the check digit ("48180000-3" -> "48180000")."""
    digits = "".join(ch for ch in str(code).split("-")[0] if ch.isdigit())
    return digits[:8] if len(digits) >= 8 else ""


@dataclass
class RequirementHit:
    id: str
    label: str
    evidence: str  # the matched snippet
    held: bool  # does the vendor profile claim this capability?


@dataclass
class Match:
    notice: Notice
    score: float  # 0..1
    cpv_score: float
    keyword_score: float
    semantic_score: float
    verdict: str  # "go", "review", "no-go"
    reasons: list[str]
    requirements: list[RequirementHit]

    @property
    def gaps(self) -> list[RequirementHit]:
        return [r for r in self.requirements if not r.held]

    def to_dict(self) -> dict[str, Any]:
        return {
            "notice": self.notice.to_dict(),
            "score": round(self.score, 3),
            "cpv_score": round(self.cpv_score, 3),
            "keyword_score": round(self.keyword_score, 3),
            "semantic_score": round(self.semantic_score, 3),
            "verdict": self.verdict,
            "reasons": self.reasons,
            "requirements": [asdict(r) for r in self.requirements],
            "gaps": [r.label for r in self.gaps],
        }
