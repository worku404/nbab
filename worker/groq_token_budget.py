"""Token estimation and adaptive TPM budgeting for Groq requests."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class GroqTpmWindow:
    """Token usage reported by Groq for the current organization window."""

    limit_tokens: int | None
    used_tokens: int | None
    requested_tokens: int | None
    remaining_tokens: int | None


def estimate_prompt_tokens(text: str) -> int:
    """Conservatively estimate prompt tokens, weighting Ethiopic text heavily."""
    estimate = 0.0
    for character in text:
        codepoint = ord(character)
        if character.isspace():
            estimate += 0.25
        elif 0x1200 <= codepoint <= 0x137F:
            estimate += 1.5
        elif codepoint < 0x80:
            estimate += 1 / 3
        else:
            estimate += 1.0
    return int(estimate * 1.25 + 32)


def parse_groq_tpm_window(diagnostics: Mapping[str, object]) -> GroqTpmWindow | None:
    """Extract the live token window from Groq's error message and rate headers."""
    message = str(diagnostics.get("provider_message") or "")
    has_tpm_context = bool(
        re.search(r"\bTPM\b|tokens?\s+per\s+minute", message, re.IGNORECASE)
    )

    def from_message(label: str) -> int | None:
        match = re.search(
            rf"\b{label}\s*[:=]?\s*([\d,]+)", message, re.IGNORECASE
        )
        return _parse_token_count(match.group(1)) if match else None

    limit_tokens = _parse_token_count(diagnostics.get("rate_limit_tokens"))
    used_tokens = from_message("used")
    requested_tokens = from_message("requested")
    header_remaining = _parse_token_count(diagnostics.get("rate_remaining_tokens"))
    has_request_limit_context = bool(
        re.search(r"\brequested\s*[:=]?\s*[\d,]+", message, re.IGNORECASE)
        and re.search(r"\blimit\s*[:=]?\s*[\d,]+", message, re.IGNORECASE)
    )
    if (
        not has_tpm_context
        and limit_tokens is None
        and header_remaining is None
        and not has_request_limit_context
    ):
        return None

    message_limit = from_message("limit")
    if message_limit is not None:
        limit_tokens = message_limit
    remaining_tokens = header_remaining
    if remaining_tokens is None and limit_tokens is not None and used_tokens is not None:
        remaining_tokens = max(0, limit_tokens - used_tokens)

    if all(
        value is None
        for value in (limit_tokens, used_tokens, requested_tokens, remaining_tokens)
    ):
        return None
    return GroqTpmWindow(
        limit_tokens=limit_tokens,
        used_tokens=used_tokens,
        requested_tokens=requested_tokens,
        remaining_tokens=remaining_tokens,
    )


def fit_completion_tokens_to_remaining_tpm(
    *,
    current_completion_tokens: int,
    estimated_prompt_tokens: int,
    remaining_tokens: int,
    safety_margin: int,
    minimum_completion_tokens: int,
) -> int | None:
    """Return a smaller safe output cap, or None if the remaining window is too small."""
    available_completion = remaining_tokens - estimated_prompt_tokens - safety_margin
    if available_completion < minimum_completion_tokens:
        return None
    return min(current_completion_tokens, available_completion)


def _parse_token_count(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    normalized = str(value).strip().replace(",", "")
    if not normalized.isdigit():
        return None
    return int(normalized)
