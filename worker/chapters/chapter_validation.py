"""Validation for translations of source-owned chapter parts."""

from __future__ import annotations

from typing import Any

from worker.formatters.formatter_errors import FormatterAlignmentError


def validate_translation_response(payload: Any) -> tuple[str, str]:
    if not isinstance(payload, dict):
        raise FormatterAlignmentError("Translation response must be an object.")
    translated_title = payload.get("title_am")
    if not isinstance(translated_title, str) or not translated_title.strip():
        raise FormatterAlignmentError("Translation returned an empty Amharic chapter title.")
    translation = payload.get("translation")
    if not isinstance(translation, str) or not translation.strip():
        raise FormatterAlignmentError("Translation returned empty Amharic text.")
    return translated_title.strip(), translation.strip()
