from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .db import parse_run_id, to_iso_utc

log = logging.getLogger(__name__)

UPSERT_SQL = """
INSERT INTO jobs (
    source, slug, company, external_id, title, url,
    location, department, team,
    posted_at, updated_at_ats, description_html, raw_json,
    first_seen_at, last_seen_at, is_open
) VALUES (
    :source, :slug, :company, :external_id, :title, :url,
    :location, :department, :team,
    :posted_at, :updated_at_ats, :description_html, :raw_json,
    :run_ts, :run_ts, 1
)
ON CONFLICT (source, slug, external_id) DO UPDATE SET
    company          = excluded.company,
    title            = excluded.title,
    url              = excluded.url,
    location         = excluded.location,
    department       = excluded.department,
    team             = excluded.team,
    posted_at        = excluded.posted_at,
    updated_at_ats   = excluded.updated_at_ats,
    description_html = excluded.description_html,
    raw_json         = excluded.raw_json,
    first_seen_at    = MIN(first_seen_at, excluded.first_seen_at),
    last_seen_at     = MAX(last_seen_at, excluded.last_seen_at);
"""

RECORD_RUN_SQL = """
INSERT INTO ingested_runs (
    run_id, source, slug, run_timestamp_utc, file_path, listing_count, ingested_at
) VALUES (?, ?, ?, ?, ?, ?, ?);
"""

RECOMPUTE_OPEN_SQL = """
UPDATE jobs
   SET is_open = (last_seen_at = (
       SELECT MAX(run_timestamp_utc) FROM ingested_runs
        WHERE source = ? AND slug = ?))
 WHERE source = ? AND slug = ?;
"""


def discover(base_dir: Path | str) -> list[tuple[str, str, str, datetime, Path]]:
    """Walk data/raw/<source>/<slug>/<run_id>.jsonl. Returns sorted-by-name."""
    base = Path(base_dir)
    out: list[tuple[str, str, str, datetime, Path]] = []
    if not base.exists():
        return out
    for source_dir in sorted(base.iterdir()):
        if not source_dir.is_dir():
            continue
        source = source_dir.name
        for slug_dir in sorted(source_dir.iterdir()):
            if not slug_dir.is_dir():
                continue
            slug = slug_dir.name
            for path in sorted(slug_dir.glob("*.jsonl")):
                run_id = path.stem
                try:
                    ts = parse_run_id(run_id)
                except ValueError:
                    log.warning("skipping %s: unrecognized run_id format", path)
                    continue
                out.append((run_id, source, slug, ts, path))
    return out


def already_ingested(conn: sqlite3.Connection) -> set[tuple[str, str, str]]:
    rows = conn.execute("SELECT run_id, source, slug FROM ingested_runs").fetchall()
    return {(r[0], r[1], r[2]) for r in rows}


def _row_for_listing(rec: dict, run_ts_iso: str, source: str, slug: str) -> dict:
    return {
        "source": rec.get("source") or source,
        "slug": rec.get("company_slug") or slug,
        "company": rec.get("company") or "",
        "external_id": str(rec["external_id"]),
        "title": rec.get("title") or "",
        "url": rec.get("url") or "",
        "location": rec.get("location"),
        "department": rec.get("department"),
        "team": rec.get("team"),
        "posted_at": to_iso_utc(rec.get("posted_at")),
        "updated_at_ats": to_iso_utc(rec.get("updated_at")),
        "description_html": rec.get("description_html"),
        "raw_json": json.dumps(rec.get("raw") or {}, ensure_ascii=False),
        "run_ts": run_ts_iso,
    }


def ingest_file(
    conn: sqlite3.Connection,
    *,
    run_id: str,
    source: str,
    slug: str,
    run_ts: datetime,
    path: Path,
) -> int:
    run_ts_iso = run_ts.astimezone(timezone.utc).isoformat()
    count = 0
    with conn:  # transaction: COMMIT on success, ROLLBACK on exception
        with path.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                conn.execute(UPSERT_SQL, _row_for_listing(rec, run_ts_iso, source, slug))
                count += 1
        conn.execute(
            RECORD_RUN_SQL,
            (
                run_id,
                source,
                slug,
                run_ts_iso,
                str(path),
                count,
                datetime.now(timezone.utc).isoformat(),
            ),
        )
        conn.execute(RECOMPUTE_OPEN_SQL, (source, slug, source, slug))
    return count


def run_ingest(
    conn: sqlite3.Connection,
    *,
    base_dir: Path | str = "data/raw",
) -> tuple[int, int, int]:
    """Returns (files_processed, listings_processed, files_failed)."""
    discovered = discover(base_dir)
    seen = already_ingested(conn)
    pending = [d for d in discovered if (d[0], d[1], d[2]) not in seen]
    pending.sort(key=lambda x: x[3])
    log.info(
        "discovered %d run files (%d already ingested, %d pending)",
        len(discovered),
        len(discovered) - len(pending),
        len(pending),
    )
    files = 0
    listings = 0
    failures = 0
    for run_id, source, slug, ts, path in pending:
        try:
            count = ingest_file(
                conn, run_id=run_id, source=source, slug=slug, run_ts=ts, path=path
            )
        except (json.JSONDecodeError, sqlite3.Error, KeyError, OSError) as e:
            log.error("failed to ingest %s: %s", path, e)
            failures += 1
            continue
        log.info("%s/%s/%s: %d listings", source, slug, run_id, count)
        files += 1
        listings += count
    return files, listings, failures
