from __future__ import annotations

import html
import re
import sqlite3
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field

from ..profile import Profile

SYSTEM_PROMPT = (
    "You are an expert career advisor scoring how well a specific job listing "
    "fits a candidate. You receive (1) the candidate's resume, (2) their goals "
    "and preferences, and (3) one job listing. Output a fit_score 0-100 and a "
    "one sentence reasoning citing the single strongest signal. "
    "Score 0 if the listing breaks a stated deal-breaker or is wildly off-domain. "
    "Score 80+ only when both resume and goals are strongly matched."
)


class Score(BaseModel):
    fit_score: int = Field(ge=0, le=100)
    reasoning: str


@dataclass
class ScoreResult:
    fit_score: int
    reasoning: str
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int


_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"[ \t]+")
_NL_RE = re.compile(r"\n{3,}")


def _strip_html(s: str | None) -> str:
    if not s:
        return ""
    text = html.unescape(_TAG_RE.sub(" ", s))
    text = _WS_RE.sub(" ", text)
    text = "\n".join(line.strip() for line in text.splitlines())
    return _NL_RE.sub("\n\n", text).strip()


def listing_text(row: sqlite3.Row | dict[str, Any]) -> str:
    parts = [
        f"Company: {row['company']}",
        f"Title: {row['title']}",
    ]
    if row["location"]:
        parts.append(f"Location: {row['location']}")
    if row["department"]:
        parts.append(f"Department: {row['department']}")
    if row["team"]:
        parts.append(f"Team: {row['team']}")
    if row["url"]:
        parts.append(f"URL: {row['url']}")
    header = "\n".join(parts)
    body = _strip_html(row["description_html"])
    return f"{header}\n\n{body}" if body else header


# ($/MTok input, $/MTok output, cache_read_mult, cache_write_mult)
# cache_read_mult: fraction of input rate charged for cache reads
# cache_write_mult: multiplier on input rate for cache writes (0 = no separate write cost)
PRICING: dict[str, tuple[float, float, float, float]] = {
    "claude-sonnet-4-6": (3.00, 15.00, 0.10, 1.25),
    "claude-opus-4-7":   (5.00, 25.00, 0.10, 1.25),
    "claude-haiku-4-5":  (1.00,  5.00, 0.10, 1.25),
    # TODO: confirm exact pricing at https://openai.com/pricing
    "gpt-5-mini":        (0.25,  2.00, 0.50, 0.00),
    # TODO: confirm exact pricing at https://ai.google.dev/pricing
    "gemini-2.5-flash":  (0.30,  2.50, 0.25, 0.00),
}

DISPLAY_NAMES: dict[str, str] = {
    "claude-sonnet-4-6": "sonnet",
    "claude-opus-4-7":   "opus",
    "claude-haiku-4-5":  "haiku",
    "gpt-5-mini":        "gpt",
    "gemini-2.5-flash":  "flash",
}


def estimate_cost(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cache_read: int,
    cache_write: int,
) -> float:
    if model not in PRICING:
        return 0.0
    in_rate, out_rate, read_mult, write_mult = PRICING[model]
    base = (input_tokens / 1_000_000) * in_rate
    read = (cache_read / 1_000_000) * in_rate * read_mult
    write = (cache_write / 1_000_000) * in_rate * write_mult
    out = (output_tokens / 1_000_000) * out_rate
    return base + read + write + out


class Scorer(ABC):
    model: str    # full model ID, stored in DB
    display: str  # short name for logs and display

    @abstractmethod
    def score(self, profile: Profile, text: str) -> ScoreResult: ...
