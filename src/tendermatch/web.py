"""Small Flask web UI and JSON API over the local notice store."""

from __future__ import annotations

import os

from flask import Flask, abort, jsonify, render_template_string, request

from .matching import match_notices
from .profile import Profile
from .store import Store

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>open-tender-match</title>
<style>
 body{font-family:system-ui,sans-serif;max-width:960px;margin:2rem auto;padding:0 1rem;color:#1a1a1a}
 .m{border:1px solid #ddd;border-radius:8px;padding:1rem;margin:.8rem 0}
 .v{font-weight:600;font-size:.8rem;padding:.15rem .5rem;border-radius:4px}
 .go{background:#d9f2e3}.review{background:#fff1cc}.no-go{background:#f6d6d6}
 .meta{color:#555;font-size:.9rem} ul{margin:.4rem 0 0 1.1rem;padding:0}
</style></head><body>
<h1>Tender matches</h1>
<p class="meta">Profile: {{ profile.name }} - {{ matches|length }} matches from {{ total }} stored notices.
JSON: <a href="/api/matches">/api/matches</a></p>
{% for m in matches %}
<div class="m">
 <span class="v {{ m.verdict }}">{{ m.verdict|upper }}</span>
 <strong>{{ m.notice.title }}</strong>
 <div class="meta">{{ '%.0f'|format(m.score*100) }}% - {{ m.notice.buyer }} {{ m.notice.country }}
 {% if m.notice.deadline %} - deadline {{ m.notice.deadline }}{% endif %}</div>
 <ul>{% for r in m.reasons %}<li>{{ r }}</li>{% endfor %}</ul>
 {% if m.notice.url.startswith(('https://','http://')) %}<a href="{{ m.notice.url }}" rel="noopener noreferrer">Open notice</a>{% endif %}
</div>
{% else %}<p>No matches yet. Run <code>tendermatch fetch</code> or <code>tendermatch import</code>.</p>{% endfor %}
</body></html>"""


def create_app(profile: Profile | None = None, store: Store | None = None) -> Flask:
    app = Flask(__name__)
    prof = profile or Profile.load(os.environ.get("TENDERMATCH_PROFILE", "health-tech-ai"))
    db = store or Store(os.environ.get("TENDERMATCH_DB", "tendermatch.db"))

    def current_matches():
        include = request.args.get("all") == "1"
        return match_notices(db.all(), prof, include_no_go=include)

    @app.get("/")
    def index():
        return render_template_string(PAGE, profile=prof, matches=current_matches(), total=db.count())

    @app.get("/api/matches")
    def api_matches():
        limit = request.args.get("limit", default=50, type=int)
        return jsonify([m.to_dict() for m in current_matches()[:limit]])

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
