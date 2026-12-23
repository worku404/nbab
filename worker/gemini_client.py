"""Gemini API client aligned with Django cooldown, header auth, and systemInstruction patterns."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import logging
import math
import os
import random
import re
import threading
import time
from typing import TYPE_CHECKING, Any, Callable, Mapping, Optional, Sequence
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

if TYPE_CHECKING:
    from worker.toc_detector import TocEntry

from worker.formatter_errors import (
    FormatterError,
    FormatterMalformedResponseError,
    FormatterTruncatedResponseError,
)
from worker.formatter_settings import (
    DEFAULT_API_TIMEOUT_SECONDS,
    PAGE_HINT_SLACK_PAGES,
)
from worker.language_detection import LANGUAGE_MIXED, SUPPORTED_LANGUAGE_MODES
from worker.chapter_contract import ChapterPart

from worker.prompts import (
    METADATA_SCHEMA,
    STRUCTURED_CHUNK_SCHEMA,
    TRANSLATION_PART_SCHEMA,
    amharic_translation_part_messages,
    TOC_EXTRACTION_SCHEMA,
    TRANSLATED_TOC_TITLES_SCHEMA,
    heading_selection_messages,
    metadata_messages,
    structured_chunk_messages,
    toc_messages,
    translate_toc_titles_messages,
)


DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
DEFAULT_GEMINI_FALLBACK_MODEL = "gemini-3.1-flash-lite"
DEFAULT_TIMEOUT_SECONDS = DEFAULT_API_TIMEOUT_SECONDS
DEFAULT_MAX_OUTPUT_TOKENS = 8192

MIN_QUOTA_COOLDOWN_SECONDS = 60
DEFAULT_QUOTA_COOLDOWN_SECONDS = 60
MAX_QUOTA_COOLDOWN_SECONDS = 86_400
TRANSIENT_COOLDOWN_SECONDS = 20
UNSUPPORTED_MODEL_COOLDOWN_SECONDS = 86_400
INVALID_KEY_COOLDOWN_SECONDS = 3_600
MAX_RETRY_WINDOW_SECONDS = 30 * 60
CANCEL_POLL_SLEEP_SLICE_SECONDS = 5.0

logger = logging.getLogger(__name__)

_KEY_ENV_NAMES = (
    "GEMINI_API_KEY",
    "API1_KEY",
    "API2_KEY",
    "API3_KEY",
    "API4_KEY",
    "API5_KEY",
    "API6_KEY",
    "API7_KEY",
    "API8_KEY",
    "API9_KEY",
    "API10_KEY",
    "API11_KEY",
    "API12_KEY",
)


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


def key_fingerprint(api_key: str) -> str:
    """Return a short non-reversible identifier for logs and cooldown keys."""
    return hashlib.sha256((api_key or "").encode("utf-8")).hexdigest()[:12]


def _safe_log_text(value: object, limit: int = 320) -> str:
    """Redact API keys and control chars before strings reach logs or job events."""
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", str(value or ""))
    text = re.sub(r"AIza[0-9A-Za-z_-]{20,}", "[redacted-api-key]", text)
    text = re.sub(r"(?i)([?&]key=)[^&\s]+", r"\1[redacted]", text)
    text = re.sub(r"(?i)(api[_ -]?key\s*[:=]\s*)[^\s,;]+", r"\1[redacted]", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def _parse_retry_delay_seconds(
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


def _parse_error_response(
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
        _parse_retry_delay_seconds(error_payload, headers)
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


def _build_aggregated_failure(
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


@dataclass(frozen=True)
class GeminiConfig:
    """Validated Gemini API configuration."""

    api_keys: tuple[str, ...]
    model: str = DEFAULT_GEMINI_MODEL
    fallback_model: Optional[str] = None
    api_base_url: str = "https://generativelanguage.googleapis.com/v1beta/models"
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS
    max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS
    diagnostics_enabled: bool = False
    api_key_names: tuple[str, ...] = ()
    max_retry_window_seconds: float = MAX_RETRY_WINDOW_SECONDS

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "GeminiConfig":
        source = env if env is not None else os.environ
        keys: list[str] = []
        key_names: list[str] = []
        for name in _KEY_ENV_NAMES:
            val = (source.get(name) or "").strip()
            if val and val not in keys:
                keys.append(val)
                key_names.append(name)

        if not keys:
            raise GeminiConfigError(
                "Missing Gemini API key. Set GEMINI_API_KEY (and optional API1_KEY..API12_KEY)."
            )

        model = (source.get("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL).strip()
        if not model:
            raise GeminiConfigError("GEMINI_MODEL cannot be empty.")

        if "GEMINI_FALLBACK_MODEL" in source:
            raw_fb = (source.get("GEMINI_FALLBACK_MODEL") or "").strip()
            fallback_model = None if raw_fb.lower() in {"", "none", "off", "false"} else raw_fb
        else:
            fallback_model = DEFAULT_GEMINI_FALLBACK_MODEL
        if fallback_model == model:
            fallback_model = None

        timeout_raw = (source.get("GEMINI_TIMEOUT_SECONDS") or "").strip()
        if timeout_raw:
            if not timeout_raw.isdigit() or int(timeout_raw) <= 0:
                raise GeminiConfigError(f"Invalid GEMINI_TIMEOUT_SECONDS: {timeout_raw!r}")
            timeout_seconds = int(timeout_raw)
        else:
            timeout_seconds = DEFAULT_TIMEOUT_SECONDS

        max_tok_raw = (source.get("GEMINI_MAX_OUTPUT_TOKENS") or "").strip()
        if max_tok_raw:
            if not max_tok_raw.isdigit() or int(max_tok_raw) <= 0:
                raise GeminiConfigError(f"Invalid GEMINI_MAX_OUTPUT_TOKENS: {max_tok_raw!r}")
            max_output_tokens = int(max_tok_raw)
        else:
            max_output_tokens = DEFAULT_MAX_OUTPUT_TOKENS

        diagnostics_enabled = (
            (source.get("PDF_RUNTIME") or "").strip().lower() == "local"
            or (source.get("GEMINI_DIAGNOSTICS") or "").strip().lower()
            in {"1", "true", "yes", "on"}
        )
        return cls(
            api_keys=tuple(keys),
            api_key_names=tuple(key_names),
            model=model,
            fallback_model=fallback_model,
            timeout_seconds=timeout_seconds,
            max_output_tokens=max_output_tokens,
            diagnostics_enabled=diagnostics_enabled,
        )


class GeminiKeyPool:
    """Thread-safe key pool managing per-(key, model) and global key cooldowns."""

    def __init__(
        self,
        keys: tuple[str, ...],
        labels: tuple[str, ...] = (),
        clock_fn: Callable[[], float] = time.monotonic,
        shuffle_fn: Callable[[list[Any]], None] = random.shuffle,
        jitter_fn: Callable[[float, float], float] = random.uniform,
    ) -> None:
        if not keys:
            raise GeminiConfigError("GeminiKeyPool requires at least one API key.")
        self._keys = list(keys)
        self._labels = {
            key: (labels[index] if index < len(labels) else f"key_{index + 1}")
            for index, key in enumerate(keys)
        }
        self._fingerprints = {key: key_fingerprint(key) for key in keys}
        self._clock = clock_fn
        self._shuffle = shuffle_fn
        self._jitter = jitter_fn
        self._global_disabled: dict[str, dict[str, Any]] = {}
        self._cooldowns: dict[tuple[str, str], dict[str, Any]] = {}
        self._quota_failure_counts: dict[tuple[str, str], int] = {}
        self._lock = threading.Lock()

    def partition_keys(
        self, model_name: str
    ) -> tuple[list[tuple[int, str, str]], list[dict[str, Any]]]:
        """Split configured keys into shuffled healthy candidates and active cooldowns."""
        with self._lock:
            now = self._clock()
            healthy: list[tuple[int, str, str]] = []
            cooled_down: list[dict[str, Any]] = []

            for idx, api_key in enumerate(self._keys, start=1):
                fp = self._fingerprints[api_key]
                global_entry = self._global_disabled.get(fp)
                if global_entry is not None:
                    if global_entry["until"] <= now:
                        del self._global_disabled[fp]
                    else:
                        cooled_down.append({
                            "key_index": idx,
                            "status": global_entry["status"],
                            "message": global_entry["reason"],
                            "retry_after_seconds": max(1, int(round(global_entry["until"] - now))),
                        })
                        continue

                cooldown = self._cooldowns.get((fp, model_name))
                if cooldown is not None:
                    if cooldown["until"] <= now:
                        del self._cooldowns[(fp, model_name)]
                    else:
                        cooled_down.append({
                            "key_index": idx,
                            "status": cooldown["status"],
                            "message": cooldown["reason"],
                            "retry_after_seconds": max(1, int(round(cooldown["until"] - now))),
                        })
                        continue

                healthy.append((idx, api_key, fp))

            self._shuffle(healthy)
            return healthy, cooled_down

    def record_failure(
        self,
        *,
        key_index: int,
        api_key: str,
        fingerprint: str,
        model_name: str,
        status_code: Optional[int],
        message: Optional[str],
        retry_after: Optional[int],
        elapsed_ms: int,
    ) -> dict[str, Any]:
        """Record key failure cooldown using the Django client TTL rules."""
        slot = self._labels.get(api_key, f"key_{key_index}")
        logger.warning(
            "Gemini request failed: model=%s key_index=%s key_slot=%s fp=%s status=%s elapsed_ms=%s reason=%s",
            model_name,
            key_index,
            slot,
            fingerprint,
            status_code or "network",
            elapsed_ms,
            _safe_log_text(message or "", 200),
        )

        with self._lock:
            now = self._clock()
            if status_code == 429:
                quota_key = (fingerprint, model_name)
                failure_count = self._quota_failure_counts.get(quota_key, 0) + 1
                self._quota_failure_counts[quota_key] = failure_count

                backoff = DEFAULT_QUOTA_COOLDOWN_SECONDS
                for _ in range(failure_count - 1):
                    if backoff >= MAX_QUOTA_COOLDOWN_SECONDS:
                        break
                    backoff = min(backoff * 2, MAX_QUOTA_COOLDOWN_SECONDS)

                provider_retry_after = retry_after or DEFAULT_QUOTA_COOLDOWN_SECONDS
                base_ttl = max(backoff, provider_retry_after)
                jitter_max = min(30.0, base_ttl * 0.1)
                jitter = (
                    min(jitter_max, max(0.0, self._jitter(0.0, jitter_max)))
                    if jitter_max
                    else 0.0
                )
                ttl = min(
                    MAX_QUOTA_COOLDOWN_SECONDS,
                    math.ceil(base_ttl + jitter),
                )
                self._cooldowns[quota_key] = {
                    "until": now + ttl,
                    "status": 429,
                    "reason": message or "Quota exceeded",
                }
                return {
                    "key_index": key_index,
                    "status": 429,
                    "message": message,
                    "retry_after_seconds": ttl,
                }

            if status_code in (401, 403):
                self._global_disabled[fingerprint] = {
                    "until": now + INVALID_KEY_COOLDOWN_SECONDS,
                    "status": status_code,
                    "reason": message or "Key rejected",
                }
                return {"key_index": key_index, "status": status_code, "message": message}

            if status_code == 404:
                self._cooldowns[(fingerprint, model_name)] = {
                    "until": now + UNSUPPORTED_MODEL_COOLDOWN_SECONDS,
                    "status": 404,
                    "reason": message or "Model unavailable",
                }
                return {"key_index": key_index, "status": 404, "message": message}

            if status_code in (500, 502, 503, 504) or status_code is None:
                self._cooldowns[(fingerprint, model_name)] = {
                    "until": now + TRANSIENT_COOLDOWN_SECONDS,
                    "status": status_code or 503,
                    "reason": message or "Transient upstream failure",
                }
                return {
                    "key_index": key_index,
                    "status": status_code,
                    "message": message,
                    "retry_after_seconds": TRANSIENT_COOLDOWN_SECONDS,
                }

            return {"key_index": key_index, "status": status_code, "message": message}

    def record_success(self, *, fingerprint: str, model_name: str) -> None:
        """Reset repeated-quota backoff after this key succeeds for this model."""
        with self._lock:
            self._quota_failure_counts.pop((fingerprint, model_name), None)

    def label_for(self, key: str) -> str:
        """Return the environment variable name, never the credential itself."""
        with self._lock:
            return self._labels.get(key, "unknown_key_slot")

    def seconds_until_next_available(self, models: Sequence[str]) -> Optional[float]:
        """Return seconds until at least one key becomes usable on any of `models`, or None if all globally disabled."""
        with self._lock:
            now = self._clock()
            shortest_wait: Optional[float] = None
            for api_key in self._keys:
                fp = self._fingerprints[api_key]
                global_entry = self._global_disabled.get(fp)
                global_wait = 0.0
                if global_entry is not None:
                    if global_entry["until"] <= now:
                        del self._global_disabled[fp]
                    else:
                        global_wait = global_entry["until"] - now

                for model_name in models:
                    cooldown = self._cooldowns.get((fp, model_name))
                    model_wait = 0.0
                    if cooldown is not None:
                        if cooldown["until"] <= now:
                            del self._cooldowns[(fp, model_name)]
                        else:
                            model_wait = cooldown["until"] - now

                    wait = max(global_wait, model_wait)
                    if wait <= 0.0:
                        return 0.0
                    if shortest_wait is None or wait < shortest_wait:
                        shortest_wait = wait
            return shortest_wait


class GeminiFormatter:
    """Calls Gemini to extract metadata, detect/select chapters, and structure OCR markdown."""

    provider = "google"

    def __init__(
        self,
        config: Optional[GeminiConfig] = None,
        urlopen_fn: Callable[..., object] = urlopen,
        clock_fn: Callable[[], float] = time.monotonic,
        shuffle_fn: Callable[[list[Any]], None] = random.shuffle,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._config = config or GeminiConfig.from_env()
        self._pool = GeminiKeyPool(
            self._config.api_keys,
            self._config.api_key_names,
            clock_fn=clock_fn,
            shuffle_fn=shuffle_fn,
        )
        self._urlopen = urlopen_fn
        self._clock = clock_fn
        self._sleep = sleep_fn
        self._retry_observer: Optional[Callable[[dict[str, object]], None]] = None
        self._cancel_check: Optional[Callable[[], None]] = None
        self._language_mode = LANGUAGE_MIXED
        self._source_mode = "mixed"
        self._translate_to_amharic = False
        self._processing_mode = "standard"

    @property
    def model(self) -> str:
        return self._config.model

    def set_retry_observer(
        self, observer: Optional[Callable[[dict[str, object]], None]]
    ) -> None:
        """Set an optional observer for transient retries; never receives prompts or API keys."""
        self._retry_observer = observer

    def set_cancel_check(self, cancel_check: Optional[Callable[[], None]]) -> None:
        """Set an optional callback invoked between cooldown slices to abort on user cancellation."""
        self._cancel_check = cancel_check

    def set_prompt_context(
        self,
        language_mode: str,
        source_mode: str,
        *,
        translate_to_amharic: bool = False,
        processing_mode: str = "standard",
    ) -> None:
        """Set per-job prompt policy. Extraction itself is not affected."""
        from worker.summarization_prompts import validate_processing_mode

        self._language_mode = (
            language_mode if language_mode in SUPPORTED_LANGUAGE_MODES else LANGUAGE_MIXED
        )
        self._source_mode = source_mode if source_mode in {"ocr", "native", "mixed"} else "mixed"
        self._translate_to_amharic = bool(translate_to_amharic)
        self._processing_mode = validate_processing_mode(processing_mode)

    def _emit_retry_event(
        self,
        *,
        model_name: str,
        request_label: str,
        semantic_attempt: int,
        api_attempt: int,
        max_api_attempts: int,
        failure: Mapping[str, Any],
        key_slot: str,
    ) -> None:
        if self._retry_observer is None:
            return
        self._retry_observer({
            "event_type": "gemini_api_retry" if api_attempt < max_api_attempts else "gemini_api_failed",
            "provider": self.provider,
            "model": model_name,
            "request_label": request_label,
            "semantic_attempt": semantic_attempt,
            "api_attempt": api_attempt,
            "max_api_attempts": max_api_attempts,
            "http_status": failure.get("status"),
            "key_slot": key_slot,
            "retry_after": failure.get("retry_after_seconds"),
            "provider_cause": _safe_log_text(failure.get("message") or "", 320),
        })

    def _build_generate_url(self, model_name: str) -> str:
        base = self._config.api_base_url.rstrip("/")
        if base.endswith("/v1beta"):
            return f"{base}/models/{model_name}:generateContent"
        return f"{base}/{model_name}:generateContent"

    def _run_model_attempts(
        self,
        *,
        model_name: str,
        body: bytes,
        healthy: Sequence[tuple[int, str, str]],
        cooled_down: Sequence[Mapping[str, Any]],
        request_label: str,
        semantic_attempt: int,
        deadline: Optional[float],
    ) -> tuple[Optional[str], list[dict[str, Any]]]:
        """Attempt one request across healthy keys until the optional deadline."""
        url = self._build_generate_url(model_name)
        failures: list[dict[str, Any]] = [dict(item) for item in cooled_down]
        max_attempts = len(healthy)

        for api_attempt, (key_index, api_key, fp) in enumerate(healthy, start=1):
            attempt_start = self._clock()
            if deadline is not None and deadline - attempt_start <= 0:
                break

            req = Request(
                url=url,
                data=body,
                method="POST",
                headers={
                    "Content-Type": "application/json",
                    "x-goog-api-key": api_key,
                },
            )
            remaining_budget = (
                deadline - self._clock() if deadline is not None else None
            )
            if remaining_budget is not None and remaining_budget <= 0:
                break
            timeout_seconds = (
                min(self._config.timeout_seconds, remaining_budget)
                if remaining_budget is not None
                else self._config.timeout_seconds
            )

            try:
                with self._urlopen(req, timeout=timeout_seconds) as resp:
                    raw = resp.read().decode("utf-8")
                text = self._parse_success_response(
                    raw,
                    model_name=model_name,
                    request_label=request_label,
                    semantic_attempt=semantic_attempt,
                    api_attempt=api_attempt,
                    elapsed_ms=round((self._clock() - attempt_start) * 1000),
                )
                if deadline is not None and self._clock() >= deadline:
                    raise TimeoutError("Gemini request completed at the retry deadline")
                self._pool.record_success(fingerprint=fp, model_name=model_name)
                return text, failures
            except HTTPError as exc:
                elapsed_ms = int((self._clock() - attempt_start) * 1000)
                body_bytes = exc.read(64 * 1024)
                message, retry_after = _parse_error_response(
                    exc.code, body_bytes, getattr(exc, "headers", None)
                )
                failure = self._pool.record_failure(
                    key_index=key_index,
                    api_key=api_key,
                    fingerprint=fp,
                    model_name=model_name,
                    status_code=exc.code,
                    message=message,
                    retry_after=retry_after,
                    elapsed_ms=elapsed_ms,
                )
                failures.append(failure)
                self._emit_retry_event(
                    model_name=model_name,
                    request_label=request_label,
                    semantic_attempt=semantic_attempt,
                    api_attempt=api_attempt,
                    max_api_attempts=max_attempts,
                    failure=failure,
                    key_slot=self._pool.label_for(api_key),
                )
                if exc.code == 400:
                    raise _build_aggregated_failure(model_name, [failure]) from exc
            except (URLError, TimeoutError) as exc:
                elapsed_ms = int((self._clock() - attempt_start) * 1000)
                msg = getattr(exc, "reason", None) or str(exc) or "Network timeout"
                failure = self._pool.record_failure(
                    key_index=key_index,
                    api_key=api_key,
                    fingerprint=fp,
                    model_name=model_name,
                    status_code=None,
                    message=str(msg),
                    retry_after=None,
                    elapsed_ms=elapsed_ms,
                )
                failures.append(failure)
                self._emit_retry_event(
                    model_name=model_name,
                    request_label=request_label,
                    semantic_attempt=semantic_attempt,
                    api_attempt=api_attempt,
                    max_api_attempts=max_attempts,
                    failure=failure,
                    key_slot=self._pool.label_for(api_key),
                )

        return None, failures

    @staticmethod
    def _should_use_fallback(failures: Sequence[Mapping[str, Any]]) -> bool:
        """Fallback only when failures include quota/transient/404/network (never pure 401/403)."""
        return any(
            err.get("status") in (429, 404, 500, 502, 503, 504, None)
            for err in failures
        )

    @staticmethod
    def _should_retry_after_cooldown(failures: Sequence[Mapping[str, Any]]) -> bool:
        """Unsupported-model and auth failures do not justify another retry cycle."""
        return any(
            err.get("status") in (429, 500, 502, 503, 504, None)
            for err in failures
        )

    def generate_text(
        self,
        prompt: str,
        temperature: float = 0.2,
        response_schema: Optional[dict] = None,
        request_label: str = "unlabeled",
        semantic_attempt: int = 1,
        system_instruction: Optional[str] = None,
    ) -> str:
        """Send one prompt across all healthy primary keys, then optional fallback model if all primary keys fail."""
        if not prompt or not prompt.strip():
            raise ValueError("Prompt must not be empty.")

        gen_cfg: dict[str, Any] = {
            "maxOutputTokens": self._config.max_output_tokens,
            "temperature": temperature,
        }
        if response_schema is not None:
            gen_cfg["responseMimeType"] = "application/json"
            gen_cfg["responseSchema"] = response_schema

        payload_obj: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": gen_cfg,
        }
        if system_instruction and system_instruction.strip():
            payload_obj["systemInstruction"] = {
                "parts": [{"text": system_instruction.strip()}]
            }
        body = json.dumps(payload_obj).encode("utf-8")

        primary_model = self._config.model
        fallback_model = self._config.fallback_model
        active_models = (
            [primary_model, fallback_model]
            if fallback_model and fallback_model != primary_model
            else [primary_model]
        )
        retry_window_seconds = max(0.0, self._config.max_retry_window_seconds)
        deadline = self._clock() + retry_window_seconds
        zero_window_initial_pass = retry_window_seconds == 0
        initial_pass = True
        last_model = primary_model
        last_failures: list[dict[str, Any]] = []

        while True:
            if self._cancel_check is not None:
                self._cancel_check()
            attempt_deadline = (
                None if zero_window_initial_pass and initial_pass else deadline
            )
            if attempt_deadline is not None and attempt_deadline - self._clock() <= 0:
                raise _build_aggregated_failure(last_model, last_failures)

            healthy, cooled_down = self._pool.partition_keys(primary_model)
            if healthy:
                text, primary_failures = self._run_model_attempts(
                    model_name=primary_model,
                    body=body,
                    healthy=healthy,
                    cooled_down=cooled_down,
                    request_label=request_label,
                    semantic_attempt=semantic_attempt,
                    deadline=attempt_deadline,
                )
                if text is not None:
                    return text
                if (
                    attempt_deadline is not None
                    and attempt_deadline - self._clock() <= 0
                    and not primary_failures
                    and last_failures
                ):
                    raise _build_aggregated_failure(last_model, last_failures)
            else:
                primary_failures = list(cooled_down)

            if not self._should_use_fallback(primary_failures):
                raise _build_aggregated_failure(primary_model, primary_failures)

            last_model = primary_model
            last_failures = primary_failures
            cycle_failures = list(primary_failures)

            if fallback_model and fallback_model != primary_model:
                if (
                    attempt_deadline is not None
                    and attempt_deadline - self._clock() <= 0
                ):
                    raise _build_aggregated_failure(primary_model, primary_failures)

                logger.warning(
                    "Primary model %s exhausted across all healthy keys (%d failures/cooldowns); switching to fallback model %s for request=%s.",
                    primary_model,
                    len(primary_failures),
                    fallback_model,
                    request_label,
                )
                if self._retry_observer is not None:
                    self._retry_observer({
                        "event_type": "gemini_model_fallback",
                        "provider": self.provider,
                        "model": fallback_model,
                        "primary_model": primary_model,
                        "fallback_model": fallback_model,
                        "request_label": request_label,
                        "semantic_attempt": semantic_attempt,
                        "primary_failures": len(primary_failures),
                    })

                fb_healthy, fb_cooled = self._pool.partition_keys(fallback_model)
                if fb_healthy:
                    fb_text, fb_failures = self._run_model_attempts(
                        model_name=fallback_model,
                        body=body,
                        healthy=fb_healthy,
                        cooled_down=fb_cooled,
                        request_label=request_label,
                        semantic_attempt=semantic_attempt,
                        deadline=attempt_deadline,
                    )
                    if fb_text is not None:
                        return fb_text
                else:
                    fb_failures = list(fb_cooled)

                if (
                    attempt_deadline is not None
                    and attempt_deadline - self._clock() <= 0
                    and len(fb_failures) == len(fb_cooled)
                ):
                    raise _build_aggregated_failure(primary_model, primary_failures)

                if not self._should_use_fallback(fb_failures):
                    raise _build_aggregated_failure(fallback_model, fb_failures)

                last_model = fallback_model
                last_failures = fb_failures
                cycle_failures.extend(fb_failures)

            initial_pass = False
            if not self._should_retry_after_cooldown(cycle_failures):
                raise _build_aggregated_failure(last_model, last_failures)

            remaining_budget = deadline - self._clock()
            wait_seconds = self._pool.seconds_until_next_available(active_models)
            if wait_seconds is None or remaining_budget <= 0:
                raise _build_aggregated_failure(last_model, last_failures)
            wait_seconds = min(wait_seconds, remaining_budget)

            logger.warning(
                "All keys exhausted across %s; waiting %.1fs for shortest cooldown before next cycle (remaining_budget=%.1fs, request=%s).",
                ", ".join(active_models),
                wait_seconds,
                remaining_budget,
                request_label,
            )
            if self._retry_observer is not None:
                self._retry_observer({
                    "event_type": "gemini_cooldown_wait",
                    "provider": self.provider,
                    "model": last_model,
                    "request_label": request_label,
                    "semantic_attempt": semantic_attempt,
                    "wait_seconds": round(wait_seconds, 1),
                    "remaining_budget_seconds": round(remaining_budget, 1),
                })

            self._wait_with_cancel_check(wait_seconds)
            if deadline - self._clock() <= 0:
                raise _build_aggregated_failure(last_model, last_failures)

    def _wait_with_cancel_check(self, total_seconds: float) -> None:
        end_at = self._clock() + max(0.0, total_seconds)
        while True:
            if self._cancel_check is not None:
                self._cancel_check()
            remaining = end_at - self._clock()
            if remaining <= 0:
                return
            self._sleep(min(remaining, CANCEL_POLL_SLEEP_SLICE_SECONDS))

    def _parse_success_response(
        self,
        raw: str,
        *,
        model_name: str,
        request_label: str,
        semantic_attempt: int,
        api_attempt: int,
        elapsed_ms: int,
    ) -> str:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise GeminiMalformedResponseError("Unexpected non-JSON Gemini API response.") from exc

        candidates = data.get("candidates", []) if isinstance(data, dict) else []
        text = ""
        finish_reason = "unknown"
        if isinstance(candidates, list) and candidates and isinstance(candidates[0], dict):
            finish_reason = str(candidates[0].get("finishReason") or "unknown")
            candidate_content = candidates[0].get("content", {})
            parts = candidate_content.get("parts", []) if isinstance(candidate_content, dict) else []
            if isinstance(parts, list):
                text = "".join(
                    part.get("text", "")
                    for part in parts
                    if isinstance(part, dict)
                ).strip()

        if self._config.diagnostics_enabled:
            usage = data.get("usageMetadata") or {}
            logger.info(
                "Gemini response diagnostics: model=%s request=%s semantic_attempt=%d api_attempt=%d elapsed_ms=%d finish_reason=%s candidates=%d input_tokens=%s output_tokens=%s thinking_tokens=%s total_tokens=%s response_chars=%d",
                model_name,
                request_label,
                semantic_attempt,
                api_attempt,
                elapsed_ms,
                finish_reason,
                len(candidates) if isinstance(candidates, list) else 0,
                usage.get("promptTokenCount", "unavailable"),
                usage.get("candidatesTokenCount", "unavailable"),
                usage.get("thoughtsTokenCount", "unavailable"),
                usage.get("totalTokenCount", "unavailable"),
                len(text),
            )

        if finish_reason == "MAX_TOKENS":
            raise GeminiTruncatedResponseError(
                f"Gemini response hit MAX_TOKENS on {request_label} (response_chars={len(text)})."
            )
        if not text:
            raise GeminiMalformedResponseError(
                f"Gemini returned an empty response (finishReason={finish_reason})."
            )
        return text

    def extract_metadata(self, front_matter_md: str, pdf_meta: dict) -> dict:
        """Infer bilingual book metadata using separated systemInstruction + content."""
        system_instruction, user_prompt = metadata_messages(
            front_matter_md,
            pdf_meta,
            language_mode=self._language_mode,
            source_mode=self._source_mode,
        )
        raw = self.generate_text(
            user_prompt,
            temperature=0.1,
            response_schema=METADATA_SCHEMA,
            request_label="metadata",
            system_instruction=system_instruction,
        )
        cleaned = _strip_json_fences(raw)
        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise GeminiMalformedResponseError(f"Gemini returned invalid metadata JSON: {exc}") from exc

        if not isinstance(parsed, dict):
            raise GeminiMalformedResponseError("Gemini metadata response must be a JSON object.")

        fallback_title = str(pdf_meta.get("title") or "Untitled Book").strip() or "Untitled Book"
        parsed["title_en"] = str(parsed.get("title_en") or fallback_title).strip() or fallback_title
        parsed["title_am"] = str(parsed.get("title_am") or parsed["title_en"]).strip() or parsed["title_en"]
        langs = parsed.get("languages")
        if not isinstance(langs, list) or not [x for x in langs if str(x).strip()]:
            parsed["languages"] = ["en"]
        parsed["chapter_label_en"] = str(parsed.get("chapter_label_en") or "Chapter").strip() or "Chapter"
        parsed["chapter_label_am"] = str(parsed.get("chapter_label_am") or "ምዕራፍ").strip() or "ምዕራፍ"
        return parsed

    def extract_toc_from_pages(
        self,
        toc_pages_md: str,
        retry_reason: Optional[str] = None,
    ) -> list[dict]:
        """Extract printed TOC entries with language-aware, source-faithful prompts."""
        system_instruction, user_prompt = toc_messages(
            toc_pages_md,
            language_mode=self._language_mode,
            source_mode=self._source_mode,
            retry_reason=retry_reason,
        )
        raw = self.generate_text(
            user_prompt,
            temperature=0.0,
            response_schema=TOC_EXTRACTION_SCHEMA,
            request_label="toc_extraction",
            semantic_attempt=2 if retry_reason else 1,
            system_instruction=system_instruction,
        )
        cleaned = _strip_json_fences(raw)
        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise GeminiMalformedResponseError(f"Gemini returned invalid TOC JSON: {exc}") from exc
        if not isinstance(parsed, list):
            raise GeminiMalformedResponseError("Gemini TOC response must be a JSON array.")
        return parsed

    def select_chapters_from_headings(
        self,
        candidates: Sequence[dict[str, Any]],
        total_pages: int,
    ) -> list[dict]:
        """Select true top-level headings using the detected language policy."""
        system_instruction, user_prompt = heading_selection_messages(
            candidates,
            total_pages,
            language_mode=self._language_mode,
            source_mode=self._source_mode,
        )
        raw = self.generate_text(
            user_prompt,
            temperature=0.0,
            response_schema=TOC_EXTRACTION_SCHEMA,
            request_label="toc_heading_inference",
            system_instruction=system_instruction,
        )
        cleaned = _strip_json_fences(raw)
        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise GeminiMalformedResponseError(f"Gemini returned invalid heading-TOC JSON: {exc}") from exc
        if not isinstance(parsed, list):
            raise GeminiMalformedResponseError("Gemini heading-TOC response must be a JSON array.")
        return parsed

    def translate_toc_titles(self, entries: Sequence["TocEntry"]) -> dict[int, str]:
        """Translate English TOC chapter titles into Amharic for sidebar display."""
        if not entries:
            return {}
        system_instruction, user_prompt = translate_toc_titles_messages(entries)
        raw = self.generate_text(
            user_prompt,
            temperature=0.1,
            response_schema=TRANSLATED_TOC_TITLES_SCHEMA,
            request_label="toc_title_translation",
            system_instruction=system_instruction,
        )
        cleaned = _strip_json_fences(raw)
        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise GeminiMalformedResponseError(
                f"Gemini returned invalid TOC translation JSON: {exc}"
            ) from exc
        if not isinstance(parsed, list):
            raise GeminiMalformedResponseError(
                "Gemini TOC translation response must be a JSON array."
            )
        translated: dict[int, str] = {}
        for item in parsed:
            if not isinstance(item, dict):
                continue
            idx = item.get("index")
            title_am = item.get("title_am")
            if isinstance(idx, int) and not isinstance(idx, bool) and isinstance(title_am, str) and title_am.strip():
                translated[idx] = title_am.strip()
        expected = {entry.index for entry in entries}
        missing = sorted(expected - set(translated.keys()))
        if missing:
            raise GeminiMalformedResponseError(
                f"Gemini TOC translation omitted chapter indices: {missing}"
            )
        return translated

    def translate_chapter_part(
        self,
        part: ChapterPart,
        *,
        request_attempt: int = 1,
        retry_reason: Optional[str] = None,
    ) -> dict[str, Any]:
        system_instruction, user_prompt = amharic_translation_part_messages(
            part, retry_reason=retry_reason
        )
        raw = self.generate_text(
            user_prompt,
            temperature=0.0 if request_attempt > 1 else 0.1,
            response_schema=TRANSLATION_PART_SCHEMA,
            request_label=f"chapter_part_translation={part.part_id}",
            semantic_attempt=request_attempt,
            system_instruction=system_instruction,
        )
        cleaned = _strip_json_fences(raw)
        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise GeminiMalformedResponseError(
                f"Gemini returned invalid chapter-part translation JSON: {exc}"
            ) from exc
        if not isinstance(parsed, dict):
            raise GeminiMalformedResponseError(
                "Gemini chapter-part translation response must be a JSON object."
            )
        return parsed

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
    ) -> dict:
        """Clean one chunk under separated systemInstruction + chunk payload."""
        window_lines = [f"{entry.index}: {entry.title}" for entry in window_entries]
        system_instruction, user_prompt = structured_chunk_messages(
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
            translate_to_amharic=self._translate_to_amharic,
            processing_mode=self._processing_mode,
        )

        pages = [int(page) for page in re.findall(r"<!--\s*page\s+(\d+)\s*-->", chunk_md)]
        page_range = f"{min(pages)}-{max(pages)}" if pages else "not present"
        logger.info(
            "PDF Gemini input chunk=%d/%d pages=%s chars=%d open_index=%s toc_window_entries=%d language=%s source=%s translate_am=%s",
            chunk_index + 1,
            total_chunks,
            page_range,
            len(chunk_md),
            open_index,
            len(window_lines),
            self._language_mode,
            self._source_mode,
            self._translate_to_amharic,
        )
        raw = self.generate_text(
            user_prompt,
            temperature=temperature,
            response_schema=STRUCTURED_CHUNK_SCHEMA,
            request_label=f"structured_chunk={chunk_index + 1}/{total_chunks}",
            semantic_attempt=request_attempt,
            system_instruction=system_instruction,
        )
        cleaned = _strip_json_fences(raw)
        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise GeminiMalformedResponseError(f"Gemini returned invalid structured chunk JSON: {exc}") from exc

        if not isinstance(parsed, dict) or not isinstance(parsed.get("segments"), list):
            raise GeminiMalformedResponseError("Gemini structured response missing 'segments' list.")

        logger.info(
            "PDF Gemini output chunk=%d/%d segments=%d",
            chunk_index + 1,
            total_chunks,
            len(parsed["segments"]),
        )
        return parsed


def _strip_json_fences(raw: str) -> str:
    text = raw.strip()
    match = re.match(r"^```(?:json)?\s*\n(.*?)\n```$", text, re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return text
