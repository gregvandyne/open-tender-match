"""Score notices against a profile and explain why.

Three signals, all transparent and cheap to compute:

* CPV: hierarchical overlap between the notice's CPV codes and the profile's.
* Keywords: how many profile keywords (any language) appear in the notice.
* Semantic: TF-IDF cosine similarity between the profile description and the
  notice text. This is a deliberately simple, dependency-free baseline; swap in
  an embedding model by passing ``semantic_fn`` to :func:`match_notices`.

An optional LLM assessment (assess.py) can then read the shortlisted notices.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from datetime import date
from typing import Callable, Iterable

from . import requirements
from .models import Match, Notice
from .profile import Profile

_TOKEN = re.compile(r"[^\W\d_]{3,}", re.UNICODE)

# CPV hierarchy: division (2 digits), group (3), class (4), category (5).
_CPV_LEVELS = ((8, 1.0), (5, 0.6), (4, 0.4), (3, 0.2), (2, 0.1))


def _significant_prefix(code: str) -> str:
    """'48180000' -> '4818'. Trailing zeros mark a broader code."""
    stripped = code.rstrip("0")
    return stripped if len(stripped) >= 2 else code[:2]


def cpv_similarity(a: str, b: str) -> float:
    """Similarity of two 8-digit CPV codes, 0..1.

    A notice code that sits under a profile code (profile 48000000, notice
    48180000) counts as a full match; siblings score by the depth they share.
    """
    if a == b:
        return 1.0
    pa = _significant_prefix(a)
    if b.startswith(pa):
        return 1.0
    for length, score in _CPV_LEVELS[1:]:
        if a[:length] == b[:length]:
            return score
    return 0.0


def cpv_score(profile_codes: list[str], notice_codes: list[str]) -> tuple[float, str | None]:
    best, best_pair = 0.0, None
    for p in profile_codes:
        for n in notice_codes:
            s = cpv_similarity(p, n)
            if s > best:
                best, best_pair = s, f"{n} ~ {p}"
    return best, best_pair


def keyword_hits(keywords: Iterable[str], text: str) -> list[str]:
    low = text.lower()
    return [k for k in keywords if re.search(r"(?<!\w)" + re.escape(k.lower()) + r"(?!\w)", low)]


def tokens(text: str) -> list[str]:
    return [t.lower() for t in _TOKEN.findall(text)]


class TfidfSimilarity:
    """Cosine similarity of TF-IDF vectors fitted on the notices being matched."""

    def __init__(self, corpus: list[str]):
        self.n = max(len(corpus), 1)
        df: Counter[str] = Counter()
        for doc in corpus:
            df.update(set(tokens(doc)))
        self.idf = {t: math.log((1 + self.n) / (1 + c)) + 1 for t, c in df.items()}

    def _vec(self, text: str) -> dict[str, float]:
        tf = Counter(tokens(text))
        default_idf = math.log(1 + self.n) + 1
        return {t: c * self.idf.get(t, default_idf) for t, c in tf.items()}

    def __call__(self, a: str, b: str) -> float:
        va, vb = self._vec(a), self._vec(b)
        dot = sum(w * vb.get(t, 0.0) for t, w in va.items())
        na = math.sqrt(sum(w * w for w in va.values()))
        nb = math.sqrt(sum(w * w for w in vb.values()))
        return dot / (na * nb) if na and nb else 0.0


def match_notice(
    notice: Notice,
    profile: Profile,
    semantic_fn: Callable[[str, str], float],
    today: date | None = None,
) -> Match | None:
    """Score one notice. Returns None when hard filters exclude it."""
    today = today or date.today()
    if profile.countries and notice.country and notice.country.upper() not in profile.countries:
        return None
    if notice.deadline and notice.deadline < today:
        return None
    excluded = keyword_hits(profile.exclude_keywords, notice.text)
    if excluded:
        return None

    c_score, c_pair = cpv_score(profile.cpv_codes, notice.cpv_codes)
    kw = keyword_hits(profile.keywords, notice.text)
    k_score = min(1.0, len(kw) / 3)
    # Raw TF-IDF cosines between a long profile and a short notice are small;
    # scale so that ~0.3 cosine already counts as a strong signal.
    s_score = min(1.0, semantic_fn(profile.description, notice.text) / 0.3) if profile.description else 0.0

    w = profile.weights
    score = w.get("cpv", 0) * c_score + w.get("keyword", 0) * k_score + w.get("semantic", 0) * s_score

    reasons: list[str] = []
    if c_pair:
        reasons.append(f"CPV match {c_pair} ({c_score:.0%})")
    if kw:
        reasons.append("Keywords: " + ", ".join(kw[:6]))
    if s_score >= 0.3:
        reasons.append(f"Text is similar to your profile description ({s_score:.0%})")
    if notice.deadline:
        days = (notice.deadline - today).days
        reasons.append(f"Deadline in {days} day{'s' if days != 1 else ''} ({notice.deadline.isoformat()})")

    reqs = requirements.detect(notice.text, profile.capabilities_held)
    gaps = [r for r in reqs if not r.held]
    if gaps:
        reasons.append("Possible gaps: " + ", ".join(g.label for g in gaps))

    if score < profile.min_score:
        verdict = "no-go"
    elif score >= profile.go_score and not gaps:
        verdict = "go"
    else:
        verdict = "review"

    return Match(notice, score, c_score, k_score, s_score, verdict, reasons, reqs)


def match_notices(
    notices: list[Notice],
    profile: Profile,
    semantic_fn: Callable[[str, str], float] | None = None,
    include_no_go: bool = False,
    today: date | None = None,
) -> list[Match]:
    """Score all notices and return matches, best first."""
    if semantic_fn is None:
        semantic_fn = TfidfSimilarity([n.text for n in notices] + [profile.description])
    out = []
    for n in notices:
        m = match_notice(n, profile, semantic_fn, today)
        if m and (include_no_go or m.verdict != "no-go"):
            out.append(m)
    out.sort(key=lambda m: m.score, reverse=True)
    return out
