"""Numbers for the /stats page.

Saves the role, the outcome, the time taken, whether a backup model answered, and how
many restricted sources were stopped. Questions, answers and visitors are never saved.
"""
import logging
import threading
import time
from datetime import datetime, timedelta, timezone

import psycopg

from common import LEVELS, connect
from ingest.load import UPDATES

DAYS = 30
KEEP_FOR = 5 * 60  # seconds to reuse a summary, so page views don't keep the database busy

log = logging.getLogger("uvicorn.error")
saved = {"at": 0.0, "summary": None}
tables = {"ready": False}
lock = threading.Lock()

REQUESTS = """
CREATE TABLE IF NOT EXISTS requests (
    asked_at  timestamptz NOT NULL DEFAULT now(),
    role      text NOT NULL,
    outcome   text NOT NULL CHECK (outcome IN ('answered', 'not found', 'error')),
    seconds   real NOT NULL,
    backup    boolean NOT NULL,   -- a backup AI model wrote the answer
    stopped   integer NOT NULL    -- restricted sources caught by the last check
)
"""

TOTALS = """
SELECT count(*),
       count(*) FILTER (WHERE outcome = 'not found'),
       count(*) FILTER (WHERE outcome = 'error'),
       count(*) FILTER (WHERE backup),
       coalesce(sum(stopped), 0),
       percentile_cont(0.5) WITHIN GROUP (ORDER BY seconds) FILTER (WHERE outcome <> 'error'),
       percentile_cont(0.95) WITHIN GROUP (ORDER BY seconds) FILTER (WHERE outcome <> 'error')
FROM requests WHERE asked_at >= %s
"""

BY_DAY = """
SELECT (asked_at AT TIME ZONE 'UTC')::date::text, role, count(*)
FROM requests WHERE asked_at >= %s GROUP BY 1, 2
"""


def open_database() -> psycopg.Connection:
    """Connect, creating the tables the first time they are needed."""
    conn = connect()
    if not tables["ready"]:
        conn.execute(REQUESTS)
        conn.execute(UPDATES)
        conn.commit()
        tables["ready"] = True
    return conn


def record(role: str, outcome: str, seconds: float, backup: bool = False, stopped: int = 0) -> None:
    """Save one line about a question. A problem here must never break an answer."""
    try:
        with open_database() as conn:
            conn.execute("INSERT INTO requests (role, outcome, seconds, backup, stopped) VALUES (%s, %s, %s, %s, %s)",
                         (role, outcome, seconds, backup, stopped))
    except psycopg.Error:
        log.exception("Couldn't save stats")


def read_summary() -> dict:
    today = datetime.now(timezone.utc).date()
    days = [(today - timedelta(days=n)).isoformat() for n in reversed(range(DAYS))]
    since = datetime.fromisoformat(days[0]).replace(tzinfo=timezone.utc)

    with open_database() as conn:
        total, not_found, errors, backup, stopped, typical, slow = conn.execute(TOTALS, (since,)).fetchone()
        counts = {(day, role): n for day, role, n in conn.execute(BY_DAY, (since,)).fetchall()}
        update = conn.execute("SELECT finished_at, source_commit, removed, embedded, total "
                              "FROM updates ORDER BY finished_at DESC LIMIT 1").fetchone()
    return {
        "days": DAYS,
        "questions": total,
        "not_found": not_found,
        "errors": errors,
        "backup": backup,
        "stopped": stopped,
        "typical_seconds": typical,
        "slow_seconds": slow,
        "by_day": [{"day": day, **{role: counts.get((day, role), 0) for role in LEVELS}} for day in days],
        "update": update and {
            "finished_at": update[0].isoformat(), "commit": update[1],
            "removed": update[2], "embedded": update[3], "passages": update[4],
        },
    }


def summary() -> dict:
    with lock:
        if saved["summary"] is None or time.monotonic() - saved["at"] > KEEP_FOR:
            saved["summary"], saved["at"] = read_summary(), time.monotonic()
        return saved["summary"]
