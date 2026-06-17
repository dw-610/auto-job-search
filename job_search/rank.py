from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timezone
from typing import Any

from .profile import Profile
from .scorers import Scorer
from .scorers.base import estimate_cost, listing_text

log = logging.getLogger(__name__)

UPSERT_RANKING_SQL = """
INSERT INTO rankings (
    job_id, profile_hash, model, fit_score, reasoning, scored_at,
    input_tokens, output_tokens, cache_read_tokens, cache_write_tokens
) VALUES (
    :job_id, :profile_hash, :model, :fit_score, :reasoning, :scored_at,
    :input_tokens, :output_tokens, :cache_read_tokens, :cache_write_tokens
)
ON CONFLICT (job_id, profile_hash, model) DO UPDATE SET
    fit_score          = excluded.fit_score,
    reasoning          = excluded.reasoning,
    scored_at          = excluded.scored_at,
    input_tokens       = excluded.input_tokens,
    output_tokens      = excluded.output_tokens,
    cache_read_tokens  = excluded.cache_read_tokens,
    cache_write_tokens = excluded.cache_write_tokens;
"""

PENDING_SQL = """
SELECT j.* FROM jobs j
WHERE j.is_open = 1
  AND NOT EXISTS (
      SELECT 1 FROM rankings r
       WHERE r.job_id = j.id
         AND r.profile_hash = ?
         AND r.model = ?
  )
ORDER BY j.id
"""

ALL_OPEN_SQL = """
SELECT * FROM jobs WHERE is_open = 1
 ORDER BY id
"""


def _has_ranking(
    conn: sqlite3.Connection, job_id: int, profile_hash: str, model: str
) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM rankings WHERE job_id=? AND profile_hash=? AND model=?",
            (job_id, profile_hash, model),
        ).fetchone()
        is not None
    )


def _pending_union(
    conn: sqlite3.Connection, profile_hash: str, scorers: list[Scorer]
) -> list[sqlite3.Row]:
    """Return all open jobs pending for at least one scorer, deduplicated."""
    rows_by_id: dict[int, sqlite3.Row] = {}
    for scorer in scorers:
        for row in conn.execute(PENDING_SQL, (profile_hash, scorer.model)):
            rows_by_id[row["id"]] = row
    return list(rows_by_id.values())


def rank_pending_multi(
    conn: sqlite3.Connection,
    profile: Profile,
    *,
    scorers: list[Scorer],
    limit: int | None = None,
    rerank: bool = False,
    dry_run: bool = False,
) -> tuple[int, int]:
    """Score pending listings with all given scorers. Returns (total_scored, total_failed)."""
    if rerank:
        rows = conn.execute(
            "SELECT * FROM jobs WHERE is_open = 1 ORDER BY id"
        ).fetchall()
    else:
        rows = _pending_union(conn, profile.hash, scorers)

    if limit is not None:
        rows = rows[:limit]

    scorer_names = [s.display for s in scorers]
    log.info(
        "scoring %d listings with scorers=%s (profile=%s rerank=%s)",
        len(rows), scorer_names, profile.hash, rerank,
    )

    if dry_run:
        for scorer in scorers:
            if rerank:
                n = len(rows)
            else:
                n = sum(
                    1 for r in rows
                    if not _has_ranking(conn, r["id"], profile.hash, scorer.model)
                )
            log.info("  [%s] would score %d listings", scorer.display, n)
        return 0, 0

    if not rows:
        return 0, 0

    # Per-scorer accumulators
    counters: dict[str, dict[str, Any]] = {
        s.model: {"scored": 0, "failed": 0, "in": 0, "out": 0, "read": 0, "write": 0}
        for s in scorers
    }
    score_buckets: dict[str, list[int]] = {s.model: [0, 0, 0, 0] for s in scorers}

    for i, row in enumerate(rows, 1):
        text = listing_text(row)
        scores_this_listing: dict[str, int] = {}

        for scorer in scorers:
            if not rerank and _has_ranking(conn, row["id"], profile.hash, scorer.model):
                continue

            try:
                result = scorer.score(profile, text)
            except Exception as e:
                log.error(
                    "  [%d/%d] %s — %s [%s]: FAILED (%s)",
                    i, len(rows), row["company"], row["title"], scorer.display, e,
                )
                counters[scorer.model]["failed"] += 1
                continue

            with conn:
                conn.execute(
                    UPSERT_RANKING_SQL,
                    {
                        "job_id": row["id"],
                        "profile_hash": profile.hash,
                        "model": scorer.model,
                        "fit_score": result.fit_score,
                        "reasoning": result.reasoning,
                        "scored_at": datetime.now(timezone.utc).isoformat(),
                        "input_tokens": result.input_tokens,
                        "output_tokens": result.output_tokens,
                        "cache_read_tokens": result.cache_read_tokens,
                        "cache_write_tokens": result.cache_write_tokens,
                    },
                )

            c = counters[scorer.model]
            c["scored"] += 1
            c["in"] += result.input_tokens
            c["out"] += result.output_tokens
            c["read"] += result.cache_read_tokens
            c["write"] += result.cache_write_tokens

            bucket = min(result.fit_score // 20, 3)
            score_buckets[scorer.model][bucket] += 1

            scores_this_listing[scorer.display] = result.fit_score

            log.debug(
                "    [%s] in=%d out=%d cache_read=%d cache_write=%d",
                scorer.display,
                result.input_tokens, result.output_tokens,
                result.cache_read_tokens, result.cache_write_tokens,
            )

        if scores_this_listing:
            breakdown = "  ".join(
                f"{k}={v}" for k, v in scores_this_listing.items()
            )
            log.info(
                "  [%d/%d] %s — %s: %s",
                i, len(rows), row["company"], row["title"], breakdown,
            )

    # Per-scorer summary
    total_scored = total_failed = 0
    for scorer in scorers:
        c = counters[scorer.model]
        cost = estimate_cost(scorer.model, c["in"], c["out"], c["read"], c["write"])
        cache_total = c["in"] + c["read"] + c["write"]
        hit_pct = (100.0 * c["read"] / cache_total) if cache_total else 0.0
        b = score_buckets[scorer.model]
        log.info(
            "  [%s] %d scored / %d failed — in=%d out=%d cache_read=%d (%.1f%% hit)"
            " — est. $%.4f — buckets 0-40=%d 40-60=%d 60-80=%d 80-100=%d",
            scorer.display, c["scored"], c["failed"],
            c["in"], c["out"], c["read"], hit_pct, cost,
            b[0], b[1], b[2], b[3],
        )
        total_scored += c["scored"]
        total_failed += c["failed"]

    total_cost = sum(
        estimate_cost(
            s.model,
            counters[s.model]["in"], counters[s.model]["out"],
            counters[s.model]["read"], counters[s.model]["write"],
        )
        for s in scorers
    )
    log.info("total: %d scored / %d failed — est. $%.4f", total_scored, total_failed, total_cost)
    return total_scored, total_failed
