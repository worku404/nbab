"""Shared JSON cleanup/parsing and secret-safe log redaction for LLM providers."""

from __future__ import annotations

import json
import re
from typing import Any


_JSON_FENCE_RE = re.compile(
    r"^```(?:json)?\s*\n(.*?)\n```$",
    re.DOTALL | re.IGNORECASE,
)


def safe_log_text(value: object, limit: int = 320) -> str:
    """Redact API keys, Bearer tokens, and control chars before strings reach logs/events."""
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", str(value or ""))
    text = re.sub(r"(?i)\bBearer\s+\S+", "Bearer [redacted]", text)
    text = re.sub(r"AIza[0-9A-Za-z_-]{20,}", "[redacted-api-key]", text)
    text = re.sub(r"gsk_[A-Za-z0-9_-]{12,}", "[redacted-api-key]", text)
    text = re.sub(r"(?i)([?&]key=)[^&\s]+", r"\1[redacted]", text)
    text = re.sub(r"(?i)(api[_ -]?key\s*[:=]\s*)[^\s,;]+", r"\1[redacted]", text)
    return re.sub(r"\s+", " ", text).strip()[:limit]


def strip_json_fences(raw: str) -> str:
    """Strip an outer ```json ... ``` Markdown fence if present."""
    text = raw.strip()
    match = _JSON_FENCE_RE.match(text)
    return match.group(1).strip() if match else text


def parse_json_payload(
    raw: str,
    *,
    error_cls: type[Exception],
    provider_name: str,
    label: str,
    expect_array: bool = False,
    expect_object: bool = False,
) -> Any:
    """Parse raw model output into JSON with uniform malformed-response errors."""
    cleaned = strip_json_fences(raw)
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise error_cls(f"{provider_name} returned invalid {label} JSON: {exc}") from exc

    if expect_array and isinstance(parsed, dict) and isinstance(parsed.get("items"), list):
        parsed = parsed["items"]

    if expect_array and not isinstance(parsed, list):
        raise error_cls(f"{provider_name} {label} response must be a JSON array.")
    if expect_object and not isinstance(parsed, dict):
        raise error_cls(f"{provider_name} {label} response must be a JSON object.")
    return parsed
