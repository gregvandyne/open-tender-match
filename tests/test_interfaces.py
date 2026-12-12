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
    app = create_app(Profile.load("health-tech-ai"), store)
    c = app.test_client()
    r = c.get("/")
    assert r.status_code == 200 and b"sepsis" in r.data
    data = c.get("/api/matches").get_json()
    assert data and data[0]["notice"]["id"] == "example:1"
    assert c.get("/api/notices/example:2").get_json()["country"] == "DNK"
    assert c.get("/api/notices/nope").status_code == 404


def test_web_escapes_untrusted_text(tmp_path):
    s = Store(tmp_path / "x.db")
    s.upsert([jsonfile.Notice.from_dict({
        "id": "x:1", "source": "x", "title": "<script>alert(1)</script> clinical decision support",
        "description": "artificial intelligence machine learning FHIR", "country": "NLD",
        "cpv_codes": ["48180000"], "url": "javascript:alert(1)",
    })])
    html = create_app(Profile.load("health-tech-ai"), s).test_client().get("/").data
    assert b"<script>alert(1)</script>" not in html
    assert b"javascript:" not in html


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
