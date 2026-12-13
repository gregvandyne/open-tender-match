import json
from datetime import date
from pathlib import Path

import pytest

from tendermatch.sources import FetchResult, fetch_all, nl_tenderned, relevant_sources, uk_fts

FIX = Path(__file__).resolve().parent / "fixtures"


class Resp:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self.payload


class Session:
    def __init__(self, pages):
        self.pages, self.calls = list(pages), []

    def get(self, url, params=None, timeout=None, headers=None):
        self.calls.append((url, params))
        return Resp(self.pages.pop(0) if self.pages else {"releases": [], "content": []})


def test_uk_parse_and_filter():
    page = json.loads((FIX / "uk_fts_page1.json").read_text())
    session = Session([page, {"releases": [], "links": {}}])
    out = list(uk_fts.fetch(["48814000"], days=7, session=session))
    assert [n.title for n in out] == ["Remote patient monitoring platform"]
    n = out[0]
    assert n.id == "uk_fts:ocds-h6vhtk-04a1b2"
    assert n.country == "GBR" and n.buyer == "Example NHS Foundation Trust"
    assert n.cpv_codes == ["48814000", "72212180"]
    assert n.deadline == date(2027, 1, 25)
    assert n.value_eur is None  # GBP is not converted
    assert n.url.endswith("/Notice/034567-2026")
    assert session.calls[0][1]["stages"] == "tender"
    assert session.calls[1][0].endswith("cursor=abc") and session.calls[1][1] is None


def test_uk_skipped_when_country_excluded():
    session = Session([])
    assert list(uk_fts.fetch(["48814000"], countries=["NLD"], session=session)) == []
    assert session.calls == []


def test_uk_cpv_hierarchy():
    page = json.loads((FIX / "uk_fts_page1.json").read_text())
    out = list(uk_fts.fetch(["48000000"], session=Session([page])))
    assert [n.title for n in out] == ["Remote patient monitoring platform"]


class RoutingSession:
    """Serves the TenderNed list page and per-publication details by URL."""

    def __init__(self):
        self.calls = []

    def get(self, url, params=None, timeout=None, headers=None):
        self.calls.append(url)
        if url.endswith("/publicaties"):
            return Resp(json.loads((FIX / "nl_tenderned_page0.json").read_text()))
        pid = url.rsplit("/", 1)[-1]
        path = FIX / f"nl_tenderned_detail_{pid}.json"
        return Resp(json.loads(path.read_text()) if path.exists() else {})


def test_tenderned_reads_details_filters_and_stops_at_window(monkeypatch):
    class FixedDate(date):
        @classmethod
        def today(cls):
            return date(2026, 12, 12)

    monkeypatch.setattr(nl_tenderned, "date", FixedDate)
    session = RoutingSession()
    out = list(nl_tenderned.fetch(["48180000"], days=14, session=session))
    assert [n.id for n in out] == ["nl_tenderned:345678"]
    n = out[0]
    assert n.title == "Zorg op afstand platform" and n.buyer == "Voorbeeld Ziekenhuis"
    assert n.country == "NLD" and n.cpv_codes == ["48180000"]
    assert n.deadline == date(2027, 1, 30)
    assert n.url.endswith("/345678")
    details = [u for u in session.calls if not u.endswith("/publicaties")]
    # award (345679) and out-of-window (300000) notices never need a detail request
    assert sorted(u.rsplit("/", 1)[-1] for u in details) == ["345678", "345680"]
    assert sum(u.endswith("/publicaties") for u in session.calls) == 1


def test_tenderned_prefers_real_closing_date():
    detail = {"sluitingsDatumMarktconsultatie": "2026-12-20", "sluitingsDatum": "2027-02-01"}
    assert nl_tenderned.find_deadline(detail) == date(2027, 2, 1)


def test_tenderned_finds_nested_fields():
    detail = json.loads((FIX / "nl_tenderned_detail_345680.json").read_text())
    assert nl_tenderned.find_cpvs(detail) == ["90910000"]
    assert nl_tenderned.find_deadline(detail) == date(2027, 1, 15)


def test_relevant_sources():
    uk = ["uk_fts", "uk_cf", "uk_pcs", "uk_s2w"]
    assert relevant_sources(None) == ["ted", *uk, "nl_tenderned", "de_bkms", "es_placsp", "pl_bzp"]
    assert relevant_sources(["DEU"]) == ["ted", "de_bkms"]
    assert relevant_sources(["FRA"]) == ["ted"]
    assert relevant_sources(["GBR"]) == uk
    assert relevant_sources(["NLD", "GBR"]) == ["ted", *uk, "nl_tenderned"]
    assert relevant_sources(["ESP", "POL"]) == ["ted", "es_placsp", "pl_bzp"]


def test_fetch_all_tolerates_one_failing_source():
    from tendermatch.models import Notice

    seen = {}

    def ok(name):
        def f(cpv_codes, days, countries, limit):
            seen[name] = countries
            return [Notice(id=f"{name}:1", source=name, title="t")]
        return f

    def broken(*a, **k):
        raise ConnectionError("down")

    result = fetch_all(["48180000"], countries=["NLD", "GBR"], names=["ted", "uk_fts", "nl_tenderned"],
                       fetchers={"ted": ok("ted"), "uk_fts": broken, "nl_tenderned": ok("nl_tenderned")})
    assert isinstance(result, FetchResult)
    assert result.counts == {"ted": 1, "nl_tenderned": 1}
    assert list(result.errors) == ["uk_fts"]
    assert seen["ted"] == ["NLD"]  # TED isn't asked for UK notices


def test_search_reports_partial_failure(tmp_path):
    from tendermatch.profile import Profile
    from tendermatch.store import Store
    from tendermatch.web import create_app

    def fetcher(cpv_codes, days, countries, limit):
        return fetch_all(cpv_codes, days=days, countries=countries, limit=limit,
                         names=["ted", "uk_fts", "nl_tenderned"], fetchers={
            "ted": lambda *a, **k: [],
            "uk_fts": lambda *a, **k: (_ for _ in ()).throw(ConnectionError()),
            "nl_tenderned": lambda *a, **k: [],
        })

    c = create_app(Profile.load("health-tech-ai"), Store(tmp_path / "p.db"), fetcher=fetcher).test_client()
    data = c.post("/api/search", json={"cpv_codes": ["48180000"]}).get_json()
    assert data["source_errors"] == ["Find a Tender (UK) is unavailable right now"]
    assert set(data["sources"]) == {"ted", "nl_tenderned"}
    assert c.post("/api/search", json={"cpv_codes": ["48180000"]}).get_json()["cached"] is False


def test_window_cache_reuses_wider_window_and_loads_once():
    import threading
    from datetime import timedelta

    from tendermatch.models import Notice
    from tendermatch.sources.cache import WindowCache

    today = date.today()
    loads = []

    def loader(days):
        loads.append(days)
        return [Notice(id="a", source="x", title="new", published=today),
                Notice(id="b", source="x", title="old", published=today - timedelta(days=20))]

    cache = WindowCache(loader)
    threads = [threading.Thread(target=cache.get, args=(30,)) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert loads == [30]
    assert [n.id for n in cache.get(7)] == ["a"]  # filtered from the 30-day load
    assert loads == [30]


def test_fetch_all_budget_reports_slow_source():
    import threading

    from tendermatch.models import Notice

    gate = threading.Event()

    def slow(*a, **k):
        gate.wait(5)
        return []

    result = fetch_all(["48180000"], countries=["NLD"], budget=0.2, fetchers={
        "ted": lambda *a, **k: [Notice(id="t:1", source="ted", title="t")],
        "nl_tenderned": slow,
    })
    gate.set()
    assert result.counts == {"ted": 1}
    assert "still loading" in result.errors["nl_tenderned"]
