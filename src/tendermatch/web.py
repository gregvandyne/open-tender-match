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

from flask import Flask, abort, jsonify, render_template, request

from . import requirements
from .matching import match_notices
from .profile import Profile
from .reference import COUNTRIES, CPV_LABELS
from .search import ALLOWED_DAYS, Fetcher, SearchError, SearchRequest, SearchService, SourcesUnavailable
from .sources import SOURCES
from .store import Store

log = logging.getLogger("tendermatch")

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
            "sources": {k: v[0] for k, v in SOURCES.items()},
            "default_search": {
                "name": prof.name,
                "cpv_codes": prof.cpv_codes,
                "countries": [c for c in prof.countries if c in COUNTRIES],
                "keywords": prof.keywords,
                "certifications": [c for c in prof.capabilities_held if c in requirements.RULE_IDS],
                "days": 14,
            },
        })

    @app.post("/api/search")
    def api_search():
        try:
            req = SearchRequest.parse(request.get_json(silent=True))
        except SearchError as exc:
            return jsonify({"error": str(exc)}), 400
        try:
            matches, result, cached = service.search(req)
        except SourcesUnavailable:
            return jsonify({"error": "Couldn't reach the tender databases right now. "
                                     "Please try again in a minute."}), 502
        except Exception:
            log.exception("Search failed")
            return jsonify({"error": "Search failed. Please try again in a minute."}), 502
        return jsonify({
            "matches": [m.to_dict() for m in matches[:100]],
            "total_matches": len(matches),
            "fetched": len(result.notices),
            "sources": {k: {"label": SOURCES.get(k, (k,))[0], "count": v} for k, v in result.counts.items()},
            "source_errors": list(result.errors.values()),
            "cached": cached,
        })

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

    @app.get("/healthz")
    def healthz():
        return {"ok": True, "notices": db.count()}

    return app
