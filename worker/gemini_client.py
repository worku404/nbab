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
from worker.prompts import (
    METADATA_SCHEMA,
    STRUCTURED_CHUNK_SCHEMA,
    TOC_EXTRACTION_SCHEMA,
    heading_selection_prompt,
    metadata_prompt,
    structured_chunk_prompt,
    toc_prompt,
)


DEFAULT_GEMINI_MODEL = "gemini-3.1-flash-lite"
DEFAULT_LOOKAHEAD = 5
PAGE_HINT_SLACK_PAGES = 3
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


class GeminiError(RuntimeError):
    """Base error for Gemini formatting failures."""


class GeminiConfigError(GeminiError):
    """Raised when no valid Gemini API keys or model configuration are present."""


class GeminiRateLimitError(GeminiError):
    """Raised when a Gemini API key hits HTTP 429, 5xx, timeout, or transient network limits."""


class GeminiKeyRejectedError(GeminiError):
    """Raised when one API key is rejected (400/401/403) so the pool can drop that key."""


class GeminiMalformedResponseError(GeminiError):
    """Raised when Gemini returns invalid JSON or fails structured schema shape."""


class GeminiTruncatedResponseError(GeminiMalformedResponseError):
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


@dataclass(frozen=True)
class GeminiConfig:
    """Validated Gemini API configuration."""

    api_keys: tuple[str, ...]
    model: str = DEFAULT_GEMINI_MODEL
    api_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS
    max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS
    diagnostics_enabled: bool = False

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "GeminiConfig":
        source = env if env is not None else os.environ
        keys: list[str] = []
        for name in _KEY_ENV_NAMES:
            val = (source.get(name) or "").strip()
            if val and val not in keys:
                keys.append(val)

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
            model=model,
            timeout_seconds=max(15, timeout_seconds),
            max_output_tokens=max(1024, max_output_tokens),
            diagnostics_enabled=diagnostics_enabled,
        )


class GeminiKeyPool:
    """Thread-safe round-robin API key pool with dead-key quarantine."""

    def __init__(self, keys: tuple[str, ...]) -> None:
        if not keys:
            raise GeminiConfigError("GeminiKeyPool requires at least one API key.")
        self._keys = list(keys)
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

    @property
    def size(self) -> int:
        with self._lock:
            return sum(1 for k in self._keys if k not in self._dead)


class GeminiFormatter:
    """Calls Gemini to extract metadata, detect/select chapters, and structure OCR markdown."""

    DEFAULT_BACKOFF_SECONDS = (2.0, 4.0, 8.0, 16.0)

    def __init__(
        self,
        config: Optional[GeminiConfig] = None,
        urlopen_fn: Callable[..., object] = urlopen,
        sleep_fn: Callable[[float], None] = time.sleep,
        backoff_seconds: tuple[float, ...] = DEFAULT_BACKOFF_SECONDS,
    ) -> None:
        self._config = config or GeminiConfig.from_env()
        self._pool = GeminiKeyPool(self._config.api_keys)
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
            keys_to_try = self._pool.size
            if keys_to_try <= 0:
                raise GeminiConfigError("All configured Gemini API keys were rejected.")
            max_api_attempts = keys_to_try * max_rounds

            for _ in range(keys_to_try):
                api_key = self._pool.next_key()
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
                    )
                except GeminiKeyRejectedError as exc:
                    last_error = exc
                    self._pool.mark_dead(api_key)
                    logger.warning(
                        "Gemini API key rejected (%s); quarantined key, %d healthy key(s) remaining.",
                        _safe_failure_kind(exc),
                        self._pool.size,
                    )
                    if self._pool.size == 0:
                        raise GeminiError(f"All Gemini API keys were rejected: {exc}") from exc
                    continue
                except GeminiRateLimitError as exc:
                    last_error = exc
                    if self._retry_observer is not None:
                        try:
                            self._retry_observer({
                                "event_type": (
                                    "gemini_api_retry"
                                    if api_attempt < max_api_attempts
                                    else "gemini_api_failed"
                                ),
                                "request_label": request_label,
                                "semantic_attempt": semantic_attempt,
                                "api_attempt": api_attempt,
                                "max_api_attempts": max_api_attempts,
                                "failure_kind": _safe_failure_kind(exc),
                            })
                        except Exception:
                            logger.exception("Gemini retry observer failed; request retry continues.")
                    if self._config.diagnostics_enabled:
                        logger.warning(
                            "Gemini attempt failed: model=%s request=%s semantic_attempt=%d api_attempt=%d elapsed_ms=%d failure_kind=%s",
                            self._config.model,
                            request_label,
                            semantic_attempt,
                            api_attempt,
                            round((time.monotonic() - started_at) * 1000),
                            _safe_failure_kind(exc),
                        )
                    continue
                except GeminiError as exc:
                    if self._config.diagnostics_enabled:
                        logger.error(
                            "Gemini attempt failed: model=%s request=%s semantic_attempt=%d api_attempt=%d elapsed_ms=%d failure_kind=%s",
                            self._config.model,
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
    ) -> str:
        url = (
            f"{self._config.api_base_url.rstrip('/')}/models/{self._config.model}"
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
            if exc.code in (429, 500, 502, 503, 504):
                raise GeminiRateLimitError(f"Gemini API temporary HTTP {exc.code}") from exc
            if exc.code in (401, 403):
                raise GeminiKeyRejectedError(f"Gemini API key rejected with HTTP {exc.code}") from exc
            if exc.code == 400:
                err_body = ""
                try:
                    err_body = exc.read().decode("utf-8", errors="ignore").lower()
                except Exception:
                    pass
                if "api key" in err_body or "api_key" in err_body:
                    raise GeminiKeyRejectedError("Gemini API key invalid (HTTP 400)") from exc
            raise GeminiError(f"Gemini API failed with HTTP {exc.code}") from exc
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
                self._config.model,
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
