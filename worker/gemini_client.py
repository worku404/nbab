"""Gemini API client with resilient multi-key rotation, truncation detection, and structured schemas."""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import os
import re
import threading
import time
from typing import TYPE_CHECKING, Any, Callable, Mapping, Optional, Sequence
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

if TYPE_CHECKING:
    from worker.toc_detector import TocEntry

from worker.language_detection import LANGUAGE_MIXED, SUPPORTED_LANGUAGE_MODES
from worker.formatter_settings import DEFAULT_LOOKAHEAD, PAGE_HINT_SLACK_PAGES
from worker.formatter_errors import (
    FormatterError,
    FormatterMalformedResponseError,
    FormatterTruncatedResponseError,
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


DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
RETRY_FALLBACK_GEMINI_MODEL = "gemini-3.1-flash-lite"
DEFAULT_TIMEOUT_SECONDS = 120
DEFAULT_MAX_OUTPUT_TOKENS = 8192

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
    "API12_KEY"
)


class GeminiError(FormatterError):
    """Base error for Gemini formatting failures."""


class GeminiConfigError(GeminiError):
    """Raised when no valid Gemini API keys or model configuration are present."""


class GeminiRateLimitError(GeminiError):
    """Raised when a Gemini API key hits HTTP 429, 5xx, timeout, or transient network limits."""

    def __init__(
        self,
        message: str,
        diagnostics: Optional[Mapping[str, object]] = None,
    ) -> None:
        super().__init__(message)
        self.diagnostics = dict(diagnostics or {})


class GeminiKeyRejectedError(GeminiError):
    """Raised when one API key is rejected (400/401/403) so the pool can drop that key."""


class GeminiMalformedResponseError(GeminiError, FormatterMalformedResponseError):
    """Raised when Gemini returns invalid JSON or fails structured schema shape."""


class GeminiTruncatedResponseError(
    GeminiMalformedResponseError, FormatterTruncatedResponseError
):
    """Raised when Gemini hits MAX_TOKENS and truncates structured output."""


def _safe_failure_kind(exc: Exception) -> str:
    """Return a low-risk category for diagnostics without logging sensitive payloads."""
    if isinstance(exc, GeminiTruncatedResponseError):
        return "max_tokens"
    if isinstance(exc, GeminiKeyRejectedError):
        return "key_rejected"
    message = str(exc).lower()
    if "timed out" in message or "timeout" in message:
        return "timeout"
    if "network error" in message:
        return "network"
    match = re.search(r"http\s+(\d{3})", message)
    if match:
        return f"http_{match.group(1)}"
    return type(exc).__name__


def _safe_log_text(value: object, limit: int = 320) -> str:
    """Bound and redact provider text before it reaches logs or job events."""
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", str(value or ""))
    text = re.sub(r"AIza[0-9A-Za-z_-]{20,}", "[redacted-api-key]", text)
    text = re.sub(r"(?i)([?&]key=)[^&\s]+", r"\1[redacted]", text)
    text = re.sub(r"(?i)(api[_ -]?key\s*[:=]\s*)[^\s,;]+", r"\1[redacted]", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def _provider_error_diagnostics(
    raw_body: str,
    http_status: int,
    headers: object = None,
) -> dict[str, object]:
    """Extract only useful, non-secret fields from a Google API error response."""
    result: dict[str, object] = {"http_status": http_status}
    try:
        payload = json.loads(raw_body)
    except (TypeError, json.JSONDecodeError):
        payload = None

    error = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(error, dict):
        if error.get("status"):
            result["provider_status"] = _safe_log_text(error["status"], 80)
        if error.get("code") is not None:
            result["provider_code"] = error["code"]
        if error.get("message"):
            result["provider_message"] = _safe_log_text(error["message"])

        quota_violations: list[dict[str, object]] = []
        details = error.get("details")
        if isinstance(details, list):
            for detail in details:
                if not isinstance(detail, dict):
                    continue
                detail_type = str(detail.get("@type") or "")
                if detail_type.endswith("QuotaFailure"):
                    violations = detail.get("violations")
                    if not isinstance(violations, list):
                        continue
                    for violation in violations:
                        if not isinstance(violation, dict):
                            continue
                        item: dict[str, object] = {}
                        for field in ("quotaMetric", "quotaId", "quotaValue"):
                            if violation.get(field) is not None:
                                item[field] = _safe_log_text(violation[field], 120)
                        dimensions = violation.get("quotaDimensions")
                        if isinstance(dimensions, dict):
                            safe_dimensions = {
                                key: _safe_log_text(dimensions[key], 80)
                                for key in ("model", "location", "region")
                                if dimensions.get(key) is not None
                            }
                            if safe_dimensions:
                                item["quotaDimensions"] = safe_dimensions
                        if item:
                            quota_violations.append(item)
                elif detail_type.endswith("RetryInfo"):
                    retry_delay = detail.get("retryDelay")
                    if retry_delay:
                        result["provider_retry_delay"] = _safe_log_text(retry_delay, 80)
        if quota_violations:
            result["quota_violations"] = quota_violations[:8]

    retry_after = None
    try:
        retry_after = headers.get("Retry-After") if headers is not None else None
    except (AttributeError, TypeError):
        pass
    if retry_after:
        result["retry_after"] = _safe_log_text(retry_after, 80)
    return result


def _format_provider_cause(diagnostics: Mapping[str, object]) -> str:
    """Format a short explanation without dumping the raw response body."""
    parts: list[str] = []
    if diagnostics.get("provider_status"):
        parts.append(str(diagnostics["provider_status"]))
    if diagnostics.get("provider_message"):
        parts.append(str(diagnostics["provider_message"]))
    violations = diagnostics.get("quota_violations")
    if isinstance(violations, list):
        quota_descriptions: list[str] = []
        for item in violations:
            if not isinstance(item, dict):
                continue
            fields = []
            if item.get("quotaMetric"):
                fields.append(f"metric={item['quotaMetric']}")
            if item.get("quotaId"):
                fields.append(f"id={item['quotaId']}")
            if item.get("quotaValue"):
                fields.append(f"value={item['quotaValue']}")
            dimensions = item.get("quotaDimensions")
            if isinstance(dimensions, dict):
                fields.extend(f"{key}={value}" for key, value in dimensions.items())
            if fields:
                quota_descriptions.append("{" + ",".join(fields) + "}")
        if quota_descriptions:
            parts.append("quota=" + " ".join(quota_descriptions))
    if diagnostics.get("provider_retry_delay"):
        parts.append(f"provider_retry_delay={diagnostics['provider_retry_delay']}")
    if diagnostics.get("retry_after"):
        parts.append(f"retry_after={diagnostics['retry_after']}")
    return _safe_log_text("; ".join(parts), 700) or "provider supplied no further error details"


@dataclass(frozen=True)
class GeminiConfig:
    """Validated Gemini API configuration."""

    api_keys: tuple[str, ...]
    model: str = DEFAULT_GEMINI_MODEL
    api_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS
    max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS
    diagnostics_enabled: bool = False
    api_key_names: tuple[str, ...] = ()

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

        timeout_raw = (source.get("GEMINI_TIMEOUT_SECONDS") or "").strip()
        timeout_seconds = int(timeout_raw) if timeout_raw.isdigit() else DEFAULT_TIMEOUT_SECONDS

        max_tok_raw = (source.get("GEMINI_MAX_OUTPUT_TOKENS") or "").strip()
        max_output_tokens = int(max_tok_raw) if max_tok_raw.isdigit() else DEFAULT_MAX_OUTPUT_TOKENS

        diagnostics_enabled = (
            (source.get("PDF_RUNTIME") or "").strip().lower() == "local"
            or (source.get("GEMINI_DIAGNOSTICS") or "").strip().lower()
            in {"1", "true", "yes", "on"}
        )
        return cls(
            api_keys=tuple(keys),
            api_key_names=tuple(key_names),
            model=model,
            timeout_seconds=max(15, timeout_seconds),
            max_output_tokens=max(1024, max_output_tokens),
            diagnostics_enabled=diagnostics_enabled,
        )


class GeminiKeyPool:
    """Thread-safe round-robin API key pool with dead-key quarantine."""

    def __init__(self, keys: tuple[str, ...], labels: tuple[str, ...] = ()) -> None:
        if not keys:
            raise GeminiConfigError("GeminiKeyPool requires at least one API key.")
        self._keys = list(keys)
        self._labels = {
            key: (labels[index] if index < len(labels) else f"key_{index + 1}")
            for index, key in enumerate(keys)
        }
        self._dead: set[str] = set()
        self._lock = threading.Lock()
        self._idx = 0

    def next_key(self) -> str:
        with self._lock:
            alive = [k for k in self._keys if k not in self._dead]
            if not alive:
                raise GeminiConfigError("All configured Gemini API keys were rejected (401/403).")
            key = alive[self._idx % len(alive)]
            self._idx += 1
            return key

    def mark_dead(self, key: str) -> None:
        with self._lock:
            self._dead.add(key)

    def label_for(self, key: str) -> str:
        """Return the environment variable name, never the credential itself."""
        with self._lock:
            return self._labels.get(key, "unknown_key_slot")

    @property
    def size(self) -> int:
        with self._lock:
            return sum(1 for k in self._keys if k not in self._dead)


class GeminiFormatter:
    """Calls Gemini to extract metadata, detect/select chapters, and structure OCR markdown."""

    provider = "google"

    DEFAULT_BACKOFF_SECONDS = (2.0, 4.0, 8.0, 16.0)

    def __init__(
        self,
        config: Optional[GeminiConfig] = None,
        urlopen_fn: Callable[..., object] = urlopen,
        sleep_fn: Callable[[float], None] = time.sleep,
        backoff_seconds: tuple[float, ...] = DEFAULT_BACKOFF_SECONDS,
    ) -> None:
        self._config = config or GeminiConfig.from_env()
        self._pool = GeminiKeyPool(self._config.api_keys, self._config.api_key_names)
        self._urlopen = urlopen_fn
        self._sleep = sleep_fn
        self._backoff_seconds = backoff_seconds
        self._retry_observer: Optional[Callable[[dict[str, object]], None]] = None
        self._language_mode = LANGUAGE_MIXED
        self._source_mode = "mixed"

    @property
    def model(self) -> str:
        return self._config.model

    def set_retry_observer(
        self, observer: Optional[Callable[[dict[str, object]], None]]
    ) -> None:
        """Set an optional observer for transient retries; never receives prompts or API keys."""
        self._retry_observer = observer

    def set_prompt_context(self, language_mode: str, source_mode: str) -> None:
        """Set per-job prompt policy. Extraction itself is not affected."""
        self._language_mode = (
            language_mode if language_mode in SUPPORTED_LANGUAGE_MODES else LANGUAGE_MIXED
        )
        self._source_mode = source_mode if source_mode in {"ocr", "native", "mixed"} else "mixed"

    def generate_text(
        self,
        prompt: str,
        temperature: float = 0.2,
        response_schema: Optional[dict] = None,
        request_label: str = "unlabeled",
        semantic_attempt: int = 1,
    ) -> str:
        """Send a prompt to Gemini, quarantining bad keys and backing off on 429/5xx."""
        if not prompt or not prompt.strip():
            raise ValueError("Prompt must not be empty.")

        max_rounds = len(self._backoff_seconds) + 1
        last_error: Optional[Exception] = None
        api_attempt = 0

        for round_idx in range(max_rounds):
            request_model = self._config.model
            # The default five rounds use Gemini 3.5 for the initial request and
            # its first two retries, then Gemini 3.1 for the final two rounds.
            if (
                self._config.model == DEFAULT_GEMINI_MODEL
                and max_rounds > 2
                and round_idx >= max_rounds - 2
            ):
                request_model = RETRY_FALLBACK_GEMINI_MODEL

            keys_to_try = self._pool.size
            if keys_to_try <= 0:
                raise GeminiConfigError("All configured Gemini API keys were rejected.")
            max_api_attempts = keys_to_try * max_rounds

            for _ in range(keys_to_try):
                api_key = self._pool.next_key()
                key_slot = self._pool.label_for(api_key)
                api_attempt += 1
                started_at = time.monotonic()
                try:
                    return self._call_api(
                        api_key,
                        prompt,
                        temperature=temperature,
                        response_schema=response_schema,
                        request_label=request_label,
                        semantic_attempt=semantic_attempt,
                        api_attempt=api_attempt,
                        started_at=started_at,
                        model=request_model,
                    )
                except GeminiKeyRejectedError as exc:
                    last_error = exc
                    self._pool.mark_dead(api_key)
                    logger.warning(
                        "Gemini API key rejected: key_slot=%s failure_kind=%s; quarantined key, %d healthy key(s) remaining.",
                        key_slot,
                        _safe_failure_kind(exc),
                        self._pool.size,
                    )
                    if self._pool.size == 0:
                        raise GeminiError(f"All Gemini API keys were rejected: {exc}") from exc
                    continue
                except GeminiRateLimitError as exc:
                    last_error = exc
                    cause = _format_provider_cause(exc.diagnostics)
                    retry_details = {
                        **exc.diagnostics,
                        "key_slot": key_slot,
                        "retry_round": round_idx + 1,
                        "total_rounds": max_rounds,
                    }
                    if self._retry_observer is not None:
                        try:
                            self._retry_observer({
                                "event_type": (
                                    "gemini_api_retry"
                                    if api_attempt < max_api_attempts
                                    else "gemini_api_failed"
                                ),
                                "provider": self.provider,
                                "model": request_model,
                                "request_label": request_label,
                                "semantic_attempt": semantic_attempt,
                                "api_attempt": api_attempt,
                                "max_api_attempts": max_api_attempts,
                                "failure_kind": _safe_failure_kind(exc),
                                "provider_cause": cause,
                                **retry_details,
                            })
                        except Exception:
                            logger.exception("Gemini retry observer failed; request retry continues.")
                    logger.warning(
                        "Gemini attempt failed: model=%s request=%s key_slot=%s semantic_attempt=%d retry_round=%d/%d api_attempt=%d/%d elapsed_ms=%d http_status=%s failure_kind=%s cause=%s",
                        request_model,
                        request_label,
                        key_slot,
                        semantic_attempt,
                        round_idx + 1,
                        max_rounds,
                        api_attempt,
                        max_api_attempts,
                        round((time.monotonic() - started_at) * 1000),
                        exc.diagnostics.get("http_status", "unavailable"),
                        _safe_failure_kind(exc),
                        cause,
                    )
                    continue
                except GeminiError as exc:
                    if self._config.diagnostics_enabled:
                        logger.error(
                            "Gemini attempt failed: model=%s request=%s semantic_attempt=%d api_attempt=%d elapsed_ms=%d failure_kind=%s",
                            request_model,
                            request_label,
                            semantic_attempt,
                            api_attempt,
                            round((time.monotonic() - started_at) * 1000),
                            _safe_failure_kind(exc),
                        )
                    raise

            if round_idx < len(self._backoff_seconds):
                self._sleep(self._backoff_seconds[round_idx])

        raise GeminiError(
            f"All Gemini API keys failed or were rate-limited: {last_error}"
        ) from last_error

    def _call_api(
        self,
        api_key: str,
        prompt: str,
        temperature: float,
        response_schema: Optional[dict] = None,
        request_label: str = "unlabeled",
        semantic_attempt: int = 1,
        api_attempt: int = 1,
        started_at: Optional[float] = None,
        model: Optional[str] = None,
    ) -> str:
        request_model = model or self._config.model
        url = (
            f"{self._config.api_base_url.rstrip('/')}/models/{request_model}"
            f":generateContent?key={api_key}"
        )
        gen_cfg: dict[str, Any] = {
            "temperature": temperature,
            "maxOutputTokens": self._config.max_output_tokens,
        }
        if response_schema is not None:
            gen_cfg["responseMimeType"] = "application/json"
            gen_cfg["responseSchema"] = response_schema

        body = json.dumps(
            {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": gen_cfg,
            }
        ).encode("utf-8")

        req = Request(
            url=url,
            data=body,
            method="POST",
            headers={"Content-Type": "application/json"},
        )

        try:
            with self._urlopen(req, timeout=self._config.timeout_seconds) as resp:
                raw = resp.read().decode("utf-8")
        except HTTPError as exc:
            error_body = ""
            try:
                error_body = exc.read(64 * 1024).decode("utf-8", errors="replace")
            except Exception:
                pass
            diagnostics = _provider_error_diagnostics(
                error_body,
                exc.code,
                getattr(exc, "headers", None),
            )
            cause = _format_provider_cause(diagnostics)
            if exc.code in (429, 500, 502, 503, 504):
                raise GeminiRateLimitError(
                    f"Gemini API temporary HTTP {exc.code}: {cause}",
                    diagnostics=diagnostics,
                ) from exc
            if exc.code in (401, 403):
                raise GeminiKeyRejectedError(
                    f"Gemini API key rejected with HTTP {exc.code}: {cause}"
                ) from exc
            if exc.code == 400:
                if "api key" in error_body.lower() or "api_key" in error_body.lower():
                    raise GeminiKeyRejectedError(
                        f"Gemini API key invalid (HTTP 400): {cause}"
                    ) from exc
            raise GeminiError(
                f"Gemini API failed with HTTP {exc.code}: {cause}"
            ) from exc
        except URLError as exc:
            raise GeminiRateLimitError(f"Gemini network error: {exc.reason}") from exc
        except TimeoutError as exc:
            raise GeminiRateLimitError("Gemini API request timed out.") from exc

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
            elapsed_ms = (
                round((time.monotonic() - started_at) * 1000)
                if started_at is not None
                else -1
            )
            logger.info(
                "Gemini response diagnostics: model=%s request=%s semantic_attempt=%d api_attempt=%d elapsed_ms=%d finish_reason=%s candidates=%d input_tokens=%s output_tokens=%s thinking_tokens=%s total_tokens=%s response_chars=%d",
                request_model,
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
        """Infer bilingual book metadata using the selected prompt policy."""
        prompt = metadata_prompt(
            front_matter_md,
            pdf_meta,
            language_mode=self._language_mode,
            source_mode=self._source_mode,
        )
        raw = self.generate_text(
            prompt,
            temperature=0.1,
            response_schema=METADATA_SCHEMA,
            request_label="metadata",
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
        cleaned = _strip_json_fences(raw)
        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise GeminiMalformedResponseError(f"Gemini returned invalid heading-TOC JSON: {exc}") from exc
        if not isinstance(parsed, list):
            raise GeminiMalformedResponseError("Gemini heading-TOC response must be a JSON array.")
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
        """Clean one chunk under the persisted job language and source policy."""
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
        )

        pages = [int(page) for page in re.findall(r"<!--\s*page\s+(\d+)\s*-->", chunk_md)]
        page_range = f"{min(pages)}-{max(pages)}" if pages else "not present"
        logger.info(
            "PDF Gemini input chunk=%d/%d pages=%s chars=%d open_index=%s toc_window_entries=%d language=%s source=%s",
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
