from __future__ import annotations

import math
from datetime import datetime, timezone

DEFAULT_HALF_LIFE_DAYS = 30.0
DEFAULT_RECENCY_WEIGHT = 0.5


def _parse(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def recency_score(
    first_seen_at: str | None,
    posted_at: str | None,
    now: datetime | None = None,
    half_life_days: float = DEFAULT_HALF_LIFE_DAYS,
) -> float:
    """Exponential decay 1.0 (just-now) → 0.0 (long-ago).

    Prefer ATS-reported `posted_at` when present; fall back to our own
    `first_seen_at`. Returns 0.5 if neither is parseable (no signal to favor
    or penalize the listing).
    """
    now = now or datetime.now(timezone.utc)
    reference = _parse(posted_at) or _parse(first_seen_at)
    if reference is None:
        return 0.5
    age_days = max(0.0, (now - reference).total_seconds() / 86400.0)
    return math.exp(-age_days * math.log(2) / half_life_days)


def combined_score(
    fit_score: int | float,
    recency: float,
    recency_weight: float = DEFAULT_RECENCY_WEIGHT,
) -> float:
    """Blend LLM fit (0-100) with recency (0.0-1.0).

    A `recency_weight` of 0.5 means a stale listing's combined score is
    halved relative to a fresh one with the same fit_score.
    """
    multiplier = (1.0 - recency_weight) + recency_weight * recency
    return float(fit_score) * multiplier


def consensus_score(per_model: dict[str, int | None]) -> float | None:
    """Mean of non-None per-model fit scores. Returns None if no votes."""
    present = [v for v in per_model.values() if v is not None]
    if not present:
        return None
    return sum(present) / len(present)
