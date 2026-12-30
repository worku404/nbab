"""Groq formatter error types, HTTP/SDK diagnostics, and rate-limit classification."""

from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import unescape
import json
import math
import re
from typing import Any, Mapping, Optional

from worker.formatters.formatter_errors import (
    FormatterMalformedResponseError,
    FormatterRecoverableRequestError,
    FormatterRequestTooLargeError,
    FormatterTruncatedResponseError,
)
from worker.formatters.groq_token_budget import (
    is_groq_tpd_limit,
    parse_groq_tpm_window,
)
from worker.providers.json_utils import safe_log_text as _safe_text


class GroqError(RuntimeError):
    """Base error for Groq formatter failures."""


class GroqConfigError(GroqError):
    """Missing or invalid Groq configuration."""


class GroqRateLimitError(GroqError):
    """A temporary provider, quota, or network error that can be retried."""

    def __init__(
        self, message: str, diagnostics: Optional[Mapping[str, object]] = None
    ) -> None:
        super().__init__(message)
        self.diagnostics = dict(diagnostics or {})


class GroqDailyQuotaExceededError(GroqRateLimitError):
    """Groq reports that a model's daily token quota has been exhausted."""


class GroqRequestTooLargeError(GroqError, FormatterRequestTooLargeError):
    """The prompt plus requested output exceeds the provider's token budget."""

    def __init__(
        self, message: str, diagnostics: Optional[Mapping[str, object]] = None
    ) -> None:
        self.diagnostics = dict(diagnostics or {})
        status = self.diagnostics.get("http_status")
        http_status = (
            status if isinstance(status, int) and not isinstance(status, bool) else 413
        )
        FormatterRequestTooLargeError.__init__(
            self,
            message,
            http_status=http_status,
            provider_code=str(self.diagnostics.get("provider_code") or "rate_limit_exceeded"),
        )


class GroqRetryWindowExceededError(GroqRateLimitError):
    """The configured total retry window for a Groq request was exhausted."""


class GroqKeyRejectedError(GroqError):
    """The current key was rejected and should be quarantined."""

    def __init__(
        self, message: str, diagnostics: Optional[Mapping[str, object]] = None
    ) -> None:
        super().__init__(message)
        self.diagnostics = dict(diagnostics or {})


class GroqPermissionError(GroqError):
    """The request was denied by a project, model, or edge permission rule."""

    def __init__(
        self, message: str, diagnostics: Optional[Mapping[str, object]] = None
    ) -> None:
        super().__init__(message)
        self.diagnostics = dict(diagnostics or {})


class GroqMalformedResponseError(GroqError, FormatterMalformedResponseError):
    """Groq returned a response that could not be parsed or used."""


class GroqRecoverableBadRequestError(GroqError, FormatterRecoverableRequestError):
    """A Groq HTTP 400 that can be handled by bounded request-level recovery."""

    def __init__(
        self,
        message: str,
        diagnostics: Optional[Mapping[str, object]] = None,
        *,
        structured_output: bool = False,
    ) -> None:
        self.diagnostics = dict(diagnostics or {})
        FormatterRecoverableRequestError.__init__(
            self,
            message,
            http_status=400,
            provider_code=str(self.diagnostics.get("provider_code") or ""),
            structured_output=structured_output,
        )


class GroqStructuredOutputError(GroqRecoverableBadRequestError):
    """Groq rejected generated structured output with json_validate_failed."""

    def __init__(
        self, message: str, diagnostics: Optional[Mapping[str, object]] = None
    ) -> None:
        super().__init__(message, diagnostics, structured_output=True)


class GroqTruncatedResponseError(
    GroqMalformedResponseError, FormatterTruncatedResponseError
):
    """Groq stopped before completing a structured response."""


def failure_kind(exc: Exception) -> str:
    if isinstance(exc, GroqRequestTooLargeError):
        return "request_too_large"
    if isinstance(exc, GroqDailyQuotaExceededError):
        return "daily_token_quota"
    if isinstance(exc, GroqRetryWindowExceededError):
        return "retry_window_exhausted"
    if isinstance(exc, GroqTruncatedResponseError):
        return "max_tokens"
    if isinstance(exc, GroqStructuredOutputError):
        return "structured_output_validation"
    if isinstance(exc, GroqRecoverableBadRequestError):
        return "recoverable_http_400"
    if isinstance(exc, GroqKeyRejectedError):
        return "key_rejected"
    if isinstance(exc, GroqPermissionError):
        return "permission_denied"
    message = str(exc).lower()
    if "timed out" in message or "timeout" in message:
        return "timeout"
    if "network error" in message:
        return "network"
    match = re.search(r"http\s+(\d{3})", message)
    return f"http_{match.group(1)}" if match else type(exc).__name__


def provider_error_diagnostics(
    raw_body: str, status: int, headers: Any
) -> dict[str, object]:
    """Extract bounded, non-secret API error and rate-limit details."""
    result: dict[str, object] = {"http_status": status}
    try:
        payload = json.loads(raw_body)
    except (TypeError, json.JSONDecodeError):
        payload = None
    error = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(error, dict):
        if error.get("type"):
            result["provider_status"] = _safe_text(error["type"], 80)
        if error.get("code") is not None:
            result["provider_code"] = _safe_text(error["code"], 80)
        if error.get("message"):
            result["provider_message"] = _safe_text(error["message"])
        failed_generation = error.get("failed_generation")
        if isinstance(failed_generation, str):
            result["failed_generation_chars"] = len(failed_generation)

    if "provider_message" not in result and raw_body.strip():
        plain_body = unescape(re.sub(r"<[^>]*>", " ", raw_body))
        result["provider_message"] = _safe_text(plain_body)

    if headers is not None:
        for header, field in (
            ("Retry-After", "retry_after"),
            ("x-ratelimit-limit-requests", "rate_limit_requests"),
            ("x-ratelimit-remaining-requests", "rate_remaining_requests"),
            ("x-ratelimit-reset-requests", "rate_reset_requests"),
            ("x-ratelimit-limit-tokens", "rate_limit_tokens"),
            ("x-ratelimit-remaining-tokens", "rate_remaining_tokens"),
            ("x-ratelimit-reset-tokens", "rate_reset_tokens"),
        ):
            try:
                value = headers.get(header)
            except (AttributeError, TypeError):
                value = None
            if value:
                result[field] = _safe_text(value, 80)
    return result


def sdk_error_diagnostics(exc: Exception) -> dict[str, object]:
    """Extract bounded provider details from an official SDK exception."""
    response = getattr(exc, "response", None)
    raw_body = ""
    try:
        raw_body = response.text if response is not None else ""
    except (AttributeError, UnicodeDecodeError):
        raw_body = ""
    status = getattr(exc, "status_code", None)
    headers = getattr(response, "headers", None)
    if status is None:
        return {}
    return provider_error_diagnostics(raw_body, int(status), headers)


def provider_cause(diagnostics: Mapping[str, object]) -> str:
    parts = []
    if diagnostics.get("provider_status"):
        parts.append(str(diagnostics["provider_status"]))
    if diagnostics.get("provider_code"):
        parts.append(f"code={diagnostics['provider_code']}")
    if diagnostics.get("provider_message"):
        parts.append(str(diagnostics["provider_message"]))
    if diagnostics.get("retry_after"):
        parts.append(f"retry_after={diagnostics['retry_after']}")
    if diagnostics.get("rate_remaining_requests") is not None:
        parts.append(f"remaining_requests={diagnostics['rate_remaining_requests']}")
    if diagnostics.get("rate_remaining_tokens") is not None:
        parts.append(f"remaining_tokens={diagnostics['rate_remaining_tokens']}")
    return _safe_text("; ".join(parts), 700) or "provider supplied no further error details"


def retry_after_seconds(diagnostics: Mapping[str, object]) -> Optional[float]:
    raw = diagnostics.get("retry_after")
    if raw is None or isinstance(raw, bool) or not isinstance(raw, (str, int, float)):
        return None
    retry_after = str(raw).strip()
    if re.fullmatch(r"\d+(?:\.\d+)?s", retry_after, re.IGNORECASE):
        retry_after = retry_after[:-1]
    try:
        delay = float(retry_after)
    except ValueError:
        try:
            retry_at = parsedate_to_datetime(retry_after)
        except (TypeError, ValueError, OverflowError):
            return None
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=timezone.utc)
        delay = (retry_at - datetime.now(timezone.utc)).total_seconds()
    if not math.isfinite(delay):
        return None
    return max(0.0, delay)


def classify_rate_limit(diagnostics: Mapping[str, object], cause: str) -> GroqError:
    provider_code = str(diagnostics.get("provider_code") or "").lower()
    if is_groq_tpd_limit(diagnostics):
        return GroqDailyQuotaExceededError(
            f"Groq's daily model token quota is exhausted: {cause}",
            {**diagnostics, "quota_period": "day"},
        )
    if provider_code == "rate_limit_exceeded":
        tpm_window = parse_groq_tpm_window(diagnostics)
        if (
            tpm_window is not None
            and tpm_window.requested_tokens is not None
            and tpm_window.limit_tokens is not None
            and tpm_window.requested_tokens > tpm_window.limit_tokens
        ):
            return GroqRequestTooLargeError(
                f"Groq request exceeds the provider token budget: {cause}", diagnostics
            )
        return GroqRateLimitError(
            f"Groq API token rate limit is temporarily exhausted: {cause}", diagnostics
        )
    return GroqRateLimitError(f"Groq API rate limited the request: {cause}", diagnostics)
