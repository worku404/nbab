"""Groq text formatter with independent configuration, key rotation, and diagnostics."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html import unescape
import json
import logging
import math
import os
import re
import time
from typing import TYPE_CHECKING, Any, Callable, Mapping, Optional, Sequence

if TYPE_CHECKING:
    from worker.toc_detector import TocEntry

from worker.formatter_errors import (
    FormatterMalformedResponseError,
    FormatterRecoverableRequestError,
    FormatterRequestTooLargeError,
    FormatterTruncatedResponseError,
)
from worker.formatter_settings import DEFAULT_API_TIMEOUT_SECONDS
from worker.groq_token_budget import (
    estimate_prompt_tokens,
    fit_completion_tokens_to_remaining_tpm,
    parse_groq_tpm_window,
)
from worker.language_detection import (
    LANGUAGE_AMHARIC,
    LANGUAGE_ENGLISH,
    LANGUAGE_MIXED,
    SUPPORTED_LANGUAGE_MODES,
)
from worker.prompts import (
    METADATA_SCHEMA,
    STRUCTURED_CHUNK_SCHEMA,
    TOC_EXTRACTION_SCHEMA,
    heading_selection_prompt,
    metadata_prompt,
    structured_chunk_prompt,
    toc_prompt,
)
from worker.providers.json_utils import (
    parse_json_payload,
    safe_log_text as _safe_text,
    strip_json_fences as _strip_json_fences,
)
from worker.providers.key_pool import RoundRobinKeyPool


DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
DEFAULT_GROQ_API_BASE_URL = "https://api.groq.com"
DEFAULT_TIMEOUT_SECONDS = DEFAULT_API_TIMEOUT_SECONDS
DEFAULT_MAX_COMPLETION_TOKENS = 8192
DEFAULT_TPM_LIMIT = 8000
DEFAULT_TPM_SAFETY_MARGIN = 512
MIN_REQUEST_COMPLETION_TOKENS = 256
MIN_STRUCTURED_COMPLETION_TOKENS = 1536
METADATA_MAX_COMPLETION_TOKENS = 512
TOC_MAX_COMPLETION_TOKENS = 1024
STRUCTURED_MAX_COMPLETION_TOKENS = 4096
DEFAULT_BACKOFF_SECONDS = (2.0, 4.0, 8.0, 16.0)
DEFAULT_MAX_RETRY_WINDOW_SECONDS = 10 * 60
PAGE_HINT_SLACK_PAGES = 3

logger = logging.getLogger(__name__)

_KEY_ENV_NAMES = (
    "GROQ_API_KEY",
    "GROQ_API1_KEY",
    "GROQ_API2_KEY",
    "GROQ_API3_KEY",
    "GROQ_API4_KEY",
    "GROQ_API5_KEY",
    "GROQ_API6_KEY",
    "GROQ_API7_KEY",
    "GROQ_API8_KEY",
    "GROQ_API9_KEY",
    "GROQ_API10_KEY",
    # "GROQ_API11_KEY",
    # "GROQ_API12_KEY",
)

_SCHEMA_TYPE_NAMES = {
    "OBJECT": "object",
    "ARRAY": "array",
    "STRING": "string",
    "INTEGER": "integer",
    "NUMBER": "number",
    "BOOLEAN": "boolean",
}


class GroqError(RuntimeError):
    """Base error for Groq formatter failures."""


class GroqConfigError(GroqError):
    """Missing or invalid Groq configuration."""


class GroqRateLimitError(GroqError):
    """A temporary provider, quota, or network error that can be retried."""

    def __init__(self, message: str, diagnostics: Optional[Mapping[str, object]] = None) -> None:
        super().__init__(message)
        self.diagnostics = dict(diagnostics or {})


class GroqRequestTooLargeError(GroqError, FormatterRequestTooLargeError):
    """The prompt plus requested output exceeds the provider's token budget."""

    def __init__(self, message: str, diagnostics: Optional[Mapping[str, object]] = None) -> None:
        self.diagnostics = dict(diagnostics or {})
        status = self.diagnostics.get("http_status")
        http_status = status if isinstance(status, int) and not isinstance(status, bool) else 413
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

    def __init__(self, message: str, diagnostics: Optional[Mapping[str, object]] = None) -> None:
        super().__init__(message)
        self.diagnostics = dict(diagnostics or {})


class GroqPermissionError(GroqError):
    """The request was denied by a project, model, or edge permission rule."""

    def __init__(self, message: str, diagnostics: Optional[Mapping[str, object]] = None) -> None:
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


def _failure_kind(exc: Exception) -> str:
    if isinstance(exc, GroqRequestTooLargeError):
        return "request_too_large"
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


def _provider_error_diagnostics(raw_body: str, status: int, headers: Any) -> dict[str, object]:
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
        # Cloudflare edge denials can be plain text or HTML rather than Groq's
        # JSON error envelope; retain a short safe excerpt so HTTP 403s are useful.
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


def _sdk_error_diagnostics(exc: Exception) -> dict[str, object]:
    """Extract bounded provider details from an official SDK exception."""
    response = getattr(exc, "response", None)
    raw_body = ""
    try:
        raw_body = response.text if response is not None else ""
    except Exception:
        pass
    status = getattr(exc, "status_code", None)
    headers = getattr(response, "headers", None)
    if status is None:
        return {}
    return _provider_error_diagnostics(raw_body, int(status), headers)


def _provider_cause(diagnostics: Mapping[str, object]) -> str:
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


def _retry_after_seconds(diagnostics: Mapping[str, object]) -> Optional[float]:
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


def _classify_rate_limit(diagnostics: Mapping[str, object], cause: str) -> GroqError:
    provider_code = str(diagnostics.get("provider_code") or "").lower()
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


def _convert_schema(schema: Any) -> Any:
    """Convert the shared schema format to Groq/OpenAI JSON Schema."""
    if isinstance(schema, list):
        return [_convert_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema

    converted = {key: _convert_schema(value) for key, value in schema.items() if key != "nullable"}
    schema_type = schema.get("type")
    if isinstance(schema_type, str):
        converted_type = _SCHEMA_TYPE_NAMES.get(schema_type.upper(), schema_type.lower())
        converted["type"] = [converted_type, "null"] if schema.get("nullable") else converted_type
    elif schema.get("nullable") and "type" in converted:
        value_type = converted["type"]
        converted["type"] = value_type if isinstance(value_type, list) else [value_type, "null"]

    if converted.get("type") == "object":
        properties = converted.get("properties") or {}
        converted["properties"] = properties
        converted["required"] = list(converted.get("required") or properties.keys())
        converted["additionalProperties"] = False
    return converted


def _schema_for_groq(schema: dict) -> tuple[dict, bool]:
    converted = _convert_schema(schema)
    if converted.get("type") != "array":
        return converted, False
    # Strict structured output expects a closed object root; wrap array schemas
    # and unwrap the sole `items` property after parsing the model response.
    return (
        {
            "type": "object",
            "properties": {"items": converted},
            "required": ["items"],
            "additionalProperties": False,
        },
        True,
    )


def _parse_json(raw: str, label: str, expect_array: bool = False) -> Any:
    return parse_json_payload(
        raw,
        error_cls=GroqMalformedResponseError,
        provider_name="Groq",
        label=label,
        expect_array=expect_array,
    )


@dataclass(frozen=True)
class GroqConfig:
    """Validated Groq configuration loaded from environment variables."""

    api_keys: tuple[str, ...]
    api_key_names: tuple[str, ...]
    model: str = DEFAULT_GROQ_MODEL
    api_base_url: str = DEFAULT_GROQ_API_BASE_URL
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS
    max_retry_window_seconds: int = DEFAULT_MAX_RETRY_WINDOW_SECONDS
    max_completion_tokens: int = DEFAULT_MAX_COMPLETION_TOKENS
    tpm_limit: int = DEFAULT_TPM_LIMIT
    tpm_safety_margin: int = DEFAULT_TPM_SAFETY_MARGIN
    diagnostics_enabled: bool = False

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "GroqConfig":
        source = env if env is not None else os.environ
        keys: list[str] = []
        names: list[str] = []
        for name in _KEY_ENV_NAMES:
            value = (source.get(name) or "").strip()
            if value and value not in keys:
                keys.append(value)
                names.append(name)
        if not keys:
            expected = ", ".join(_KEY_ENV_NAMES)
            raise GroqConfigError(f"Missing Groq API keys. Configure at least one of: {expected}.")

        model = (source.get("GROQ_MODEL") or DEFAULT_GROQ_MODEL).strip()
        if not model:
            raise GroqConfigError("GROQ_MODEL cannot be empty.")
        timeout_raw = (source.get("GROQ_TIMEOUT_SECONDS") or "").strip()
        retry_window_raw = (source.get("GROQ_MAX_RETRY_WINDOW_SECONDS") or "").strip()
        token_raw = (source.get("GROQ_MAX_COMPLETION_TOKENS") or "").strip()
        tpm_raw = (source.get("GROQ_TPM_LIMIT") or "").strip()
        safety_raw = (source.get("GROQ_TPM_SAFETY_MARGIN") or "").strip()
        timeout = int(timeout_raw) if timeout_raw.isdigit() else DEFAULT_TIMEOUT_SECONDS
        if retry_window_raw:
            if not retry_window_raw.isdigit() or int(retry_window_raw) <= 0:
                raise GroqConfigError(
                    f"Invalid GROQ_MAX_RETRY_WINDOW_SECONDS: {retry_window_raw!r}"
                )
            max_retry_window = int(retry_window_raw)
        else:
            max_retry_window = DEFAULT_MAX_RETRY_WINDOW_SECONDS
        max_tokens = int(token_raw) if token_raw.isdigit() else DEFAULT_MAX_COMPLETION_TOKENS
        tpm_limit = int(tpm_raw) if tpm_raw.isdigit() else DEFAULT_TPM_LIMIT
        tpm_safety_margin = (
            int(safety_raw) if safety_raw.isdigit() else DEFAULT_TPM_SAFETY_MARGIN
        )
        if tpm_limit <= MIN_REQUEST_COMPLETION_TOKENS:
            raise GroqConfigError("GROQ_TPM_LIMIT must exceed 256 tokens.")
        if tpm_safety_margin < 0 or tpm_safety_margin >= tpm_limit:
            raise GroqConfigError("GROQ_TPM_SAFETY_MARGIN must be below GROQ_TPM_LIMIT.")
        api_base_url = (source.get("GROQ_API_BASE_URL") or DEFAULT_GROQ_API_BASE_URL).strip()
        api_base_url = api_base_url.rstrip("/")
        # Older configurations used the REST endpoint path. The official SDK
        # appends /openai/v1/chat/completions itself, so normalize that legacy value.
        if api_base_url.lower().endswith("/openai/v1"):
            api_base_url = api_base_url[:-len("/openai/v1")]
        if not api_base_url:
            raise GroqConfigError("GROQ_API_BASE_URL cannot be empty.")
        diagnostics = (
            (source.get("PDF_RUNTIME") or "").strip().lower() == "local"
            or (source.get("GROQ_DIAGNOSTICS") or "").strip().lower()
            in {"1", "true", "yes", "on"}
        )
        return cls(
            api_keys=tuple(keys),
            api_key_names=tuple(names),
            model=model,
            api_base_url=api_base_url,
            timeout_seconds=max(15, timeout),
            max_retry_window_seconds=max_retry_window,
            max_completion_tokens=max(1024, max_tokens),
            tpm_limit=tpm_limit,
            tpm_safety_margin=tpm_safety_margin,
            diagnostics_enabled=diagnostics,
        )


class _GroqKeyPool(RoundRobinKeyPool):
    """Thread-safe round-robin key pool that quarantines rejected credentials."""

    def __init__(self, keys: tuple[str, ...], names: tuple[str, ...]) -> None:
        super().__init__(
            keys=keys,
            names=names,
            exhausted_error_cls=GroqConfigError,
            exhausted_message="All configured Groq API keys were rejected.",
        )


class GroqFormatter:
    """Implement the shared formatter contract using Groq Chat Completions."""

    provider = "groq"

    def __init__(
        self,
        config: Optional[GroqConfig] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        backoff_seconds: tuple[float, ...] = DEFAULT_BACKOFF_SECONDS,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self._config = config or GroqConfig.from_env()
        self._pool = _GroqKeyPool(self._config.api_keys, self._config.api_key_names)
        try:
            import groq as groq_sdk
        except ImportError as exc:
            raise GroqConfigError(
                "The Groq Python SDK is missing. Install worker dependencies with "
                "`pip install -r worker/requirements.txt`."
            ) from exc
        self._groq_sdk = groq_sdk
        try:
            self._client = groq_sdk.Groq(
                api_key=self._config.api_keys[0],
                base_url=self._config.api_base_url,
                timeout=self._config.timeout_seconds,
                # Keep retries in this adapter so every attempt is visible and key rotation
                # remains coordinated with the existing bounded backoff policy.
                max_retries=0,
            )
        except Exception as exc:
            raise GroqConfigError(f"Could not initialize the Groq SDK: {_safe_text(exc)}") from exc
        self._sleep = sleep_fn
        self._backoff_seconds = backoff_seconds
        self._clock = clock_fn
        self._retry_observer: Optional[Callable[[dict[str, object]], None]] = None
        self._language_mode = LANGUAGE_MIXED
        self._source_mode = "mixed"

    @property
    def model(self) -> str:
        return self._config.model

    def set_retry_observer(
        self, observer: Optional[Callable[[dict[str, object]], None]]
    ) -> None:
        self._retry_observer = observer

    def set_prompt_context(
        self,
        language_mode: str,
        source_mode: str,
        *,
        processing_mode: str = "standard",
    ) -> None:
        from worker.prompts.summarization import validate_processing_mode

        self._language_mode = (
            language_mode if language_mode in SUPPORTED_LANGUAGE_MODES else LANGUAGE_MIXED
        )
        self._source_mode = source_mode if source_mode in {"ocr", "native", "mixed"} else "mixed"
        self._processing_mode = validate_processing_mode(processing_mode)

    def generate_text(
        self,
        prompt: str,
        temperature: float = 0.2,
        response_schema: Optional[dict] = None,
        request_label: str = "unlabeled",
        semantic_attempt: int = 1,
        max_completion_tokens: Optional[int] = None,
    ) -> str:
        """Call Groq with bounded key rotation and transparent safe diagnostics."""
        if not prompt or not prompt.strip():
            raise ValueError("Prompt must not be empty.")

        wrapped_array = False
        wire_schema = None
        if response_schema is not None:
            wire_schema, wrapped_array = _schema_for_groq(response_schema)
        wire_prompt = prompt
        if wrapped_array:
            wire_prompt += (
                "\n\nReturn the requested array as the value of a single top-level JSON "
                "object property named items. Do not add any other properties."
            )

        estimate_input = wire_prompt
        estimated_prompt_tokens = estimate_prompt_tokens(estimate_input)
        is_structured_chunk = request_label.startswith("structured_chunk=")
        if request_label == "metadata":
            stage_completion_cap = METADATA_MAX_COMPLETION_TOKENS
        elif request_label.startswith("toc"):
            stage_completion_cap = TOC_MAX_COMPLETION_TOKENS
        elif is_structured_chunk:
            stage_completion_cap = STRUCTURED_MAX_COMPLETION_TOKENS
        else:
            stage_completion_cap = min(2048, self._config.max_completion_tokens)
        min_completion_tokens = (
            MIN_STRUCTURED_COMPLETION_TOKENS
            if is_structured_chunk
            else MIN_REQUEST_COMPLETION_TOKENS
        )
        requested_completion_cap = min(
            self._config.max_completion_tokens,
            max_completion_tokens if max_completion_tokens is not None else stage_completion_cap,
        )
        available_completion_tokens = (
            self._config.tpm_limit
            - self._config.tpm_safety_margin
            - estimated_prompt_tokens
        )
        if available_completion_tokens < min_completion_tokens:
            diagnostics = {
                "estimated_prompt_tokens": estimated_prompt_tokens,
                "rate_limit_tokens": self._config.tpm_limit,
            }
            raise GroqRequestTooLargeError(
                f"Estimated Groq prompt is too large for the configured "
                f"{self._config.tpm_limit}-token TPM budget ({estimated_prompt_tokens} estimated input tokens; "
                f"need at least {min_completion_tokens} completion tokens).",
                diagnostics,
            )
        request_completion_tokens = min(
            requested_completion_cap,
            available_completion_tokens,
        )

        rounds = len(self._backoff_seconds) + 1
        initial_key_count = self._pool.size
        max_api_attempts = initial_key_count * rounds
        retry_window_seconds = self._config.max_retry_window_seconds
        retry_deadline = self._clock() + retry_window_seconds
        api_attempt = 0
        last_error: Optional[Exception] = None
        last_key_slot = "unknown_key_slot"
        retry_window_exhausted = False
        for round_index in range(rounds):
            round_retry_after: Optional[float] = None
            if self._clock() >= retry_deadline:
                retry_window_exhausted = True
                break
            keys_to_try = self._pool.size
            for _ in range(keys_to_try):
                remaining_seconds = retry_deadline - self._clock()
                if remaining_seconds <= 0:
                    retry_window_exhausted = True
                    break
                api_key = self._pool.next_key()
                key_slot = self._pool.label_for(api_key)
                last_key_slot = key_slot
                api_attempt += 1
                started_at = self._clock()
                request_timeout = min(float(self._config.timeout_seconds), remaining_seconds)
                try:
                    return self._call_api(
                        api_key,
                        wire_prompt,
                        temperature=temperature,
                        response_schema=wire_schema,
                        request_label=request_label,
                        semantic_attempt=semantic_attempt,
                        api_attempt=api_attempt,
                        started_at=started_at,
                        timeout_seconds=request_timeout,
                        max_completion_tokens=request_completion_tokens,
                    )
                except GroqKeyRejectedError as exc:
                    last_error = exc
                    self._pool.mark_dead(api_key)
                    cause = _provider_cause(exc.diagnostics) if exc.diagnostics else _safe_text(exc)
                    if self._retry_observer is not None and self._pool.size > 0:
                        try:
                            self._retry_observer({
                                **exc.diagnostics,
                                "event_type": "ai_api_retry",
                                "provider": self.provider,
                                "model": self._config.model,
                                "request_label": request_label,
                                "semantic_attempt": semantic_attempt,
                                "api_attempt": api_attempt,
                                "max_api_attempts": max_api_attempts,
                                "failure_kind": _failure_kind(exc),
                                "key_slot": key_slot,
                                "provider_cause": cause,
                            })
                        except Exception:
                            logger.exception("AI retry observer failed; key rotation continues.")
                    logger.warning(
                        "Groq key rejected: model=%s request=%s key_slot=%s http_status=%s failure_kind=%s healthy_keys=%d cause=%s",
                        self._config.model,
                        request_label,
                        key_slot,
                        exc.diagnostics.get("http_status", "unavailable"),
                        _failure_kind(exc),
                        self._pool.size,
                        cause,
                    )
                    if self._pool.size == 0:
                        break
                except GroqRateLimitError as exc:
                    last_error = exc
                    cause = _provider_cause(exc.diagnostics) if exc.diagnostics else _safe_text(exc)
                    provider_retry_after = _retry_after_seconds(exc.diagnostics)
                    if provider_retry_after is not None:
                        round_retry_after = max(
                            round_retry_after or 0.0, provider_retry_after
                        )

                    tpm_window = parse_groq_tpm_window(exc.diagnostics)
                    if tpm_window is not None and tpm_window.remaining_tokens is not None:
                        adjusted_cap = fit_completion_tokens_to_remaining_tpm(
                            current_completion_tokens=request_completion_tokens,
                            estimated_prompt_tokens=estimated_prompt_tokens,
                            remaining_tokens=tpm_window.remaining_tokens,
                            safety_margin=self._config.tpm_safety_margin,
                            minimum_completion_tokens=min_completion_tokens,
                        )
                        if (
                            adjusted_cap is not None
                            and adjusted_cap < request_completion_tokens
                        ):
                            logger.info(
                                "Reducing Groq completion budget after live TPM feedback: "
                                "request=%s key_slot=%s remaining_tokens=%d "
                                "estimated_prompt_tokens=%d old_cap=%d new_cap=%d",
                                request_label,
                                key_slot,
                                tpm_window.remaining_tokens,
                                estimated_prompt_tokens,
                                request_completion_tokens,
                                adjusted_cap,
                            )
                            request_completion_tokens = adjusted_cap
                        elif adjusted_cap is None:
                            logger.info(
                                "Waiting for Groq TPM window reset instead of shrinking completion budget below floor: "
                                "request=%s key_slot=%s remaining_tokens=%d "
                                "estimated_prompt_tokens=%d floor=%d current_cap=%d",
                                request_label,
                                key_slot,
                                tpm_window.remaining_tokens,
                                estimated_prompt_tokens,
                                min_completion_tokens,
                                request_completion_tokens,
                            )

                    retry_details: dict[str, object] = {
                        **exc.diagnostics,
                        "provider": self.provider,
                        "model": self._config.model,
                        "key_slot": key_slot,
                        "retry_round": round_index + 1,
                        "total_rounds": rounds,
                    }
                    event_type = "ai_api_retry"
                    if self._retry_observer is not None:
                        try:
                            self._retry_observer({
                                "event_type": event_type,
                                "provider": self.provider,
                                "request_label": request_label,
                                "semantic_attempt": semantic_attempt,
                                "api_attempt": api_attempt,
                                "max_api_attempts": max_api_attempts,
                                "failure_kind": _failure_kind(exc),
                                "provider_cause": cause,
                                **retry_details,
                            })
                        except Exception:
                            logger.exception("AI retry observer failed; request retry continues.")
                    logger.warning(
                        "Groq request attempt failed: model=%s request=%s key_slot=%s semantic_attempt=%d retry_round=%d/%d api_attempt=%d/%d elapsed_ms=%d http_status=%s failure_kind=%s cause=%s",
                        self._config.model,
                        request_label,
                        key_slot,
                        semantic_attempt,
                        round_index + 1,
                        rounds,
                        api_attempt,
                        max_api_attempts,
                        round((self._clock() - started_at) * 1000),
                        exc.diagnostics.get("http_status", "unavailable"),
                        _failure_kind(exc),
                        cause,
                    )
                except GroqError as exc:
                    if self._config.diagnostics_enabled:
                        logger.error(
                            "Groq request failed: model=%s request=%s semantic_attempt=%d api_attempt=%d failure_kind=%s cause=%s",
                            self._config.model,
                            request_label,
                            semantic_attempt,
                            api_attempt,
                            _failure_kind(exc),
                            _safe_text(exc),
                        )
                    raise

            if retry_window_exhausted:
                break
            if round_index < len(self._backoff_seconds):
                if self._pool.size == 0:
                    break
                delay = max(
                    self._backoff_seconds[round_index], round_retry_after or 0.0
                )
                remaining_seconds = retry_deadline - self._clock()
                if remaining_seconds <= 0:
                    retry_window_exhausted = True
                    break
                self._sleep(min(delay, remaining_seconds))

        if last_error is not None and self._clock() >= retry_deadline:
            retry_window_exhausted = True
        previous_error = last_error
        retry_window_error: Optional[GroqRetryWindowExceededError] = None
        if retry_window_exhausted:
            retry_window_error = GroqRetryWindowExceededError(
                f"Groq retry window of {retry_window_seconds} seconds expired for {request_label}.",
                {
                    "retry_window_seconds": retry_window_seconds,
                    "elapsed_seconds": round(self._clock() - (retry_deadline - retry_window_seconds), 2),
                    "api_attempts": api_attempt,
                    "last_provider_error": _safe_text(previous_error) if previous_error else "",
                },
            )
            last_error = retry_window_error

        if self._retry_observer is not None and last_error is not None:
            diagnostics = getattr(last_error, "diagnostics", {})
            if "http_status" not in diagnostics:
                status_match = re.search(r"HTTP\s+(\d{3})", str(last_error), re.IGNORECASE)
                if status_match:
                    diagnostics = {**diagnostics, "http_status": int(status_match.group(1))}
            try:
                self._retry_observer({
                    **diagnostics,
                    "event_type": "ai_api_failed",
                    "provider": self.provider,
                    "model": self._config.model,
                    "request_label": request_label,
                    "semantic_attempt": semantic_attempt,
                    "api_attempt": api_attempt,
                    "max_api_attempts": api_attempt,
                    "failure_kind": _failure_kind(last_error),
                    "key_slot": last_key_slot,
                    "provider_cause": (
                        _provider_cause(diagnostics)
                        if diagnostics
                        else _safe_text(last_error)
                    ),
                })
            except Exception:
                logger.exception("AI final-failure observer failed.")
        if retry_window_error is not None:
            raise retry_window_error from previous_error
        raise GroqError(
            f"All Groq API keys failed or were rate-limited: {_safe_text(last_error)}"
        ) from last_error

    def _call_api(
        self,
        api_key: str,
        prompt: str,
        temperature: float,
        response_schema: Optional[dict],
        request_label: str,
        semantic_attempt: int,
        api_attempt: int,
        started_at: Optional[float],
        timeout_seconds: float,
        max_completion_tokens: Optional[int] = None,
    ) -> str:
        body: dict[str, Any] = {
            "model": self._config.model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": temperature,
            "max_completion_tokens": (
                max_completion_tokens or self._config.max_completion_tokens
            ),
        }
        if response_schema is not None:
            # Use json_object mode instead of strict json_schema decoding so Groq does not
            # hard-reject borderline outputs with HTTP 400 before Python validation runs.
            body["response_format"] = {"type": "json_object"}
        client = self._client.with_options(
            api_key=api_key,
            timeout=timeout_seconds,
        )
        try:
            raw_response = client.chat.completions.with_raw_response.create(**body)
            headers = raw_response.headers
            completion = raw_response.parse()
        except self._groq_sdk.RateLimitError as exc:
            diagnostics = _sdk_error_diagnostics(exc)
            cause = _provider_cause(diagnostics)
            raise _classify_rate_limit(diagnostics, cause) from exc
        except self._groq_sdk.AuthenticationError as exc:
            diagnostics = _sdk_error_diagnostics(exc)
            cause = _provider_cause(diagnostics)
            raise GroqKeyRejectedError(
                f"Groq API key rejected with HTTP 401: {cause}", diagnostics
            ) from exc
        except self._groq_sdk.PermissionDeniedError as exc:
            diagnostics = _sdk_error_diagnostics(exc)
            cause = _provider_cause(diagnostics)
            raise GroqPermissionError(
                f"Groq request denied with HTTP 403: {cause}", diagnostics
            ) from exc
        except self._groq_sdk.APITimeoutError as exc:
            message = "Groq API request timed out."
            raise GroqRateLimitError(message, {"provider_message": message}) from exc
        except self._groq_sdk.APIConnectionError as exc:
            reason = _safe_text(exc.__cause__ or exc)
            raise GroqRateLimitError(
                f"Groq network error: {reason}",
                {"provider_message": reason},
            ) from exc
        except self._groq_sdk.APIStatusError as exc:
            diagnostics = _sdk_error_diagnostics(exc)
            status = int(exc.status_code)
            cause = _provider_cause(diagnostics)
            if str(diagnostics.get("provider_code") or "").lower() == "rate_limit_exceeded":
                raise _classify_rate_limit(diagnostics, cause) from exc
            if status in {408, 409} or status >= 500:
                raise GroqRateLimitError(
                    f"Groq API temporary HTTP {status}: {cause}", diagnostics
                ) from exc

            response_text = " ".join(
                str(diagnostics.get(field) or "").lower()
                for field in ("provider_message", "provider_code")
            )
            if status == 400 and any(
                term in response_text for term in ("api key", "api_key", "invalid_api_key")
            ):
                raise GroqKeyRejectedError(
                    f"Groq API key invalid (HTTP 400): {cause}", diagnostics
                ) from exc
            if status == 400:
                error_cls = (
                    GroqStructuredOutputError
                    if str(diagnostics.get("provider_code") or "").lower()
                    == "json_validate_failed"
                    else GroqRecoverableBadRequestError
                )
                raise error_cls(
                    f"Groq API returned a recoverable HTTP 400: {cause}", diagnostics
                ) from exc
            raise GroqError(f"Groq API failed with HTTP {status}: {cause}") from exc

        choices = completion.choices or []
        choice = choices[0] if choices else None
        content = getattr(getattr(choice, "message", None), "content", None)
        text = content.strip() if isinstance(content, str) else ""
        finish_reason = str(getattr(choice, "finish_reason", None) or "unknown")

        if self._config.diagnostics_enabled:
            usage = getattr(completion, "usage", None)
            completion_details = getattr(usage, "completion_tokens_details", None)
            logger.info(
                "Groq response diagnostics: model=%s request=%s semantic_attempt=%d api_attempt=%d elapsed_ms=%d finish_reason=%s choices=%d input_tokens=%s output_tokens=%s reasoning_tokens=%s total_tokens=%s response_chars=%d rate_remaining_requests=%s rate_remaining_tokens=%s",
                self._config.model,
                request_label,
                semantic_attempt,
                api_attempt,
                round((time.monotonic() - started_at) * 1000) if started_at is not None else -1,
                finish_reason,
                len(choices) if isinstance(choices, list) else 0,
                getattr(usage, "prompt_tokens", "unavailable"),
                getattr(usage, "completion_tokens", "unavailable"),
                getattr(completion_details, "reasoning_tokens", "unavailable"),
                getattr(usage, "total_tokens", "unavailable"),
                len(text),
                headers.get("x-ratelimit-remaining-requests", "unavailable") if headers else "unavailable",
                headers.get("x-ratelimit-remaining-tokens", "unavailable") if headers else "unavailable",
            )
        if finish_reason == "length":
            raise GroqTruncatedResponseError(
                f"Groq response hit the completion-token limit on {request_label} (response_chars={len(text)})."
            )
        if not text:
            raise GroqMalformedResponseError(
                f"Groq returned an empty response (finish_reason={finish_reason})."
            )
        return text

    def extract_metadata(self, front_matter_md: str, pdf_meta: dict) -> dict:
        metadata_excerpt = (front_matter_md or "")[:12000]
        prompt = ""
        raw: Optional[str] = None
        try:
            for size_attempt in range(5):
                prompt = metadata_prompt(
                    metadata_excerpt,
                    pdf_meta,
                    language_mode=self._language_mode,
                    source_mode=self._source_mode,
                )
                try:
                    raw = self.generate_text(
                        prompt,
                        temperature=0.1,
                        response_schema=METADATA_SCHEMA,
                        request_label="metadata",
                        max_completion_tokens=METADATA_MAX_COMPLETION_TOKENS,
                    )
                    break
                except GroqRequestTooLargeError as size_exc:
                    if size_attempt >= 4 or len(metadata_excerpt) <= 512:
                        logger.warning(
                            "Groq metadata prompt remains over the token budget after shrinking; "
                            "using PDF metadata defaults: %s",
                            size_exc,
                        )
                        return self._fallback_metadata(pdf_meta)
                    metadata_excerpt = metadata_excerpt[:max(512, len(metadata_excerpt) // 2)]
        except FormatterRecoverableRequestError as first_exc:
            retry_prompt = (
                f"PREVIOUS ATTEMPT ISSUE: {first_exc}\n"
                "Return only a JSON object matching the requested metadata schema. "
                "Do not include extra properties or prose.\n\n"
                f"{prompt}"
            )
            try:
                raw = self.generate_text(
                    retry_prompt,
                    temperature=0.1,
                    response_schema=METADATA_SCHEMA,
                    request_label="metadata",
                    semantic_attempt=2,
                    max_completion_tokens=METADATA_MAX_COMPLETION_TOKENS,
                )
            except FormatterRecoverableRequestError as retry_exc:
                logger.warning(
                    "Groq metadata extraction failed after one guided retry; using PDF metadata defaults: %s",
                    retry_exc,
                )
                return self._fallback_metadata(pdf_meta)

        if raw is None:
            return self._fallback_metadata(pdf_meta)
        parsed = _parse_json(raw, "metadata")
        if not isinstance(parsed, dict):
            raise GroqMalformedResponseError("Groq metadata response must be a JSON object.")
        fallback_title = str(pdf_meta.get("title") or "Untitled Book").strip() or "Untitled Book"
        parsed["title_en"] = str(parsed.get("title_en") or fallback_title).strip() or fallback_title
        parsed["title_am"] = str(parsed.get("title_am") or parsed["title_en"]).strip() or parsed["title_en"]
        langs = parsed.get("languages")
        if not isinstance(langs, list) or not [item for item in langs if str(item).strip()]:
            parsed["languages"] = ["en"]
        parsed["chapter_label_en"] = str(parsed.get("chapter_label_en") or "Chapter").strip() or "Chapter"
        parsed["chapter_label_am"] = str(parsed.get("chapter_label_am") or "ምዕራፍ").strip() or "ምዕራፍ"
        return parsed

    def _fallback_metadata(self, pdf_meta: Mapping[str, object]) -> dict[str, Any]:
        title = str(pdf_meta.get("title") or "Untitled Book").strip() or "Untitled Book"
        author = str(pdf_meta.get("author") or "").strip()
        languages = (
            ["am"]
            if self._language_mode == LANGUAGE_AMHARIC
            else (["en"] if self._language_mode == LANGUAGE_ENGLISH else ["en", "am"])
        )
        return {
            "title_en": title,
            "title_am": title,
            "author_en": author,
            "author_am": author,
            "description_en": "",
            "description_am": "",
            "languages": languages,
            "chapter_label_en": "Chapter",
            "chapter_label_am": "ምዕራፍ",
        }

    def extract_toc_from_pages(
        self, toc_pages_md: str, retry_reason: Optional[str] = None
    ) -> list[dict[str, Any]]:
        prompt = toc_prompt(
            toc_pages_md,
            language_mode=self._language_mode,
            source_mode=self._source_mode,
            retry_reason=retry_reason,
        )
        raw = self.generate_text(
            prompt,
            temperature=0.0,
            response_schema=TOC_EXTRACTION_SCHEMA,
            request_label="toc_extraction",
            semantic_attempt=2 if retry_reason else 1,
        )
        return _parse_json(raw, "TOC", expect_array=True)

    def select_chapters_from_headings(
        self, candidates: Sequence[dict[str, Any]], total_pages: int
    ) -> list[dict[str, Any]]:
        prompt = heading_selection_prompt(
            candidates,
            total_pages,
            language_mode=self._language_mode,
            source_mode=self._source_mode,
        )
        raw = self.generate_text(
            prompt,
            temperature=0.0,
            response_schema=TOC_EXTRACTION_SCHEMA,
            request_label="toc_heading_inference",
        )
        return _parse_json(raw, "heading-TOC", expect_array=True)

    def process_structured_chunk(
        self,
        chunk_md: str,
        open_index: Optional[int],
        window_entries: Sequence["TocEntry"],
        chunk_index: int,
        total_chunks: int,
        retry_reason: Optional[str] = None,
        temperature: float = 0.1,
        request_attempt: int = 1,
        text_only_scanned_pdf: bool = False,
        previous_tail: str = "",
    ) -> dict[str, Any]:
        window_lines = [f"{entry.index}: {entry.title}" for entry in window_entries]
        prompt = structured_chunk_prompt(
            chunk_md=chunk_md,
            open_index=open_index,
            window_entries=window_entries,
            chunk_index=chunk_index,
            total_chunks=total_chunks,
            language_mode=self._language_mode,
            source_mode=self._source_mode,
            retry_reason=retry_reason,
            text_only_scanned_pdf=text_only_scanned_pdf,
            previous_tail=previous_tail,
            page_hint_slack_pages=PAGE_HINT_SLACK_PAGES,
            processing_mode=getattr(self, "_processing_mode", "standard"),
        )
        pages = [int(page) for page in re.findall(r"<!--\s*page\s+(\d+)\s*-->", chunk_md)]
        page_range = f"{min(pages)}-{max(pages)}" if pages else "not present"
        logger.info(
            "PDF Groq input chunk=%d/%d pages=%s chars=%d open_index=%s toc_window_entries=%d language=%s source=%s",
            chunk_index + 1,
            total_chunks,
            page_range,
            len(chunk_md),
            open_index,
            len(window_lines),
            self._language_mode,
            self._source_mode,
        )
        raw = self.generate_text(
            prompt,
            temperature=temperature,
            response_schema=STRUCTURED_CHUNK_SCHEMA,
            request_label=f"structured_chunk={chunk_index + 1}/{total_chunks}",
            semantic_attempt=request_attempt,
        )
        parsed = _parse_json(raw, "structured chunk")
        if not isinstance(parsed, dict) or not isinstance(parsed.get("segments"), list):
            raise GroqMalformedResponseError("Groq structured response missing 'segments' list.")
        logger.info(
            "PDF Groq output chunk=%d/%d segments=%d",
            chunk_index + 1,
            total_chunks,
            len(parsed["segments"]),
        )
        return parsed
