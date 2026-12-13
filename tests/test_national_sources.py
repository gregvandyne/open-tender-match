"""National portals added for smaller markets: parsing, filtering, dedupe, coverage."""

import json
from datetime import date, timedelta
from pathlib import Path

from tendermatch.models import Notice
from tendermatch.sources import dedupe, es_placsp, pl_bzp, proactis, uk_cf

FIX = Path(__file__).parent / "fixtures"


class FakeResp:
    def __init__(self, payload=None, content=b""):
        self.payload, self.content = payload, content

    def raise_for_status(self):
        pass

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, route):
        self.route, self.calls = route, []

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params))
        return self.route(url, params)


def test_contracts_finder_parses_open_tenders():
    page = json.loads((FIX / "uk_cf_page1.json").read_text())
    s = FakeSession(lambda url, params: FakeResp(page))
    found = list(uk_cf.fetch(["48000000"], days=30, session=s))
    assert len(found) == 1
    n = found[0]
    assert n.source == "uk_cf" and n.country == "GBR"
    assert n.url == "https://www.contractsfinder.service.gov.uk/Notice/1f9b2c3d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"
    assert n.deadline == date(2027, 1, 20)
    assert n.value_eur is None  # GBP isn't converted
    assert s.calls[0][1]["stages"] == "tender"


def test_proactis_months_and_parse():
    assert proactis.months_back(30, date(2026, 12, 13)) == ["12-2026", "11-2026"]
    assert proactis.months_back(3, date(2026, 1, 2)) == ["01-2026", "12-2025"]
    month = json.loads((FIX / "uk_pcs_month.json").read_text())
    s = FakeSession(lambda url, params: FakeResp(month))
    found = list(proactis.SCOTLAND.fetch(["48800000"], days=3650, session=s))
    assert [n.title for n in found] == ["Remote monitoring platform"]
    assert found[0].buyer == "NHS Lothian"
    assert found[0].url.endswith("search_view.aspx?ID=DEC812345")
    assert s.calls[0][0] == "https://api.publiccontractsscotland.gov.uk/v1/Notices"
    assert s.calls[0][1]["outputType"] == 0


def test_placsp_keeps_open_tenders_and_stops_at_window():
    feed = (FIX / "es_placsp_feed.atom").read_bytes()
    s = FakeSession(lambda url, params: FakeResp(content=feed))
    found = es_placsp.load(30, session=s)
    assert len(s.calls) == 1  # the page reached past the window, so no next page
    assert len(found) == 1
    n = found[0]
    assert n.title == "Suministro de una plataforma de telemedicina"
    assert n.buyer == "Servicio Madrileño de Salud"
    assert n.cpv_codes == ["48180000", "72212180"]
    assert n.deadline == date(2027, 1, 15)
    assert n.value_eur == 250000.0
    assert "detalle_licitacion" in n.url


def test_bzp_parses_cpv_text_and_skips_results():
    day = json.loads((FIX / "pl_bzp_day.json").read_text())
    s = FakeSession(lambda url, params: FakeResp(day))
    found = pl_bzp.load(1, session=s)
    assert len(found) == 1
    n = found[0]
    assert n.cpv_codes == ["48180000", "72212180"]
    assert n.buyer == "Szpital Wojewódzki, Poznań"
    assert n.deadline == date(2027, 1, 5)
    assert n.url.endswith("/id/08dd1234-aaaa-bbbb-cccc-1234567890ab")
    assert s.calls[0][1]["NoticeType"] == "ContractNotice"
    assert len(s.calls) == 2  # one request per day, short pages


def test_dedupe_prefers_record_with_deadline():
    a = Notice(id="ted:1", source="ted", title="Telemedicine platform!", buyer="SERMAS", country="ESP",
               cpv_codes=["48180000"])
    b = Notice(id="es_placsp:1", source="es_placsp", title="telemedicine platform", buyer="Sermas",
               country="ESP", cpv_codes=["48180000"], deadline=date.today() + timedelta(days=9))
    c = Notice(id="x:2", source="x", title="", country="ESP")
    out, dropped = dedupe([a, b, c])
    assert dropped == 1
    assert {n.id for n in out} == {"es_placsp:1", "x:2"}


def test_coverage_endpoint(tmp_path):
    from tendermatch.profile import Profile
    from tendermatch.store import Store
    from tendermatch.web import create_app

    c = create_app(Profile.load("health-tech-ai"), Store(tmp_path / "c.db"), fetcher=lambda *a, **k: []).test_client()
    data = c.get("/api/coverage").get_json()
    assert data["countries"]["GBR"] == ["uk_fts", "uk_cf", "uk_pcs", "uk_s2w"]
    assert data["countries"]["ESP"] == ["ted", "es_placsp"]
    assert data["countries"]["DEU"] == ["ted"]
    assert data["sources"]["ted"] == {"state": "live"}
    assert data["sources"]["pl_bzp"]["state"] in ("loading", "ok", "failed")
    meta = c.get("/api/meta").get_json()
    assert meta["sources"]["es_placsp"]["country"] == "ESP"
    assert c.get("/static/europe-dots.json").status_code == 200
