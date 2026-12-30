"""Select the configured text formatter without coupling pipeline code to vendors."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from worker.formatters.formatter_protocol import ChunkFormatter

if TYPE_CHECKING:
    from worker.formatters.gemini_client import GeminiFormatter

DEFAULT_AI_PROVIDER = "google"


def create_gemini_formatter() -> GeminiFormatter:
    from worker.formatters.gemini_client import GeminiFormatter

    return GeminiFormatter()


def create_formatter(provider: str | None = None) -> ChunkFormatter:
    """Construct the requested provider; AI_PROVIDER can override the code default."""
    selected = (provider or os.getenv("AI_PROVIDER") or DEFAULT_AI_PROVIDER).strip().lower()
    if selected in {"google", "gemini"}:
        return create_gemini_formatter()
    if selected == "groq":
        from worker.formatters.groq_client import GroqFormatter

        return GroqFormatter()
    raise RuntimeError(
        f"Unsupported AI_PROVIDER {selected!r}; choose 'groq' or 'google'."
    )
