from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger(__name__)

DEFAULT_DB_PATH = Path("data/jobs.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS ingested_runs (
    run_id            TEXT NOT NULL,
    source            TEXT NOT NULL,
    slug              TEXT NOT NULL,
    run_timestamp_utc TEXT NOT NULL,
    file_path         TEXT NOT NULL,
    listing_count     INTEGER NOT NULL,
    ingested_at       TEXT NOT NULL,
    PRIMARY KEY (run_id, source, slug)
);

CREATE TABLE IF NOT EXISTS jobs (
    id                INTEGER PRIMARY KEY,
    source            TEXT NOT NULL,
    slug              TEXT NOT NULL,
    company           TEXT NOT NULL,
    external_id       TEXT NOT NULL,
    title             TEXT NOT NULL,
    url               TEXT NOT NULL,
    location          TEXT,
    department        TEXT,
    team              TEXT,
    posted_at         TEXT,
    updated_at_ats    TEXT,
    description_html  TEXT,
    raw_json          TEXT,
    first_seen_at     TEXT NOT NULL,
    last_seen_at      TEXT NOT NULL,
    is_open           INTEGER NOT NULL,
    UNIQUE (source, slug, external_id)
);

CREATE INDEX IF NOT EXISTS jobs_scope_idx      ON jobs(source, slug);
CREATE INDEX IF NOT EXISTS jobs_open_idx       ON jobs(is_open);
CREATE INDEX IF NOT EXISTS jobs_posted_at_idx  ON jobs(posted_at);
CREATE INDEX IF NOT EXISTS jobs_first_seen_idx ON jobs(first_seen_at);

CREATE TABLE IF NOT EXISTS rankings (
    id                 INTEGER PRIMARY KEY,
    job_id             INTEGER NOT NULL REFERENCES jobs(id),
    profile_hash       TEXT NOT NULL,
    model              TEXT NOT NULL,
    fit_score          INTEGER NOT NULL,
    reasoning          TEXT NOT NULL,
    scored_at          TEXT NOT NULL,
    input_tokens       INTEGER,
    output_tokens      INTEGER,
    cache_read_tokens  INTEGER,
    cache_write_tokens INTEGER,
    UNIQUE (job_id, profile_hash, model)
);

CREATE INDEX IF NOT EXISTS rankings_score_idx   ON rankings(fit_score);
CREATE INDEX IF NOT EXISTS rankings_profile_idx ON rankings(profile_hash, model);
CREATE INDEX IF NOT EXISTS rankings_job_idx     ON rankings(job_id);
"""


def connect(path: Path | str = DEFAULT_DB_PATH) -> sqlite3.Connection:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(p)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    return conn


def parse_run_id(run_id: str) -> datetime:
    """Parse '2026-04-28T12-27-27Z' → UTC datetime.

    Storage uses '-' instead of ':' in the time portion so the run_id is
    safe as a filesystem path.
    """
    if not run_id.endswith("Z"):
        raise ValueError(f"unexpected run_id format: {run_id!r}")
    body = run_id[:-1]
    date_part, _, time_part = body.partition("T")
    if not time_part:
        raise ValueError(f"unexpected run_id format: {run_id!r}")
    iso = f"{date_part}T{time_part.replace('-', ':')}+00:00"
    return datetime.fromisoformat(iso)


def to_iso_utc(value: str | datetime | None) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(value)
        except (ValueError, TypeError):
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()
