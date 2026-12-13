"""Command-line interface: ``tendermatch <command>``."""

from __future__ import annotations

import argparse
import json
import os
import sys

from .matching import match_notices
from .profile import Profile
from .store import Store
from .sources import SOURCES

SOURCE_NAMES = list(SOURCES)


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--profile", default=os.environ.get("TENDERMATCH_PROFILE", "health-tech-ai"),
                   help="Profile YAML path or bundled profile name (default: health-tech-ai)")
    p.add_argument("--db", default=os.environ.get("TENDERMATCH_DB", "tendermatch.db"),
                   help="SQLite database path (default: tendermatch.db)")


def cmd_fetch(args) -> int:
    from .sources import SOURCES, fetch_all

    profile = Profile.load(args.profile)
    countries = None if args.all_countries else (profile.countries or None)
    names = list(SOURCES) if args.source == "all" else [args.source]
    result = fetch_all(profile.cpv_codes, days=args.days, countries=countries, limit=args.limit, names=names)
    n = Store(args.db).upsert(result.notices)
    for name, count in result.counts.items():
        print(f"{SOURCES[name][0]}: {count} notices")
    for msg in result.errors.values():
        print(f"Warning: {msg}", file=sys.stderr)
    print(f"Stored {n} notices (last {args.days} days).")
    return 1 if result.errors and not result.counts else 0


def cmd_import(args) -> int:
    from .sources import jsonfile

    n = Store(args.db).upsert(jsonfile.load(args.file))
    print(f"Imported {n} notices from {args.file}.")
    return 0


def cmd_match(args) -> int:
    profile = Profile.load(args.profile)
    matches = match_notices(Store(args.db).all(), profile, include_no_go=args.all)
    if args.json:
        print(json.dumps([m.to_dict() for m in matches[: args.limit]], ensure_ascii=False, indent=2))
        return 0
    if not matches:
        print("No matches.")
    for m in matches[: args.limit]:
        n = m.notice
        print(f"{m.score:5.0%}  {m.verdict.upper():7}  {n.id}  {n.title[:80]}")
        for r in m.reasons:
            print(f"        - {r}")
    return 0


def cmd_assess(args) -> int:
    from .assess import assess

    profile = Profile.load(args.profile)
    notice = Store(args.db).get(args.notice_id)
    if notice is None:
        print(f"No notice with id {args.notice_id}", file=sys.stderr)
        return 1
    found = match_notices([notice], profile, include_no_go=True)
    if not found:
        print("Notice is excluded by the profile's filters (country, deadline or excluded keyword).",
              file=sys.stderr)
        return 1
    result = assess(found[0], profile, model=args.model)
    print(result.model_dump_json(indent=2))
    return 0


def cmd_digest(args) -> int:
    from . import digest

    profile = Profile.load(args.profile)
    matches = match_notices(Store(args.db).all(), profile)
    body = digest.render(matches, profile, limit=args.limit)
    if args.email:
        digest.send_email(body, f"Tender digest: {len(matches)} matches", args.email)
        print(f"Sent digest to {args.email}.")
    else:
        print(body)
    return 0


def cmd_serve(args) -> int:
    from .web import create_app

    app = create_app(Profile.load(args.profile), Store(args.db))
    app.run(host=args.host, port=args.port)
    return 0


def cmd_mcp(args) -> int:
    from .mcp_server import build_server

    build_server(Profile.load(args.profile), Store(args.db)).run(transport="stdio")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="tendermatch", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("fetch", help="Fetch recent notices from TED and the national portals")
    _common(p)
    p.add_argument("--source", choices=["all", *SOURCE_NAMES], default="all")
    p.add_argument("--days", type=int, default=3)
    p.add_argument("--limit", type=int, default=500)
    p.add_argument("--all-countries", action="store_true", help="Ignore the profile's country list")
    p.set_defaults(func=cmd_fetch)

    p = sub.add_parser("import", help="Import notices from a JSON file")
    _common(p)
    p.add_argument("file")
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("match", help="Score stored notices against the profile")
    _common(p)
    p.add_argument("--limit", type=int, default=25)
    p.add_argument("--all", action="store_true", help="Include no-go notices")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_match)

    p = sub.add_parser("assess", help="AI assessment of one notice (needs the 'ai' extra)")
    _common(p)
    p.add_argument("notice_id")
    p.add_argument("--model", default=os.environ.get("TENDERMATCH_MODEL", "claude-opus-5-5"))
    p.set_defaults(func=cmd_assess)

    p = sub.add_parser("digest", help="Print or email a Markdown digest of matches")
    _common(p)
    p.add_argument("--limit", type=int, default=25)
    p.add_argument("--email", help="Send to this address via SMTP_* settings")
    p.set_defaults(func=cmd_digest)

    p = sub.add_parser("serve", help="Run the web UI and JSON API")
    _common(p)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=5000)
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("mcp", help="Run the MCP server over stdio (needs the 'mcp' extra)")
    _common(p)
    p.set_defaults(func=cmd_mcp)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
