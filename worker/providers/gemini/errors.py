"""Gemini error types and HTTP/retry error parsing and aggregation."""

from __future__ import annotations

import json
import re
from typing import Any, Mapping, Optional, Sequence

from worker.formatters.formatter_errors import (
    FormatterError,
    FormatterMalformedResponseError,
    FormatterTruncatedResponseError,
)

MIN_QUOTA_COOLDOWN_SECONDS = 60
MAX_QUOTA_COOLDOWN_SECONDS = 86_400


class GeminiError(FormatterError):
    """Structured error raised when Gemini cannot satisfy a request."""

    def __init__(
        self,
        message: str,
        http_status: int = 502,
        retry_after_seconds: Optional[int] = None,
        details: Optional[dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.http_status = http_status
        self.retry_after_seconds = retry_after_seconds
        self.details = details


class GeminiConfigError(GeminiError):
    """Raised when required Gemini API keys or model configuration are missing."""


class GeminiMalformedResponseError(GeminiError, FormatterMalformedResponseError):
    """Raised when Gemini returns invalid JSON or fails structured schema shape."""


class GeminiTruncatedResponseError(
    GeminiMalformedResponseError, FormatterTruncatedResponseError
):
    """Raised when Gemini hits MAX_TOKENS and truncates structured output."""


def parse_retry_delay_seconds(
    error_payload: dict[str, Any],
    headers: object = None,
) -> Optional[int]:
    if headers is not None:
        try:
            retry_after = headers.get("retry-after") or headers.get("Retry-After")
        except (AttributeError, TypeError):
            retry_after = None
        if retry_after and str(retry_after).strip().isdigit():
            return max(
                MIN_QUOTA_COOLDOWN_SECONDS,
                min(int(str(retry_after).strip()), MAX_QUOTA_COOLDOWN_SECONDS),
            )

    error = error_payload.get("error")
    details = error.get("details", []) if isinstance(error, dict) else []
    if isinstance(details, list):
        for entry in details:
            if not isinstance(entry, dict):
                continue
            retry_delay = entry.get("retryDelay")
            if isinstance(retry_delay, str):
                match = re.match(r"^(\d+(?:\.\d+)?)s$", retry_delay.strip())
                if match:
                    secs = int(float(match.group(1)))
                    return max(
                        MIN_QUOTA_COOLDOWN_SECONDS,
                        min(secs, MAX_QUOTA_COOLDOWN_SECONDS),
                    )
    return None


def parse_error_response(
    status_code: int,
    body_bytes: bytes,
    headers: object = None,
) -> tuple[Optional[str], Optional[int]]:
    raw_text = body_bytes.decode("utf-8", errors="replace")
    try:
        error_payload = json.loads(raw_text)
    except (ValueError, TypeError):
        return raw_text[:300], None

    if not isinstance(error_payload, dict):
        return raw_text[:300], None

    api_error = error_payload.get("error")
    if isinstance(api_error, dict):
        message = api_error.get("message") or error_payload.get("message")
    else:
        message = error_payload.get("message")

    retry_delay = (
        parse_retry_delay_seconds(error_payload, headers)
        if status_code == 429
        else None
    )
    return (str(message) if message is not None else None), retry_delay


def _format_wait_hint(seconds: Optional[int]) -> str:
    if not seconds or seconds <= 0:
        return "in a moment"
    if seconds < 120:
        return f"in ~{seconds}s"
    if seconds < 7200:
        return f"in ~{max(1, round(seconds / 60))}m"
    return f"in ~{max(1, round(seconds / 3600))}h"


def build_aggregated_failure(
    model_name: str,
    failures: Sequence[Mapping[str, Any]],
) -> GeminiError:
    if not failures:
        return GeminiError(f"All API keys failed for {model_name}.", http_status=503)

    counts: dict[str, int] = {"400": 0, "429": 0, "503": 0, "auth": 0, "404": 0, "network": 0}
    min_retry: Optional[int] = None
    sample_error = dict(failures[-1])

    for err in failures:
        status = err.get("status")
        msg = str(err.get("message") or "").lower()
        retry = err.get("retry_after_seconds")
        if isinstance(retry, int) and (min_retry is None or retry < min_retry):
            min_retry = retry

        if status == 400:
            counts["400"] += 1
        elif status == 429 and any(
            frag in msg for frag in ("high demand", "temporarily unavailable", "overloaded", "spikes in demand")
        ):
            counts["503"] += 1
        elif status == 429:
            counts["429"] += 1
        elif status in (401, 403):
            counts["auth"] += 1
        elif status == 404:
            counts["404"] += 1
        elif status in (500, 502, 503, 504):
            counts["503"] += 1
        else:
            counts["network"] += 1

    if counts["400"] > 0:
        msg_lower = str(sample_error.get("message") or "").lower()
        if any(
            frag in msg_lower
            for frag in ("token", "context", "too large", "prompt too long", "request size")
        ):
            return GeminiError(
                "The prompt is too long for the current model. Split it into smaller parts and try again.",
                http_status=400,
                details=sample_error,
            )
        return GeminiError(
            str(sample_error.get("message") or "Gemini rejected the request payload."),
            http_status=400,
            details=sample_error,
        )

    if counts["429"] > 0 and counts["429"] >= counts["503"]:
        wait_hint = _format_wait_hint(min_retry)
        return GeminiError(
            f"All API keys for {model_name} are over quota right now. Switch to another model or retry {wait_hint}.",
            http_status=429,
            retry_after_seconds=min_retry,
            details={"counts": counts, "last_error": sample_error},
        )

    if counts["503"] > 0:
        wait_hint = _format_wait_hint(min_retry)
        return GeminiError(
            f"{model_name} is temporarily overloaded right now. Switch to another model or try again {wait_hint}.",
            http_status=503,
            retry_after_seconds=min_retry,
            details={"counts": counts, "last_error": sample_error},
        )

    if counts["auth"] > 0 and counts["network"] == 0 and counts["404"] == 0:
        return GeminiError(
            "All configured API keys were rejected (invalid key, disabled API, or restriction mismatch).",
            http_status=502,
            details={"counts": counts, "last_error": sample_error},
        )

    if counts["404"] > 0 and counts["network"] == 0:
        return GeminiError(
            f"{model_name} is unavailable on the active API keys. Switch to another model.",
            http_status=503,
            details={"counts": counts, "last_error": sample_error},
        )

    net_detail = sample_error.get("message") or "Network timeout"
    return GeminiError(
        f"Network error while contacting Gemini ({model_name}): {net_detail}",
        http_status=502,
        details={"counts": counts, "last_error": sample_error},
    )
