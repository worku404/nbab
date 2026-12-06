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


DEFAULT_GEMINI_MODEL = "gemini-3.1-flash-lite"
DEFAULT_LOOKAHEAD = 5
PAGE_HINT_SLACK_PAGES = 3
DEFAULT_TIMEOUT_SECONDS = 120
DEFAULT_MAX_OUTPUT_TOKENS = 8192

logger = logging.getLogger(__name__)

_METADATA_SCHEMA: dict = {
    "type": "OBJECT",
    "properties": {
        "title_en": {"type": "STRING"},
        "title_am": {"type": "STRING"},
        "author_en": {"type": "STRING"},
        "author_am": {"type": "STRING"},
        "description_en": {"type": "STRING"},
        "description_am": {"type": "STRING"},
        "languages": {"type": "ARRAY", "items": {"type": "STRING"}},
        "chapter_label_en": {"type": "STRING"},
        "chapter_label_am": {"type": "STRING"},
    },
    "required": [
        "title_en",
        "title_am",
        "author_en",
        "author_am",
        "description_en",
        "description_am",
        "languages",
        "chapter_label_en",
        "chapter_label_am",
    ],
}

_TOC_EXTRACTION_SCHEMA: dict = {
    "type": "ARRAY",
    "items": {
        "type": "OBJECT",
        "properties": {
            "label": {"type": "STRING"},
            "title": {"type": "STRING"},
            "page": {"type": "INTEGER", "nullable": True},
        },
        "required": ["label", "title", "page"],
    },
}

_STRUCTURED_CHUNK_SCHEMA: dict = {
    "type": "OBJECT",
    "properties": {
        "segments": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "chapter_index": {"type": "INTEGER", "nullable": True},
                    "title": {"type": "STRING"},
                    "source_start": {"type": "STRING"},
                    "markdown": {"type": "STRING"},
                },
                "required": ["chapter_index", "title", "source_start", "markdown"],
            },
        }
    },
    "required": ["segments"],
}

_KEY_ENV_NAMES = (
    "GEMINI_API_KEY",
    "API1_KEY",
    "API2_KEY",
    "API3_KEY",
    "API4_KEY",
    "API5_KEY",
    "API6_KEY",
    "API7_KEY",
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
                "Missing Gemini API key. Set GEMINI_API_KEY (and optional API1_KEY..API7_KEY)."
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

    @property
    def model(self) -> str:
        return self._config.model

    def set_retry_observer(
        self, observer: Optional[Callable[[dict[str, object]], None]]
    ) -> None:
        """Set an optional observer for transient retries; never receives prompts or API keys."""
        self._retry_observer = observer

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
        """Infer bilingual book metadata using strict JSON schema output."""
        prompt = (
            "You are preparing an uploaded PDF book for a bilingual Amharic/English reading app.\n"
            "Analyze the PDF metadata and opening text below.\n"
            "Return ONLY valid JSON matching the schema:\n"
            "- title_en: English title (translate or transliterate if Amharic-only)\n"
            "- title_am: Amharic title (translate or keep original if Amharic)\n"
            "- author_en: Author name in English or empty string\n"
            "- author_am: Author name in Amharic or same as author_en\n"
            "- description_en: 2-sentence summary in English\n"
            "- description_am: 2-sentence summary in Amharic\n"
            '- languages: ["am"], ["en"], or ["am", "en"]\n'
            '- chapter_label_en: "Chapter" or "Topic"\n'
            '- chapter_label_am: "ምዕራፍ" or "ርዕስ"\n\n'
            f"PDF Metadata: {json.dumps(pdf_meta, ensure_ascii=False)}\n\n"
            f"Opening Text:\n{front_matter_md[:12000]}"
        )
        raw = self.generate_text(
            prompt,
            temperature=0.1,
            response_schema=_METADATA_SCHEMA,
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
        """Extract printed TOC entries from opening/closing preview pages."""
        retry_note = (
            f"\nPREVIOUS ATTEMPT ISSUE:\n{retry_reason}\n"
            "Return strictly valid JSON array matching the schema.\n"
            if retry_reason
            else ""
        )
        prompt = (
            "You are reading extracted text from a PDF's opening pages (and possibly closing pages for back-of-book TOCs).\n"
            "Find the printed table of contents anywhere in these pages, then extract ONLY its top-level chapter entries.\n"
            "Rules:\n"
            "1. Return ONLY a JSON array of objects with 'label', 'title', and 'page'.\n"
            "2. Inspect all supplied pages. Read only contents rows; stop at ordinary chapter body text.\n"
            "3. Preserve the original language and script (Amharic, English, etc.). Repair minor OCR character distortions "
            "when the printed wording is clear from context, but never invent titles or return empty titles. "
            "If fewer than two genuine chapter rows exist, return [].\n"
            "4. Return top-level chapters, NOT subsections listed underneath them. Indented or decimal-numbered items (e.g. 1.1, 1.2) are subsections.\n"
            "5. Use explicit labels ('Chapter', 'ምዕራፍ', 'Part', 'ክፍል') together with numbering, grouping, and page progression.\n"
            "6. Put structural labels in 'label' and the descriptive heading in 'title'.\n"
            "7. 'page' is the printed starting page number (integer) or null if illegible.\n"
            "8. Exclude front-matter rows like Cover, Copyright, Dedication, Preface, Foreword, Table of Contents.\n"
            "9. Return entries in printed reading order. If no printed TOC exists in the supplied pages, return [].\n"
            f"{retry_note}\n"
            f"Preview Pages:\n{toc_pages_md[:24000]}"
        )
        raw = self.generate_text(
            prompt,
            temperature=0.0,
            response_schema=_TOC_EXTRACTION_SCHEMA,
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
        """Select true top-level chapter headings from candidate headings extracted across a TOC-less book."""
        lines = [
            f"page {c['page']} ({c.get('kind', 'heading')}): {c['text']}"
            for c in candidates[:140]
        ]
        prompt = (
            f"This {total_pages}-page book has no printed Table of Contents.\n"
            "Below are candidate headings extracted in reading order with their physical PDF page numbers.\n"
            "Select ONLY the true top-level chapters or major sections to split the book cleanly.\n"
            "Rules:\n"
            "1. Return ONLY a JSON array of objects with 'label', 'title', and 'page' (exact PDF page integer from the list).\n"
            "2. Preserve original language/script and exact wording.\n"
            "3. Exclude running headers, book title repetitions, minor subsections, exercises, figure captions, and front matter (Cover, Copyright, Preface, Foreword, Dedication).\n"
            "4. Keep entries in strictly ascending page order.\n"
            "5. If no clear top-level chapter headings appear in the list, return [].\n\n"
            "Candidate Headings:\n" + "\n".join(lines)
        )
        raw = self.generate_text(
            prompt,
            temperature=0.0,
            response_schema=_TOC_EXTRACTION_SCHEMA,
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
        """Clean one chunk and emit ordered TOC-anchored segments JSON."""
        window_lines: list[str] = []
        for entry in window_entries:
            if entry.page_hint is not None:
                lo = max(1, entry.page_hint - PAGE_HINT_SLACK_PAGES)
                hi = entry.page_hint + PAGE_HINT_SLACK_PAGES
                window_lines.append(
                    f"{entry.index}: {entry.title} (expected near PDF pages {lo}-{hi}; soft hint only)"
                )
            else:
                window_lines.append(f"{entry.index}: {entry.title}")

        open_desc = (
            f"{open_index}"
            if open_index is not None
            else "None (before Chapter 1 starts; pre-Chapter-1 front matter must use chapter_index = null)"
        )
        retry_block = (
            f"\nPREVIOUS RESPONSE FAILED VALIDATION:\n{retry_reason}\n"
            "Fix this exact problem while obeying all rules.\n"
            if retry_reason
            else ""
        )
        tail_block = (
            f"\nREAD-ONLY CONTEXT FROM END OF PREVIOUS CHUNK (DO NOT REPEAT THIS TEXT):\n"
            f"\"\"\"\n{previous_tail}\n\"\"\"\n"
            if previous_tail
            else ""
        )
        source_mode_instructions = (
            "SOURCE MODE: Text-only OCR from a scanned PDF. Images were not preserved as assets. "
            "Treat figure OCR text as source text in reading order. Do not invent image tags or missing visual content.\n"
            if text_only_scanned_pdf
            else "SOURCE MODE: Mixed/native PDF extraction. Preserve every valid image tag ![...](...) verbatim in source order; never invent new ones.\n"
        )

        prompt = (
            "You are cleaning one sequential PDF chunk and mapping its text onto the book's Table of Contents window.\n"
            + source_mode_instructions
            + "Rules:\n"
            "1. Use the listed TOC window as the chapter map. OCR may distort, split, or omit headings; use surrounding context and order to detect chapter starts. Use ### for subsection headings.\n"
            "2. Text continuing the currently open chapter uses chapter_index = open_index, title = \"\", source_start = \"\".\n"
            "3. A repeated running header or cross-reference is NOT a new chapter. When uncertain mid-book, continue the open chapter rather than inventing a split.\n"
            "4. When a listed chapter starts, emit a new segment with its listed chapter_index, its listed title, and a short verbatim source_start quote from the chunk. Do NOT repeat the chapter title or 'CHAPTER N' heading inside markdown.\n"
            "5. Keep chapter_index values strictly non-decreasing and inside the allowed TOC window.\n"
            "6. Front matter BEFORE Chapter 1 (cover, title page, copyright, dedication, preface, foreword, table of contents) and back matter AFTER the final chapter (index, ads, colophon) MUST use chapter_index = null (the app will drop them cleanly). Mid-book text between chapters belongs to the open chapter, not null.\n"
            "7. Preserve every source word and original reading order inside chapters. Fix clear OCR errors and broken Ethiopic/Latin encoding; strip running headers, footers, and standalone page numbers. Never paraphrase, summarize, translate, or add commentary.\n"
            "8. Format faithful chapter prose as clean Markdown when the source supports it: headings (##/###), bullet/numbered lists, blockquotes (>), fenced code blocks (```), Markdown tables, and callouts when explicitly marked. Do not guess structure where OCR lost layout.\n"
            "9. Preserve the original language and script (Amharic/English/etc.). If the chunk contains ONLY droppable front/back matter or blank/unreadable pages, return a single segment with chapter_index = null and markdown = \"\".\n"
            "10. Return ONLY JSON matching: {\"segments\": [{\"chapter_index\": integer|null, \"title\": string, \"source_start\": string, \"markdown\": string}]}.\n\n"
            f"Chunk {chunk_index + 1} of {total_chunks}\n"
            f"Open chapter index: {open_desc}\n"
            "Allowed TOC Chapter Window:\n"
            + "\n".join(window_lines)
            + tail_block
            + retry_block
            + f"\nSource Chunk:\n{chunk_md}"
        )

        pages = [int(page) for page in re.findall(r"<!--\s*page\s+(\d+)\s*-->", chunk_md)]
        page_range = f"{min(pages)}-{max(pages)}" if pages else "not present"
        logger.info(
            "PDF Gemini input chunk=%d/%d pages=%s chars=%d open_index=%s toc_window_entries=%d",
            chunk_index + 1,
            total_chunks,
            page_range,
            len(chunk_md),
            open_index,
            len(window_lines),
        )
        raw = self.generate_text(
            prompt,
            temperature=temperature,
            response_schema=_STRUCTURED_CHUNK_SCHEMA,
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