"""National portals added for smaller markets: parsing, filtering, dedupe, coverage."""

import json
from datetime import date, timedelta
from pathlib import Path

from tendermatch.models import Notice
from tendermatch.sources import de_bkms, dedupe, es_placsp, pl_bzp, proactis, uk_cf

FIX = Path(__file__).parent / "fixtures"


class FakeResp:
    def __init__(self, payload=None, content=b"", status_code=200):
        self.payload, self.content, self.status_code = payload, content, status_code

    def raise_for_status(self):
        pass

    def json(self):
        return self.payload


class FakeSession:
    def __init__(self, route):
        self.route, self.calls = route, []

    def get(self, url, params=None, timeout=None, **kwargs):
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
    assert data["countries"]["DEU"] == ["ted", "de_bkms"]
    assert data["countries"]["FRA"] == ["ted"]
    assert data["sources"]["ted"] == {"state": "live"}
    assert data["sources"]["pl_bzp"]["state"] in ("loading", "ok", "failed")
    meta = c.get("/api/meta").get_json()
    assert meta["sources"]["es_placsp"]["country"] == "ESP"
    assert c.get("/static/europe-dots.json").status_code == 200


def test_bzp_keeps_newer_days_when_rate_limited():
    day = json.loads((FIX / "pl_bzp_day.json").read_text())
    calls = []

    def route(url, params):
        calls.append(params["PublicationDateTo"])
        return FakeResp(day) if len(calls) == 1 else FakeResp([], status_code=403)

    found = pl_bzp.load(5, session=FakeSession(route))
    assert len(found) == 1 and len(calls) == 2


def test_tls_retries_with_downloaded_intermediate(monkeypatch):
    import requests

    from tendermatch.sources import tls

    seen = []

    class S:
        def get(self, url, **kw):
            seen.append(kw.get("verify"))
            if "verify" not in kw:
                raise requests.exceptions.SSLError("certificate verify failed: unable to get local issuer certificate")
            return "ok"

    monkeypatch.setattr(tls, "bundle_for", lambda host: f"/tmp/{host}.pem")
    assert tls.get(S(), "https://api.example.test/v1/Notices", timeout=5) == "ok"
    assert seen == [None, "/tmp/api.example.test.pem"]


def test_tls_reads_issuer_from_certificate(monkeypatch):
    import datetime as dt

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.serialization import Encoding
    from cryptography.x509.oid import AuthorityInformationAccessOID, NameOID

    from tendermatch.sources import tls

    def cert(cn, aia=None):
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
        b = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
             .serial_number(1).not_valid_before(dt.datetime(2026, 1, 1)).not_valid_after(dt.datetime(2027, 1, 1)))
        if aia:
            b = b.add_extension(x509.AuthorityInformationAccess([x509.AccessDescription(
                AuthorityInformationAccessOID.CA_ISSUERS, x509.UniformResourceIdentifier(aia))]), critical=False)
        return b.sign(key, hashes.SHA256())

    leaf = cert("api.example.test", aia="http://ca.example.test/inter.crt")
    inter = cert("Example Intermediate")
    monkeypatch.setattr(tls.ssl, "get_server_certificate",
                        lambda addr, timeout=None: leaf.public_bytes(Encoding.PEM).decode())

    class R:
        content = inter.public_bytes(Encoding.DER)

        def raise_for_status(self):
            pass

    asked = []
    monkeypatch.setattr(tls.requests, "get", lambda url, timeout=None: asked.append(url) or R())
    pem = tls._intermediate_pem("api.example.test", 5)
    assert asked == ["http://ca.example.test/inter.crt"]
    assert pem == inter.public_bytes(Encoding.PEM)


def test_germany_reads_eforms_day_export():
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("cn.xml", (FIX / "de_eforms_cn.xml").read_bytes())
        zf.writestr("award.xml", b'<ContractAwardNotice xmlns="urn:x"><ID>a</ID></ContractAwardNotice>')
        zf.writestr("broken.xml", b"<not xml")
    calls = []

    def route(url, params):
        calls.append(params)
        return FakeResp(content=buf.getvalue())

    found = de_bkms.load(2, session=FakeSession(route))
    assert calls[0]["format"] == "eforms.zip"
    assert calls[0]["pubDay"] == (date.today() - timedelta(days=1)).isoformat()  # never today
    assert len(found) == 1
    n = found[0]
    assert n.title == "Telemedizin-Plattform für die Notaufnahme"
    assert n.buyer == "Universitätsklinikum Musterstadt"
    assert n.cpv_codes == ["48180000", "72212180"]
    assert n.deadline == date(2027, 1, 22) and n.published == date(2026, 12, 11)
    assert n.value_eur == 180000.0
    assert n.url == "https://www.evergabe.example.de/unterlagen/123"


def test_germany_skips_days_not_published_yet():
    for status in (400, 404):  # the live API answers 400 for a day it hasn't exported
        s = FakeSession(lambda url, params, status=status: FakeResp(status_code=status))
        assert de_bkms.load_day(date.today(), session=s) is None


def test_placsp_refresh_reads_only_new_pages():
    from datetime import datetime, timezone

    def feed(entries, nxt):
        body = "".join(
            f"<entry><id>{i}</id><title>{t}</title><updated>{u}</updated>"
            f"<s:ContractFolderStatus xmlns:s='urn:s' xmlns:b='urn:b'><b:ContractFolderID>{i}</b:ContractFolderID>"
            f"<b:ContractFolderStatusCode>{c}</b:ContractFolderStatusCode></s:ContractFolderStatus></entry>"
            for i, t, u, c in entries)
        link = f"<link rel='next' href='{nxt}'/>" if nxt else ""
        return f"<feed xmlns='http://www.w3.org/2005/Atom'>{link}{body}</feed>".encode()

    now = datetime.now(timezone.utc)
    iso = lambda d: (now - timedelta(days=d)).isoformat()
    pages = {
        "p1": feed([("A", "new", iso(1), "PUB")], "p2"),
        "p2": feed([("B", "older", iso(5), "PUB"), ("C", "ancient", iso(40), "PUB")], None),
    }
    calls = []

    def route(url, params):
        key = "p1" if url == es_placsp.BASE_URL else url
        calls.append(key)
        return FakeResp(content=pages[key])

    state = es_placsp._State()
    s = FakeSession(route)
    first = es_placsp.load(30, session=s, state=state)
    assert sorted(n.title for n in first) == ["new", "older"] and calls == ["p1", "p2"]
    # A later refresh: A was closed (awarded); the feed is read only until known entries.
    pages["p1"] = feed([("A", "new", iso(0), "ADJ"), ("A", "new", iso(1), "PUB")], "p2")
    calls.clear()
    second = es_placsp.load(30, session=s, state=state)
    assert [n.title for n in second] == ["older"] and calls == ["p1"]
