"""Optional AI assessment of one notice with Claude.

Requires the ``ai`` extra (``pip install open-tender-match[ai]``) and Anthropic
credentials: ``ant auth login``, or set ``ANTHROPIC_API_KEY``.

The rule-based matcher decides *which* notices are worth reading; this module
reads one notice the way a bid manager would and returns a structured brief.
It never decides for you: treat the output as a first draft to check.
"""

from __future__ import annotations

import json
import os
from typing import Literal

from pydantic import BaseModel, Field

from .models import Match
from .profile import Profile

DEFAULT_MODEL = os.environ.get("TENDERMATCH_MODEL", "claude-opus-5-5")

SYSTEM = """You help a health technology vendor decide whether to bid on a public tender.
You get the vendor's profile and one tender notice. Judge fit only from what the notice
says; where the notice is silent, say so instead of assuming. Be concrete and brief.
Flag regulatory requirements (MDR/IVDR class, CE marking, ISO 13485, ISO 27001, national
health data hosting rules, GDPR/DPIA, EU AI Act obligations, interoperability standards)
and whether the vendor's listed capabilities cover them."""


class Requirement(BaseModel):
    requirement: str
    covered_by_vendor: Literal["yes", "no", "unclear"]
    note: str


class Assessment(BaseModel):
    summary: str = Field(description="Two or three sentences: what the buyer wants")
    fit_score: int = Field(description="0-100, how well the vendor fits")
    verdict: Literal["go", "review", "no-go"]
    reasons: list[str]
    requirements: list[Requirement]
    risks: list[str]
    questions_for_buyer: list[str] = Field(description="Clarification questions worth asking")


def _prompt(match: Match, profile: Profile) -> str:
    n = match.notice
    vendor = {
        "description": profile.description,
        "countries": profile.countries,
        "capabilities_held": profile.capabilities_held,
    }
    notice = {
        "title": n.title,
        "buyer": n.buyer,
        "country": n.country,
        "cpv_codes": n.cpv_codes,
        "deadline": n.deadline.isoformat() if n.deadline else None,
        "estimated_value_eur": n.value_eur,
        "description": n.description,
        "url": n.url,
    }
    signals = {"rule_based_score": round(match.score, 2), "reasons": match.reasons}
    return (
        f"<vendor_profile>\n{json.dumps(vendor, ensure_ascii=False, indent=2)}\n</vendor_profile>\n"
        f"<tender_notice>\n{json.dumps(notice, ensure_ascii=False, indent=2)}\n</tender_notice>\n"
        f"<matcher_signals>\n{json.dumps(signals, ensure_ascii=False)}\n</matcher_signals>\n"
        "Assess this tender for the vendor."
    )


def assess(match: Match, profile: Profile, model: str = DEFAULT_MODEL, client=None) -> Assessment:
    import anthropic  # imported lazily so the core package works without the extra

    client = client or anthropic.Anthropic()
    response = client.beta.messages.parse(
        model=model,
        max_tokens=16000,
        system=SYSTEM,
        messages=[{"role": "user", "content": _prompt(match, profile)}],
        output_format=Assessment,
        # If a request is declined by a safety classifier, retry on a fallback model.
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
    )
    if response.stop_reason == "refusal":
        raise RuntimeError("The model declined to assess this notice.")
    if response.parsed_output is None:
        raise RuntimeError(f"No structured output returned (stop_reason={response.stop_reason}).")
    return response.parsed_output
