from __future__ import annotations

import os
from typing import Any

import anthropic

from ..profile import Profile
from .base import DISPLAY_NAMES, SYSTEM_PROMPT, Score, ScoreResult, Scorer


class AnthropicScorer(Scorer):
    def __init__(self, model: str = "claude-sonnet-4-6") -> None:
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise RuntimeError(
                "ANTHROPIC_API_KEY not set; add it to .env or export it"
            )
        self.model = model
        self.display = DISPLAY_NAMES.get(model, model)
        self.client = anthropic.Anthropic()

    def _build_messages(self, profile: Profile, text: str) -> list[dict[str, Any]]:
        return [
            {
                "role": "user",
                "content": [
                    {
                        "type": "text",
                        "text": f"## Candidate resume\n\n{profile.resume_text}",
                    },
                    {
                        "type": "text",
                        "text": f"## Candidate goals\n\n{profile.goals_text}",
                        "cache_control": {"type": "ephemeral"},
                    },
                    {
                        "type": "text",
                        "text": f"## Job to evaluate\n\n{text}",
                    },
                ],
            }
        ]

    def score(self, profile: Profile, text: str) -> ScoreResult:
        response = self.client.messages.parse(
            model=self.model,
            max_tokens=1024,
            system=SYSTEM_PROMPT,
            messages=self._build_messages(profile, text),
            output_format=Score,
        )
        parsed: Score = response.parsed_output
        u = response.usage
        return ScoreResult(
            fit_score=parsed.fit_score,
            reasoning=parsed.reasoning,
            input_tokens=u.input_tokens or 0,
            output_tokens=u.output_tokens or 0,
            cache_read_tokens=getattr(u, "cache_read_input_tokens", 0) or 0,
            cache_write_tokens=getattr(u, "cache_creation_input_tokens", 0) or 0,
        )
