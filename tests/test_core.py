import json
from datetime import date
from pathlib import Path

import pytest

from tendermatch import requirements
from tendermatch.matching import cpv_similarity, match_notices
from tendermatch.models import Notice, normalise_cpv
from tendermatch.profile import Profile
from tendermatch.sources import jsonfile, ted
from tendermatch.store import Store

ROOT = Path(__file__).resolve().parent.parent
TODAY = date(2026, 12, 12)


@pytest.fixture
def profile():
    return Profile.load("health-tech-ai")


@pytest.fixture
def notices():
    return jsonfile.load(ROOT / "examples" / "sample_notices.json")


def test_normalise_cpv():
    assert normalise_cpv("48180000-3") == "48180000"
    assert normalise_cpv(48180000) == "48180000"
    assert normalise_cpv("abc") == ""


def test_cpv_similarity_hierarchy():
    assert cpv_similarity("48180000", "48180000") == 1.0
    assert cpv_similarity("48000000", "48180000") == 1.0  # notice under broad profile code
    assert cpv_similarity("48814000", "48814400") == 1.0
    assert 0 < cpv_similarity("48180000", "48100000") < 1
    assert cpv_similarity("48180000", "55320000") == 0.0


def test_profile_rejects_unknown_fields():
    with pytest.raises(ValueError):
        Profile.from_dict({"name": "x", "cpv": ["1"]})


def test_matching_ranks_relevant_first(profile, notices):
    matches = match_notices(notices, profile, today=TODAY)
    ids = [m.notice.id for m in matches]
    assert ids[0] == "example:1"
    assert "example:4" not in ids  # excluded keyword (catering)
    assert "example:5" not in ids  # unrelated software, below threshold


def test_gaps_are_reported(profile, notices):
    m = {m.notice.id: m for m in match_notices(notices, profile, today=TODAY)}["example:1"]
    gap_ids = {g.id for g in m.gaps}
    assert "nen_7510" in gap_ids  # not in capabilities_held
    assert "mdr" not in gap_ids and "hl7_fhir" not in gap_ids
    assert m.verdict == "review"  # strong fit, but a gap needs a human look


def test_go_verdict_without_gaps(profile, notices):
    m = {m.notice.id: m for m in match_notices(notices, profile, today=TODAY)}["example:2"]
    assert m.gaps == []
    assert m.verdict == "go"


def test_expired_and_country_filters(profile):
    expired = Notice(id="x:1", source="x", title="clinical decision support artificial intelligence",
                     country="NLD", cpv_codes=["48180000"], deadline=date(2026, 1, 1))
    abroad = Notice(id="x:2", source="x", title="clinical decision support artificial intelligence",
                    country="USA", cpv_codes=["48180000"])
    assert match_notices([expired, abroad], profile, today=TODAY, include_no_go=True) == []


def test_requirements_detect_multilingual():
    hits = {h.id for h in requirements.detect("Hébergeur de données de santé (HDS) requis, RGPD, DSGVO")}
    assert {"hds", "gdpr"} <= hits
    hits = {h.id for h in requirements.detect("Zertifizierung nach ISO 13485 und ISO/IEC 27001", ["iso_13485"])}
    assert hits == {"iso_13485", "iso_27001"}


def test_ted_parse_notice():
    data = json.loads((ROOT / "tests" / "fixtures" / "ted_search_response.json").read_text())
    n = ted.parse_notice(data["notices"][0])
    assert n.id == "ted:712345-2026"
    assert n.title == "Medical imaging AI software"
    assert n.buyer == "Centre Hospitalier Exemple"
    assert n.country == "FRA"
    assert n.cpv_codes == ["48180000", "72212180"]
    assert n.published == date(2026, 12, 8)
    assert n.deadline == date(2027, 1, 28)
    assert n.value_eur == 1200000
    assert n.url.endswith("712345-2026")


def test_ted_query():
    q = ted.build_query(["48180000"], date(2026, 12, 1), ["NLD", "DEU"])
    assert q == ("publication-date>=20261201 AND classification-cpv IN (48180000) "
                 "AND buyer-country IN (NLD DEU)")


def test_ted_fetch_paginates(monkeypatch):
    data = json.loads((ROOT / "tests" / "fixtures" / "ted_search_response.json").read_text())
    calls = []

    class Resp:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            pass

        def json(self):
            return self.payload

    class Session:
        def post(self, url, json, timeout):
            calls.append(json)
            return Resp(data if json["page"] == 1 else {"notices": []})

    out = list(ted.fetch(["48180000"], session=Session()))
    assert len(out) == 1 and len(calls) == 2


def test_store_roundtrip(tmp_path, notices):
    store = Store(tmp_path / "t.db")
    assert store.upsert(notices) == 5
    assert store.upsert(notices[:1]) == 1
    assert store.count() == 5
    got = store.get("example:1")
    assert got.title == notices[0].title and got.deadline == notices[0].deadline
