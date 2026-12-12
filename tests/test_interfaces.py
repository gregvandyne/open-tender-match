from pathlib import Path

import pytest

from tendermatch import cli
from tendermatch.profile import Profile
from tendermatch.sources import jsonfile
from tendermatch.store import Store
from tendermatch.web import create_app

SAMPLE = Path(__file__).resolve().parent.parent / "examples" / "sample_notices.json"


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "t.db")
    s.upsert(jsonfile.load(SAMPLE))
    return s


def test_web_index_and_api(store):
    app = create_app(Profile.load("health-tech-ai"), store, fetcher=lambda *a, **k: [])
    c = app.test_client()
    r = c.get("/")
    assert r.status_code == 200 and b"Find public tenders" in r.data
    assert "script-src 'self'" in r.headers["Content-Security-Policy"]
    assert c.get("/static/app.js").status_code == 200
    data = c.get("/api/matches").get_json()
    assert data and data[0]["notice"]["id"] == "example:1"
    assert c.get("/api/notices/example:2").get_json()["country"] == "DNK"
    assert c.get("/api/notices/nope").status_code == 404
    meta = c.get("/api/meta").get_json()
    assert meta["cpv"]["48180000"] == "Medical software package"
    assert "48180000" in meta["default_search"]["cpv_codes"]


def test_api_search_uses_user_cpvs_and_caches(tmp_path):
    calls = []
    notices = jsonfile.load(SAMPLE)

    def fake_fetch(cpv_codes, days, countries, limit):
        calls.append((tuple(cpv_codes), days, tuple(countries or ())))
        return [n for n in notices if set(n.cpv_codes) & set(cpv_codes)]

    store = Store(tmp_path / "s.db")
    c = create_app(Profile.load("health-tech-ai"), store, fetcher=fake_fetch).test_client()
    body = {"cpv_codes": ["33195000-3"], "countries": ["dnk"], "keywords": ["telemonitoring"],
            "certifications": ["gdpr", "hl7_fhir"], "days": 7}
    r = c.post("/api/search", json=body)
    assert r.status_code == 200, r.get_json()
    data = r.get_json()
    assert [m["notice"]["id"] for m in data["matches"]] == ["example:2"]
    assert data["matches"][0]["verdict"] == "go"
    assert calls == [(("33195000",), 7, ("DNK",))]
    assert store.count() == 1  # fetched notices are stored
    assert c.post("/api/search", json=body).get_json()["cached"] is True
    assert len(calls) == 1


@pytest.mark.parametrize("body,msg", [
    ({}, "at least one CPV"),
    ({"cpv_codes": ["123"]}, "not a CPV code"),
    ({"cpv_codes": ["48180000"], "countries": ["XXX"]}, "Unknown country"),
    ({"cpv_codes": ["48180000"], "certifications": ["nope"]}, "Unknown certification"),
    ({"cpv_codes": ["48180000"], "days": 999}, "'days'"),
    ({"cpv_codes": "48180000"}, "list of strings"),
])
def test_api_search_validates(store, body, msg):
    c = create_app(Profile.load("health-tech-ai"), store, fetcher=lambda *a, **k: []).test_client()
    r = c.post("/api/search", json=body)
    assert r.status_code == 400 and msg in r.get_json()["error"]


def test_api_search_reports_source_failure(store):
    def broken(*a, **k):
        raise ConnectionError("down")

    c = create_app(Profile.load("health-tech-ai"), store, fetcher=broken).test_client()
    r = c.post("/api/search", json={"cpv_codes": ["48180000"]})
    assert r.status_code == 502 and "try again" in r.get_json()["error"]


def test_cli_import_and_match(tmp_path, capsys):
    db = str(tmp_path / "c.db")
    assert cli.main(["import", str(SAMPLE), "--db", db]) == 0
    assert cli.main(["match", "--db", db]) == 0
    out = capsys.readouterr().out
    assert "example:1" in out and "catering" not in out.lower()
    assert cli.main(["digest", "--db", db]) == 0
    assert "# Tender digest" in capsys.readouterr().out


def test_mcp_server_tools(store):
    pytest.importorskip("mcp")
    import asyncio

    from tendermatch.mcp_server import build_server

    server = build_server(Profile.load("health-tech-ai"), store)
    tools = asyncio.run(server.list_tools())
    names = {t.name for t in tools}
    assert {"search_tenders", "get_tender", "get_profile", "list_requirement_rules"} <= names


def test_wsgi_seeds_from_env(tmp_path, monkeypatch):
    import importlib
    import sys

    monkeypatch.setenv("TENDERMATCH_DB", str(tmp_path / "w.db"))
    monkeypatch.setenv("TENDERMATCH_SEED_FILE", str(SAMPLE))
    monkeypatch.delenv("TENDERMATCH_FETCH_DAYS", raising=False)
    sys.modules.pop("tendermatch.wsgi", None)
    wsgi = importlib.import_module("tendermatch.wsgi")
    assert wsgi.store.count() == 5
    assert wsgi.app.test_client().get("/healthz").get_json() == {"ok": True, "notices": 5}
