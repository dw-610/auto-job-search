from __future__ import annotations

from .anthropic_ import AnthropicScorer
from .base import Scorer
from .gemini_ import GeminiScorer
from .openai_ import OpenAIScorer

MODEL_ALIASES: dict[str, str] = {
    "sonnet": "claude-sonnet-4-6",
    "opus":   "claude-opus-4-7",
    "haiku":  "claude-haiku-4-5",
    "gpt":    "gpt-5-mini",
    "flash":  "gemini-2.5-flash",
}

# Default set for --all / consensus view
CHEAP_TIER = ["flash", "gpt"]
CHEAP_TIER_IDS = [MODEL_ALIASES[a] for a in CHEAP_TIER]
CHEAP_TIER_DISPLAYS = ["flash", "gpt"]


def resolve_model(alias_or_id: str | None, default: str = "claude-sonnet-4-6") -> str:
    """Return the full model ID for a given alias or pass-through. Used for DB queries."""
    if not alias_or_id:
        return default
    return MODEL_ALIASES.get(alias_or_id, alias_or_id)


def build_scorer(alias_or_id: str) -> Scorer:
    model_id = MODEL_ALIASES.get(alias_or_id, alias_or_id)
    if model_id.startswith("claude-"):
        return AnthropicScorer(model=model_id)
    if model_id == "gpt-5-mini":
        return OpenAIScorer()
    if model_id.startswith("gemini-"):
        return GeminiScorer()
    raise ValueError(f"Unknown model alias or id: {alias_or_id!r}")


def build_scorers(aliases: list[str]) -> list[Scorer]:
    return [build_scorer(a) for a in aliases]


__all__ = [
    "Scorer",
    "AnthropicScorer",
    "GeminiScorer",
    "OpenAIScorer",
    "MODEL_ALIASES",
    "CHEAP_TIER",
    "CHEAP_TIER_IDS",
    "CHEAP_TIER_DISPLAYS",
    "resolve_model",
    "build_scorer",
    "build_scorers",
]
