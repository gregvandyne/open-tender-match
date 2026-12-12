"""MCP server so AI assistants (Claude, ChatGPT, Cursor, ...) can query your matches.

Run with ``tendermatch mcp`` (stdio) and register it in your MCP client, e.g.:

    {"mcpServers": {"tenders": {"command": "tendermatch", "args": ["mcp"]}}}

Requires the ``mcp`` extra.
"""

from __future__ import annotations

import os

from mcp.server.mcpserver import MCPServer

from . import requirements
from .matching import match_notices
from .profile import Profile
from .store import Store


def build_server(profile: Profile | None = None, store: Store | None = None) -> MCPServer:
    prof = profile or Profile.load(os.environ.get("TENDERMATCH_PROFILE", "health-tech-ai"))
    db = store or Store(os.environ.get("TENDERMATCH_DB", "tendermatch.db"))
    server = MCPServer(
        name="open-tender-match",
        instructions="Search public tenders matched to the vendor profile, and inspect single notices.",
    )

    @server.tool()
    def search_tenders(query: str = "", verdict: str = "", limit: int = 20) -> list[dict]:
        """List matched tenders, best first.

        query: optional text that must appear in the title or description.
        verdict: optional filter, one of "go", "review", "no-go".
        """
        matches = match_notices(db.all(), prof, include_no_go=verdict == "no-go")
        if query:
            q = query.lower()
            matches = [m for m in matches if q in m.notice.text.lower()]
        if verdict:
            matches = [m for m in matches if m.verdict == verdict]
        return [m.to_dict() for m in matches[: max(1, min(limit, 100))]]

    @server.tool()
    def get_tender(notice_id: str) -> dict:
        """Full details and match explanation for one notice id (e.g. "ted:123456-2026")."""
        n = db.get(notice_id)
        if n is None:
            return {"error": f"No notice with id {notice_id}"}
        found = match_notices([n], prof, include_no_go=True)
        result = {"notice": n.to_dict()}
        if found:
            result["match"] = found[0].to_dict()
        else:
            result["match"] = None
            result["note"] = "Excluded by profile filters (country, deadline or excluded keyword)."
        return result

    @server.tool()
    def get_profile() -> dict:
        """The vendor profile used for matching."""
        return {
            "name": prof.name,
            "description": prof.description,
            "countries": prof.countries,
            "cpv_codes": prof.cpv_codes,
            "keywords": prof.keywords,
            "capabilities_held": prof.capabilities_held,
        }

    @server.tool()
    def list_requirement_rules() -> list[dict]:
        """Regulatory and technical requirements the matcher detects in notices."""
        return [{"id": r.id, "label": r.label} for r in requirements.RULES]

    return server
