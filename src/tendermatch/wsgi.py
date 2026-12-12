"""Production entry point: ``gunicorn tendermatch.wsgi:app``.

Settings (environment variables):

* ``TENDERMATCH_PROFILE``: profile path or bundled name (default ``health-tech-ai``)
* ``TENDERMATCH_DB``: SQLite path (default ``tendermatch.db``)
* ``TENDERMATCH_SEED_FILE``: JSON notices to import at startup, e.g. the bundled
  ``examples/sample_notices.json``, so a fresh deploy has something to show
* ``TENDERMATCH_FETCH_DAYS``: if set, fetch that many days of notices from all sources in a
  background thread at startup (the page is served while it runs)
"""

from __future__ import annotations

import logging
import os
import threading

from .profile import Profile
from .store import Store
from .web import create_app

log = logging.getLogger("tendermatch")
logging.basicConfig(level=logging.INFO)

profile = Profile.load(os.environ.get("TENDERMATCH_PROFILE", "health-tech-ai"))
store = Store(os.environ.get("TENDERMATCH_DB", "tendermatch.db"))


def _seed() -> None:
    path = os.environ.get("TENDERMATCH_SEED_FILE")
    if not path:
        return
    from .sources import jsonfile

    try:
        n = store.upsert(jsonfile.load(path))
        log.info("Seeded %d notices from %s", n, path)
    except (OSError, ValueError) as exc:
        log.warning("Could not seed notices from %s: %s", path, exc)


def _fetch_in_background() -> None:
    days = os.environ.get("TENDERMATCH_FETCH_DAYS")
    if not days:
        return

    def run() -> None:
        from .sources import fetch_all

        try:
            result = fetch_all(profile.cpv_codes, days=int(days), countries=profile.countries or None)
            log.info("Fetched %d notices (%s)", store.upsert(result.notices), result.counts)
        except Exception:  # keep serving even if TED is unreachable
            log.exception("Startup fetch failed")

    threading.Thread(target=run, name="ted-fetch", daemon=True).start()


_seed()
_fetch_in_background()
app = create_app(profile, store)
