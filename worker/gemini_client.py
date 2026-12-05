"""Gemini API client with multi-key rotation for PDF cleaning and structuring."""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import os
import re
import threading
import time
from typing import TYPE_CHECKING, Callable, Mapping, Optional, Sequence
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

if TYPE_CHECKING:
    from worker.toc_detector import TocEntry


DEFAULT_GEMINI_MODEL = "gemini-3.1-flash-lite"
DEFAULT_LOOKAHEAD = 2
PAGE_HINT_SLACK_PAGES = 2
logger = logging.getLogger(__name__)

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
    """Raised when a Gemini API key hits HTTP 429 or transient quota limits."""


class GeminiMalformedResponseError(GeminiError):
    """Raised when Gemini returns invalid JSON or fails structured schema shape."""


def _safe_failure_kind(exc: Exception) -> str:
    """Return a low-risk category for diagnostics without logging error payloads."""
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
    timeout_seconds: int = 45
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
                "Missing Gemini API key. Set GEMINI_API_KEY (and optional API2_KEY..API7_KEY)."
            )

        model = (source.get("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL).strip()
        if not model:
            raise GeminiConfigError("GEMINI_MODEL cannot be empty.")

        diagnostics_enabled = (
            (source.get("PDF_RUNTIME") or "").strip().lower() == "local"
            or (source.get("GEMINI_DIAGNOSTICS") or "").strip().lower() in {
                "1", "true", "yes", "on"
            }
        )
        return cls(
            api_keys=tuple(keys),
            model=model,
            diagnostics_enabled=diagnostics_enabled,
        )


class GeminiKeyPool:
    """Thread-safe round-robin API key pool."""

    def __init__(self, keys: tuple[str, ...]) -> None:
        if not keys:
            raise GeminiConfigError("GeminiKeyPool requires at least one API key.")
        self._keys = keys
        self._lock = threading.Lock()
        self._idx = 0

    def next_key(self) -> str:
        with self._lock:
            key = self._keys[self._idx % len(self._keys)]
            self._idx += 1
            return key

    @property
    def size(self) -> int:
        return len(self._keys)


class GeminiFormatter:
    """Calls Gemini 3.1 Flash Lite to extract metadata and structure OCR markdown."""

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
        """Send a prompt to Gemini, rotating keys and backing off on 429/5xx."""
        if not prompt or not prompt.strip():
            raise ValueError("Prompt must not be empty.")

        max_rounds = len(self._backoff_seconds) + 1
        max_api_attempts = self._pool.size * max_rounds
        last_error: Optional[Exception] = None
        api_attempt = 0

        for round_idx in range(max_rounds):
            for _ in range(self._pool.size):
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
                except GeminiRateLimitError as exc:
                    last_error = exc
                    if self._retry_observer is not None:
                        try:
                            self._retry_observer({
                                "event_type": "gemini_api_retry" if api_attempt < max_api_attempts else "gemini_api_failed",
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
        gen_cfg: dict = {"temperature": temperature}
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
                raise GeminiRateLimitError(
                    f"Gemini API temporary HTTP {exc.code}"
                ) from exc
            raise GeminiError(f"Gemini API failed with HTTP {exc.code}") from exc
        except URLError as exc:
            raise GeminiRateLimitError(f"Gemini network error: {exc.reason}") from exc
        except TimeoutError as exc:
            raise GeminiRateLimitError("Gemini API request timed out.") from exc

        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise GeminiError("Unexpected Gemini API response structure.") from exc

        candidates = data.get("candidates", []) if isinstance(data, dict) else []
        text = ""
        if isinstance(candidates, list) and candidates:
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
            finish_reasons = [
                str(candidate.get("finishReason") or "unknown")
                for candidate in candidates
                if isinstance(candidate, dict)
            ]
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
                ",".join(finish_reasons) or "none",
                len(candidates) if isinstance(candidates, list) else 0,
                usage.get("promptTokenCount", "unavailable"),
                usage.get("candidatesTokenCount", "unavailable"),
                usage.get("thoughtsTokenCount", "unavailable"),
                usage.get("totalTokenCount", "unavailable"),
                len(text),
            )
        if not text:
            raise GeminiError("Gemini API returned an empty or unexpected response.")
        return text

    def extract_metadata(self, front_matter_md: str, pdf_meta: dict) -> dict:
        """Infer bilingual book metadata from the front matter."""
        prompt = (
            "You are preparing an uploaded PDF book for a bilingual Amharic/English reading app.\n"
            "Analyze the PDF metadata and the front-matter markdown below.\n"
            "Return ONLY valid JSON (no markdown fences) with these exact keys:\n"
            "{\n"
            '  "title_en": "English title (translate or transliterate if Amharic-only)",\n'
            '  "title_am": "Amharic title (translate or keep original if Amharic)",\n'
            '  "author_en": "Author name in English or empty string",\n'
            '  "author_am": "Author name in Amharic or same as author_en",\n'
            '  "description_en": "2-sentence summary in English",\n'
            '  "description_am": "2-sentence summary in Amharic",\n'
            '  "languages": ["am"] or ["en"] or ["am", "en"],\n'
            '  "chapter_label_en": "Chapter" or "Topic",\n'
            '  "chapter_label_am": "ምዕራፍ" or "ርዕስ",\n'
            "}\n\n"
            f"PDF Metadata: {json.dumps(pdf_meta, ensure_ascii=False)}\n\n"
            f"Front Matter:\n{front_matter_md[:14000]}"
        )
        raw = self.generate_text(
            prompt,
            temperature=0.1,
            request_label="metadata",
        )
        cleaned = _strip_json_fences(raw)
        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise GeminiError(f"Gemini returned invalid metadata JSON: {exc}") from exc

        if not isinstance(parsed, dict):
            raise GeminiError("Gemini metadata response must be a JSON object.")
        if not parsed.get("title_en") or not parsed.get("title_am"):
            raise GeminiError("Gemini metadata response missing required titles.")
        if not isinstance(parsed.get("languages"), list) or not parsed["languages"]:
            raise GeminiError("Gemini metadata response missing languages list.")
        return parsed

    def extract_toc_from_pages(self, toc_pages_md: str) -> list[dict]:
        """Extract printed TOC entries from selected contents-page OCR."""
        prompt = (
            "You are reading OCR text from the PDF's opening pages (at most the first 10 physical PDF pages).\n"
            "Find the printed table of contents anywhere in these pages, then extract only its top-level chapter entries. "
            "Do not assume the contents heading or entries are on a particular page. Inspect all supplied page text and use it as the source of truth.\n"
            "Rules:\n"
            "1. Return ONLY a JSON array of objects with label, title, and page.\n"
            "2. Inspect all supplied pages. Read only contents rows; stop at ordinary chapter body text even if more pages were supplied.\n"
            "3. Preserve the original language and script. Correct distorted OCR in a chapter title when the intended printed wording is recoverable from the TOC context, using its nearby printed page number as a clue when available; never copy garbled OCR as a title or invent unsupported wording. Return every recoverable top-level chapter title, and never return an empty title. If fewer than two usable chapter titles can be recovered, return an empty JSON array.\n"
            "4. Return the main chapter or group headings, not every topic listed beneath them. Numbered or indented items grouped under a parent heading are subsections, not separate chapters, unless the contents page clearly presents them as top-level chapters.\n"
            "5. Use hierarchy clues together: explicit chapter labels (such as 'Chapter' or 'ምዕራፍ') are strong evidence, but are not required. Also consider grouping, indentation, numbering patterns, spacing, and page sequence. OCR may distort or omit a label, so do not rely on an exact keyword alone.\n"
            "6. When the hierarchy is ambiguous, prefer clearly supported parent chapter headings and omit doubtful subordinate topics rather than inflating the chapter count. Do not invent parent headings or titles.\n"
            "7. Put a chapter's structural label in 'label' and its descriptive heading in 'title'. If there is no separate label or descriptive title, use the printed heading for the available field(s).\n"
            "8. 'page' is the printed starting page of the top-level chapter, not the physical PDF page number. Use null if no printed page is legible.\n"
            "9. Return chapter entries in printed reading order. Exclude subsection rows, the contents heading, front matter, and non-chapter text. If no chapter rows are present in the supplied pages, return an empty array [].\n\n"
            f"Selected TOC page OCR:\n{toc_pages_md}"
        )
        raw = self.generate_text(
            prompt,
            temperature=0.0,
            response_schema=_TOC_EXTRACTION_SCHEMA,
            request_label="toc_extraction",
        )
        cleaned = _strip_json_fences(raw)
        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise GeminiMalformedResponseError(f"Gemini returned invalid TOC JSON: {exc}") from exc
        if not isinstance(parsed, list):
            raise GeminiMalformedResponseError("Gemini TOC response must be a JSON array.")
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
    ) -> dict:
        """Clean one chunk and emit ordered TOC-anchored segments JSON."""
        window_lines: list[str] = []
        for entry in window_entries:
            if entry.page_hint is not None:
                lo = max(1, entry.page_hint - PAGE_HINT_SLACK_PAGES)
                hi = entry.page_hint + PAGE_HINT_SLACK_PAGES
                window_lines.append(
                    f"{entry.index}: {entry.title} "
                    f"(expected near PDF pages {lo}-{hi}; may be wrong; "
                    f"if the title is not there, look elsewhere in this chunk; never invent)"
                )
            else:
                window_lines.append(f"{entry.index}: {entry.title}")

        open_desc = (
            f"{open_index}"
            if open_index is not None
            else "None (no chapter opened yet; before the first listed chapter)"
        )
        retry_block = (
            f"\nPREVIOUS RESPONSE FAILED VALIDATION:\n{retry_reason}\n"
            "Fix this exact problem in your output while following all rules strictly.\n"
            if retry_reason
            else ""
        )
        prompt = (
            "You are cleaning one sequential PDF chunk and mapping its text onto the book's exact Table of Contents window.\n"
            "Prompt Rules:\n"
            "1. Use the listed TOC chapters as the chapter map. Use the surrounding text and reading order to identify a chapter transition; OCR may distort, split, or omit the printed heading. Keep ordinary headings inside the current chapter. Use ### for subsection headings inside markdown.\n"
            "2. The text at the start of the chunk may continue the open chapter: return it as a segment with chapter_index = the open chapter's index, title = \"\", and source_start = \"\".\n"
            "3. A heading may be OCR-distorted or wrapped across lines. Use its wording plus nearby content and TOC order to decide whether it starts a listed chapter; do not require an exact title match. A repeated running header or cross-reference is not by itself a new chapter. If uncertain, continue the open chapter rather than inventing a transition.\n"
            "4. When a new chapter starts, start a segment with its listed index and title. Include a short source_start quote when it is easy to identify; the quote is only a location hint. Do not repeat the title or a \"CHAPTER N\" label inside markdown (the app displays the stored title).\n"
            "5. Keep chapter indices in ascending order. If OCR hides a chapter transition, do not invent a split or title; keep the text with the best-fitting open chapter and let later review resolve any missing TOC entry.\n"
            "6. Use chapter_index = null for front matter before the first chapter or true back matter after the final chapter. If text between chapters cannot be assigned confidently, keep it with the open chapter instead of returning null. Preserve all text in source order.\n"
            "7. Preserve every source word and its original reading order. Fix only clear OCR errors and broken Ethiopic/Latin encoding; remove running headers, footers, and standalone page numbers. Do not paraphrase, reorder, summarize, translate, or add content.\n"
            "8. Format the faithful text as readable Markdown when the source supports it: use headings for actual headings; ordered or unordered lists for visibly enumerated or grouped items; blockquotes for clearly quoted passages; fenced code blocks for source code or commands; tables for content with a clear row-and-column structure; callouts only when the source explicitly marks NOTE, TIP, IMPORTANT, WARNING, or CAUTION; details blocks only for clearly supplementary material that should be collapsible; and strikethrough only when the source visibly has struck-through text. Keep all wording and items in source order. Do not infer these meanings or add labels that are absent from the source.\n"
            "9. Use formatting sparingly where OCR has lost layout or the source does not clearly support a Markdown structure; keep the text as paragraphs rather than guessing. Do not put essential chapter prose inside a collapsible details block. Preserve every image tag ![...](...) verbatim; never create new ones. Text may be Amharic; do not alter language or script.\n"
            "10. Return ONLY JSON matching the schema: {\"segments\": [{\"chapter_index\": integer|null, \"title\": string, \"source_start\": string, \"markdown\": string}]}.\n\n"
            f"Chunk {chunk_index + 1} of {total_chunks}\n"
            f"Open chapter index: {open_desc}\n"
            "Allowed TOC Chapter Window (in reading order):\n"
            + "\n".join(window_lines)
            + f"\n{retry_block}\n"
            f"Source Chunk:\n{chunk_md}"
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
