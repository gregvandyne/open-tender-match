"""Detect regulatory and technical requirements that matter for health tech bids.

Each rule is a list of case-insensitive regular expressions, several languages
where the term differs. Contributions of more rules and more languages are
very welcome (see CONTRIBUTING.md).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .models import RequirementHit


@dataclass(frozen=True)
class Rule:
    id: str
    label: str
    patterns: tuple[str, ...]


RULES: tuple[Rule, ...] = (
    Rule("mdr", "EU Medical Device Regulation (MDR 2017/745)", (
        r"\bMDR\b", r"2017/745", r"medical device regulation",
        r"medizinprodukteverordnung", r"règlement .{0,20}dispositifs? médica",
    )),
    Rule("ivdr", "EU In Vitro Diagnostic Regulation (IVDR 2017/746)", (
        r"\bIVDR\b", r"2017/746",
    )),
    Rule("ce_mark", "CE marking", (
        r"\bCE[- ]?(mark|marking|marked|kennzeichnung|markering|marquage)\b", r"\bCE[- ]certifi",
    )),
    Rule("iso_13485", "ISO 13485 (medical device QMS)", (r"ISO[ /-]?13485",)),
    Rule("iso_27001", "ISO/IEC 27001 (information security)", (r"(ISO|IEC)[ /-]*(IEC[ /-]*)?27001",)),
    Rule("iso_27701", "ISO/IEC 27701 (privacy)", (r"27701",)),
    Rule("iec_62304", "IEC 62304 (medical device software lifecycle)", (r"62304",)),
    Rule("nen_7510", "NEN 7510 (Dutch health information security)", (r"NEN[ -]?7510",)),
    Rule("hds", "HDS certification (French health data hosting)", (
        r"\bHDS\b", r"h[ée]bergeurs? de donn[ée]es de sant[ée]",
    )),
    Rule("c5", "BSI C5 (German cloud security)", (r"\bBSI[ -]?C5\b", r"\bC5[- ]Testat",)),
    Rule("dspt_dtac", "NHS DSPT / DTAC", (r"\bDSPT\b", r"\bDTAC\b", r"data security and protection toolkit",)),
    Rule("gdpr", "GDPR / data protection", (
        r"\bGDPR\b", r"\bAVG\b", r"\bDSGVO\b", r"\bRGPD\b", r"2016/679", r"data protection impact",
    )),
    Rule("eu_data_residency", "Data must stay in the EU/EEA", (
        r"(data|hosting|server)s?.{0,40}(within|inside|in) the (EU|EEA|European Union)",
        r"EU[- ]based (hosting|data cent)", r"Rechenzentr\w* in (der EU|Deutschland)",
    )),
    Rule("eu_ai_act", "EU AI Act (Regulation 2024/1689)", (
        r"AI Act", r"2024/1689", r"KI-Verordnung", r"AI-verordening",
    )),
    Rule("hl7_fhir", "HL7 FHIR interoperability", (r"\bFHIR\b",)),
    Rule("hl7_v2", "HL7 v2 messaging", (r"HL7[ ]?v?2(\.\d)?\b",)),
    Rule("ihe", "IHE profiles", (r"\bIHE\b",)),
    Rule("dicom", "DICOM", (r"\bDICOM\b",)),
    Rule("snomed", "SNOMED CT", (r"SNOMED",)),
    Rule("wcag", "Accessibility (WCAG / EN 301 549)", (r"\bWCAG\b", r"EN 301 549",)),
)

_COMPILED = [(r, [re.compile(p, re.IGNORECASE) for p in r.patterns]) for r in RULES]
RULE_IDS = {r.id for r in RULES}


def detect(text: str, held: list[str] | set[str] = ()) -> list[RequirementHit]:
    """Return one hit per rule found in ``text``, flagged with whether it is held."""
    held = set(held)
    hits: list[RequirementHit] = []
    for rule, patterns in _COMPILED:
        for pat in patterns:
            m = pat.search(text)
            if m:
                start, end = max(0, m.start() - 60), min(len(text), m.end() + 60)
                snippet = " ".join(text[start:end].split())
                hits.append(RequirementHit(rule.id, rule.label, snippet, rule.id in held))
                break
    return hits
