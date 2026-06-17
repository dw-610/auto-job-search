from __future__ import annotations

import os

import openai

from ..profile import Profile
from .base import SYSTEM_PROMPT, Score, ScoreResult, Scorer


class OpenAIScorer(Scorer):
    model = "gpt-5-mini"
    display = "gpt"

    def __init__(self) -> None:
        if not os.environ.get("OPENAI_API_KEY"):
            raise RuntimeError(
                "OPENAI_API_KEY not set; add it to .env or export it"
            )
        self.client = openai.OpenAI()

    def score(self, profile: Profile, text: str) -> ScoreResult:
        full_text = (
            f"## Candidate resume\n\n{profile.resume_text}\n\n"
            f"## Candidate goals\n\n{profile.goals_text}\n\n"
            f"## Job to evaluate\n\n{text}"
        )
        resp = self.client.responses.parse(
            model=self.model,
            instructions=SYSTEM_PROMPT,
            input=[{"role": "user", "content": full_text}],
            text_format=Score,
            max_output_tokens=1024,
        )
        parsed: Score = resp.output_parsed
        if parsed is None:
            raise ValueError(f"output_parsed is None (refusal or schema failure); text={getattr(resp, 'output_text', '?')!r:.200}")
        u = resp.usage
        details = getattr(u, "input_tokens_details", None)
        cached = getattr(details, "cached_tokens", 0) or 0
        return ScoreResult(
            fit_score=parsed.fit_score,
            reasoning=parsed.reasoning,
            input_tokens=(u.input_tokens or 0) - cached,
            output_tokens=u.output_tokens or 0,
            cache_read_tokens=cached,
            cache_write_tokens=0,
        )
