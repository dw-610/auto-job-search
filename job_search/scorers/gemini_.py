from __future__ import annotations

import os

from google import genai
from google.genai.types import Content, GenerateContentConfig, Part, ThinkingConfig

from ..profile import Profile
from .base import SYSTEM_PROMPT, Score, ScoreResult, Scorer


class GeminiScorer(Scorer):
    model = "gemini-2.5-flash"
    display = "flash"

    def __init__(self) -> None:
        api_key = os.environ.get("GEMINI_API_KEY")
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY not set; add it to .env or export it")
        self.client = genai.Client(api_key=api_key)

    def score(self, profile: Profile, text: str) -> ScoreResult:
        full_text = (
            f"## Candidate resume\n\n{profile.resume_text}\n\n"
            f"## Candidate goals\n\n{profile.goals_text}\n\n"
            f"## Job to evaluate\n\n{text}"
        )
        resp = self.client.models.generate_content(
            model=self.model,
            contents=[Content(role="user", parts=[Part.from_text(text=full_text)])],
            config=GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                response_mime_type="application/json",
                response_schema=Score,
                max_output_tokens=1024,
                thinking_config=ThinkingConfig(thinking_budget=0),  # CRITICAL — thinking ON by default
            ),
        )
        parsed = Score.model_validate_json(resp.text)
        parsed = parsed.model_copy(update={"fit_score": max(0, min(100, parsed.fit_score))})
        u = resp.usage_metadata
        return ScoreResult(
            fit_score=parsed.fit_score,
            reasoning=parsed.reasoning,
            input_tokens=getattr(u, "prompt_token_count", 0) or 0,
            output_tokens=getattr(u, "candidates_token_count", 0) or 0,
            cache_read_tokens=getattr(u, "cached_content_token_count", 0) or 0,
            cache_write_tokens=0,
        )
