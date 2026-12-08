"""Select the configured text formatter without coupling pipeline code to vendors."""

from __future__ import annotations

import os

from worker.formatter_protocol import TextFormatter

DEFAULT_AI_PROVIDER = "google"


def create_formatter(provider: str | None = None) -> TextFormatter:
    """Construct the requested provider; AI_PROVIDER can override the code default."""
    selected = (provider or os.getenv("AI_PROVIDER") or DEFAULT_AI_PROVIDER).strip().lower()
    if selected in {"google", "gemini"}:
        from worker.gemini_client import GeminiFormatter

        return GeminiFormatter()
    if selected == "groq":
        from worker.groq_client import GroqFormatter

        return GroqFormatter()
    raise RuntimeError(
        f"Unsupported AI_PROVIDER {selected!r}; choose 'groq' or 'google'."
    )
