"""Flask web app: a single-page search UI plus a JSON API.

Pages and data:

* ``/``: the search UI (static HTML, CSS and JS; no inline scripts)
* ``GET /api/meta``: CPV labels, countries, certification rules, default search
* ``POST /api/search``: run a user-defined search against TED and score it
* ``GET /api/matches``: matches for the server's configured profile
* ``GET /api/notices/<id>``: one stored notice
"""

from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout

from flask import Flask, abort, jsonify, render_template, request

from . import requirements
from .matching import match_notices
from .profile import Profile
from .reference import COUNTRIES, CPV_LABELS
from .search import ALLOWED_DAYS, Fetcher, SearchError, SearchRequest, SearchService, SourcesUnavailable
from .sources import NOT_ON_TED, SOURCE_INFO, SOURCES, cache_status
from .store import Store

log = logging.getLogger("tendermatch")

QUICK_WAIT = 4.0  # seconds a POST waits before answering "still running"
JOB_TTL = 15 * 60


class SearchJobs:
    """Runs searches off the request thread so no request is held open for long.

    Identical searches in flight share one job.
    """

    def __init__(self, run):
        self.run = run
        self.pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="search")
        self.lock = threading.Lock()
        self.jobs: dict[str, dict] = {}
        self.by_request: dict[SearchRequest, str] = {}

    def _prune(self) -> None:
        cutoff = time.monotonic() - JOB_TTL
        for jid in [j for j, job in self.jobs.items() if job["created"] < cutoff]:
            job = self.jobs.pop(jid)
            if self.by_request.get(job["request"]) == jid:
                del self.by_request[job["request"]]

    def start(self, req: SearchRequest) -> str:
        with self.lock:
            self._prune()
            jid = self.by_request.get(req)
            job = self.jobs.get(jid) if jid else None
            if job and not job["future"].done():
                return jid
            jid = uuid.uuid4().hex
            self.jobs[jid] = {"created": time.monotonic(), "request": req,
                              "future": self.pool.submit(self.run, req)}
            self.by_request[req] = jid
            return jid

    def get(self, jid: str):
        with self.lock:
            return self.jobs.get(jid)

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; "
        "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def create_app(profile: Profile | None = None, store: Store | None = None,
               fetcher: Fetcher | None = None) -> Flask:
    app = Flask(__name__)
    prof = profile or Profile.load(os.environ.get("TENDERMATCH_PROFILE", "health-tech-ai"))
    db = store or Store(os.environ.get("TENDERMATCH_DB", "tendermatch.db"))
    if fetcher is None:
        from .sources import fetch_all

        fetcher = fetch_all
    service = SearchService(fetcher=fetcher, on_fetched=db.upsert)

    @app.after_request
    def add_headers(resp):
        for k, v in SECURITY_HEADERS.items():
            resp.headers.setdefault(k, v)
        return resp

    @app.get("/")
    def index():
        return render_template("index.html")

    @app.get("/api/meta")
    def api_meta():
        return jsonify({
            "cpv": CPV_LABELS,
            "countries": COUNTRIES,
            "certifications": [{"id": r.id, "label": r.label} for r in requirements.RULES],
            "days": list(ALLOWED_DAYS),
            "sources": {k: {"label": v.label, "country": v.country, "scope": v.scope, "site": v.site}
                        for k, v in SOURCE_INFO.items()},
            "default_search": {
                "name": prof.name,
                "cpv_codes": prof.cpv_codes,
                "countries": [c for c in prof.countries if c in COUNTRIES],
                "keywords": prof.keywords,
                "certifications": [c for c in prof.capabilities_held if c in requirements.RULE_IDS],
                "days": 14,
            },
        })

    def run_search(req: SearchRequest) -> tuple[dict, int]:
        try:
            matches, result, cached = service.search(req)
        except SourcesUnavailable:
            return {"error": "Couldn't reach the tender databases right now. "
                             "Please try again in a minute."}, 502
        except Exception:
            log.exception("Search failed")
            return {"error": "Search failed. Please try again in a minute."}, 502
        return {
            "status": "done",
            "matches": [m.to_dict() for m in matches[:100]],
            "total_matches": len(matches),
            "fetched": len(result.notices),
            "duplicates": result.duplicates,
            "sources": {k: {"label": SOURCES.get(k, (k,))[0], "count": v} for k, v in result.counts.items()},
            "source_errors": list(result.errors.values()),
            "cached": cached,
        }, 200

    jobs = SearchJobs(run_search)

    def job_response(jid: str, wait: float):
        job = jobs.get(jid)
        if job is None:
            return jsonify({"error": "This search expired. Please search again."}), 404
        try:
            body, status = job["future"].result(timeout=wait)
        except FutureTimeout:
            return jsonify({"status": "running", "job": jid}), 202
        return jsonify(body), status

    @app.post("/api/search")
    def api_search():
        try:
            req = SearchRequest.parse(request.get_json(silent=True))
        except SearchError as exc:
            return jsonify({"error": str(exc)}), 400
        return job_response(jobs.start(req), QUICK_WAIT)

    @app.get("/api/search/<jid>")
    def api_search_status(jid: str):
        return job_response(jid, 2.0)

    @app.get("/api/matches")
    def api_matches():
        limit = request.args.get("limit", default=50, type=int)
        include = request.args.get("all") == "1"
        found = match_notices(db.all(), prof, include_no_go=include)
        return jsonify([m.to_dict() for m in found[:limit]])

    @app.get("/api/notices/<path:notice_id>")
    def api_notice(notice_id: str):
        n = db.get(notice_id)
        if n is None:
            abort(404)
        return jsonify(n.to_dict())

    @app.get("/api/coverage")
    def api_coverage():
        """Which portals cover each country, and how many open tenders each portal holds now."""
        status = cache_status()
        countries = {}
        for code in COUNTRIES:
            names = [k for k, v in SOURCE_INFO.items()
                     if v.country == code or (v.country is None and code not in NOT_ON_TED)]
            countries[code] = names
        return jsonify({
            "countries": countries,
            "sources": {k: status.get(k, {"state": "live"}) for k in SOURCE_INFO},
        })

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "notices": db.count()}

    return app
