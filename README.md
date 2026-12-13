# open-tender-match

Open-source public tender matching for **health tech and AI software vendors**.

It pulls procurement notices from public sources (EU TED, UK Find a Tender
and Dutch TenderNed), scores each
one against a profile of what you sell, explains every match in plain words,
and flags the regulatory requirements a health tech bid lives or dies on
(MDR/IVDR, CE marking, ISO 13485, ISO 27001, NEN 7510, HDS, BSI C5, NHS
DSPT/DTAC, GDPR, EU AI Act, HL7 FHIR, DICOM...). You can browse the results
in a small web UI, get them as a daily digest, query them through a JSON API,
or ask your AI assistant through the built-in MCP server.

Everything runs on your machine. The only optional paid component is the AI
assessment step, which uses your own Anthropic credentials.

## Why

Commercial tender-monitoring tools are general purpose. Health tech buyers ask
for things a generic keyword alert can't check: device classification,
certifications, data hosting rules and interoperability standards. This
project makes that domain knowledge open, inspectable and easy to extend.

## How it works

```
 sources (TED, JSON import)  ->  SQLite store  ->  matcher  ->  web UI / API / digest / MCP
                                                      |
                                                      +-> optional Claude assessment of one notice
```

Each notice gets a score from 0 to 100% made of three transparent signals:

| Signal | What it measures | Default weight |
|---|---|---|
| CPV | Hierarchical overlap between the notice's CPV codes and yours | 45% |
| Keywords | Your keywords (any language) found in the title and description | 35% |
| Semantic | TF-IDF similarity between your profile description and the notice | 20% |

Notices outside your countries, past their deadline, or containing an excluded
keyword are dropped. Detected requirements you don't hold are reported as
**gaps**. The verdict is:

- **go**: score at or above `go_score` and no gaps
- **review**: worth a look, but either the score is moderate or there are gaps
- **no-go**: below `min_score` (hidden unless you ask for `--all`)

## Quick start

```bash
git clone https://github.com/<you>/open-tender-match.git
cd open-tender-match
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# Try it offline with the bundled sample notices
tendermatch import examples/sample_notices.json
tendermatch match

# Fetch real notices from TED (last 3 days, profile's CPV codes and countries)
tendermatch fetch --days 3
tendermatch match
tendermatch serve            # http://127.0.0.1:5000
```

## Your profile

Copy `src/tendermatch/profiles/health-tech-ai.yaml`, describe your company,
and pass it with `--profile my-company.yaml` (or set `TENDERMATCH_PROFILE`).
The fields:

- `description`: a paragraph about what you sell (used for semantic similarity)
- `countries`: ISO alpha-3 codes, empty for all
- `cpv_codes`: the codes buyers use for what you sell
- `keywords` / `exclude_keywords`: in every language you bid in
- `capabilities_held`: requirement ids you can evidence (see `tendermatch/requirements.py`)
- `min_score`, `go_score`, `weights`: tuning

## Commands

| Command | What it does |
|---|---|
| `tendermatch fetch [--days N] [--source S]` | Fetch recent notices from all sources into the local database |
| `tendermatch import FILE.json` | Import notices from any other source (see below) |
| `tendermatch match [--all] [--json]` | Score and list matches |
| `tendermatch digest [--email ADDR]` | Markdown digest, printed or emailed via `SMTP_*` settings |
| `tendermatch serve` | Search UI at `/` (your own CPV codes, saved in your browser), JSON at `/api/search`, `/api/matches` and `/api/notices/<id>` |
| `tendermatch mcp` | MCP server over stdio for AI assistants |
| `tendermatch assess NOTICE_ID` | AI assessment of one notice (optional, see below) |

Run `tendermatch fetch && tendermatch digest --email you@example.com` from
cron for a daily email.

## Deploy (shareable link, works on a phone)

`render.yaml` deploys the web UI to [Render](https://render.com) on the free
plan: connect the repository as a Blueprint, or create a Python web service
with build command `pip install ".[server]"` and start command
`gunicorn tendermatch.wsgi:app --bind 0.0.0.0:$PORT`. At startup it loads the
sample notices (`TENDERMATCH_SEED_FILE`) and fetches recent notices from all sources in the
background (`TENDERMATCH_FETCH_DAYS`). The free plan's disk is not persistent,
so data is rebuilt on each restart.

The page shows public tender data only and has no login, so anyone with the
URL can see your profile's matches.

## Sources

| Source | Covers | Notes |
|---|---|---|
| `ted` | EU/EEA tenders above the EU thresholds | TED Search API v3, filtered by CPV and country server-side |
| `uk_fts` | UK tenders above the thresholds (Find a Tender) | OCDS API |
| `uk_cf` | Smaller English contracts, from about £12,000 (Contracts Finder) | OCDS API |
| `uk_pcs` | Scottish contracts of every size (Public Contracts Scotland) | OCDS API, one month per request |
| `uk_s2w` | Welsh contracts of every size (Sell2Wales) | Same platform and API as Scotland |
| `nl_tenderned` | Dutch tenders, including many below the EU thresholds | TenderNed's public JSON feed (undocumented; override with `TENDERMATCH_TENDERNED_URL`) |
| `de_bkms` | German federal, state and municipal tenders, including below the EU thresholds (Bekanntmachungsservice) | Daily eForms export, CC0 (override with `TENDERMATCH_DE_URL`) |
| `es_placsp` | Spanish state, regional and local tenders (Plataforma de Contratación del Sector Público) | Atom feed of CODICE XML (override with `TENDERMATCH_PLACSP_URL`) |
| `pl_bzp` | Polish tenders below the EU thresholds (BZP on e-Zamówienia) | Notice board API (undocumented; override with `TENDERMATCH_BZP_URL`) |

Sources are queried in parallel, and one failing source doesn't stop the
others. A source is skipped when the chosen countries exclude it.
`tendermatch fetch --source uk_cf` fetches from just one.

National portals other than TED can't filter by CPV code, so each keeps an
in-memory cache of every open tender published in the last 30 days, loaded
in the background at startup and refreshed every 25 minutes. Searches filter
that cache locally. Germany's daily exports and Spain's feed are read
incrementally: only new days or new entries are fetched on refresh.

The same tender is often published on TED and on a national portal. Results
are de-duplicated by country, title and buyer, keeping the copy with a
closing date and the most CPV codes.

The web app shows a coverage map: tap a country to see which portals cover
it, how many open tenders each holds, and the matches from that country.
The dot map is generated from Natural Earth (public domain) by
`scripts/make_dot_map.py`.

#### Markets without an open feed yet

Many national portals have no open, key-free API for current tenders:
Ireland's eTenders publishes only a periodic CSV, Austria's core data is
spread over each buyer's own feed, Lithuania and Estonia publish award data
rather than open calls, and Norway's Doffin, Finland's Hilma and Belgium's
e-Procurement need a key or agreement. Tenders from those countries above the EU
thresholds still arrive through TED. Contributions for any portal with an
open feed are welcome.

### Adding a portal

Many health IT tenders are below the EU thresholds and appear only on
national portals. To add one, either:

1. write a source module in `src/tendermatch/sources/` that yields `Notice`
   objects (see `uk_fts.py`) and register it in `sources/__init__.py`, or
2. export notices as JSON (a list of objects with at least `id` and `title`;
   see `examples/sample_notices.json`) and run `tendermatch import`.

Please respect each portal's terms of use and rate limits, and prefer
official APIs and open data feeds over scraping.

## AI assessment (optional)

```bash
pip install -e ".[ai]"
ant auth login        # or set ANTHROPIC_API_KEY
tendermatch assess ted:712345-2026
```

This sends the notice text and your profile to the Claude API and returns a
structured brief: summary, fit score, verdict, requirement-by-requirement
coverage, risks and questions for the buyer. The model defaults to
`claude-opus-5-5`; set `TENDERMATCH_MODEL` to change it. API usage is billed to
your Anthropic account. The output is a draft for a person to check, not a
bid decision.

## Use from an AI assistant (MCP)

```bash
pip install -e ".[mcp]"
```

Add to your MCP client configuration:

```json
{"mcpServers": {"tenders": {"command": "tendermatch", "args": ["mcp"]}}}
```

Tools: `search_tenders`, `get_tender`, `get_profile`, `list_requirement_rules`.

## Status and limitations

- Early version (0.1). Source parsers are tested with fixtures. Please open
  an issue if a live response doesn't parse.
- Semantic matching is a simple, dependency-free TF-IDF baseline. It works
  within one language; cross-language matching relies on your multilingual
  keywords. Plugging in an embedding model is a welcome contribution.
- Requirement detection uses regular expressions. It finds mentions, not
  obligations, so always read the tender documents.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Useful first contributions: requirement
rules for more countries, national portal sources, and better profiles for
other health tech segments (medtech devices, diagnostics, digital
therapeutics).

## License

Apache License 2.0. See [LICENSE](LICENSE).
