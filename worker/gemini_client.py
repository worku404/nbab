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
            "source_pdf_page": {"type": "INTEGER"},
            "source_text": {"type": "STRING"},
        },
        "required": ["label", "title", "page", "source_pdf_page", "source_text"],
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


@dataclass(frozen=True)
class GeminiConfig:
    """Validated Gemini API configuration."""

    api_keys: tuple[str, ...]
    model: str = DEFAULT_GEMINI_MODEL
    api_base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    timeout_seconds: int = 45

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

        return cls(api_keys=tuple(keys), model=model)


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

    @property
    def model(self) -> str:
        return self._config.model

    def generate_text(
        self,
        prompt: str,
        temperature: float = 0.2,
        response_schema: Optional[dict] = None,
    ) -> str:
        """Send a prompt to Gemini, rotating keys and backing off on 429/5xx."""
        if not prompt or not prompt.strip():
            raise ValueError("Prompt must not be empty.")

        max_rounds = len(self._backoff_seconds) + 1
        last_error: Optional[Exception] = None

        for round_idx in range(max_rounds):
            for _ in range(self._pool.size):
                api_key = self._pool.next_key()
                try:
                    return self._call_api(
                        api_key,
                        prompt,
                        temperature=temperature,
                        response_schema=response_schema,
                    )
                except GeminiRateLimitError as exc:
                    last_error = exc
                    continue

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
            candidates = data["candidates"]
            parts = candidates[0]["content"]["parts"]
            text = "".join(part.get("text", "") for part in parts).strip()
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise GeminiError("Unexpected Gemini API response structure.") from exc

        if not text:
            raise GeminiError("Gemini API returned an empty response.")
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
        raw = self.generate_text(prompt, temperature=0.1)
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
            "You are reading OCR text from the PDF page or pages identified as the book's printed table of contents.\n"
            "Extract only chapter entries that belong to the contents list under its contents heading.\n"
            "Rules:\n"
            "1. Return ONLY a JSON array of objects with label, title, page, source_pdf_page, and source_text.\n"
            "2. Read only contents rows. A later supplied page is part of the contents only while the list continues; stop at ordinary chapter body text.\n"
            "3. Preserve the original language and script. Correct OCR noise in label/title only when the intended printed text is clear from this contents page; never invent missing titles.\n"
            "4. Put structural prefixes like 'Chapter 1', 'CHAPTER I', 'Lesson 2', or 'ምዕራፍ አንድ' into 'label' and the descriptive chapter title into 'title'. If there is no descriptive title, copy the label into 'title'.\n"
            "5. 'page' is the printed chapter page number, not the physical PDF page number. Use null if no printed page is legible.\n"
            "6. Copy 'source_pdf_page' from the nearest <!-- page N --> marker containing the row.\n"
            "7. 'source_text' must quote the exact OCR span from the supplied page that supports this entry.\n"
            "8. Return entries in printed reading order. Exclude the contents heading, front matter, and non-chapter text.\n"
            "9. If no chapter rows are present on the supplied contents pages, return an empty array [].\n\n"
            f"Selected TOC page OCR:\n{toc_pages_md}"
        )
        raw = self.generate_text(
            prompt,
            temperature=0.0,
            response_schema=_TOC_EXTRACTION_SCHEMA,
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
    ) -> dict:
        """Clean one chunk and emit ordered TOC-anchored segments JSON."""
        window_lines: list[str] = []
        window_summary: list[tuple[int, str, Optional[int]]] = []
        for entry in window_entries:
            window_summary.append((entry.index, entry.title, entry.page_hint))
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
            "1. Only the titles in the numbered list start chapters. Every other heading, quote or all-caps line is normal text inside the current chapter. Use ### for subsection headings inside markdown.\n"
            "2. The text at the start of the chunk may continue the open chapter: return it as a segment with chapter_index = the open chapter's index, title = \"\", and source_start = \"\".\n"
            "3. A listed title counts as a chapter start ONLY if it appears on its own line (not mid-sentence) AND is followed by new body text. If the same title appears again later (running header, cross-reference, TOC-like list), treat it as normal text, not a new chapter.\n"
            "4. When a new chapter starts, start a new segment with that chapter's index, copy the title exactly as listed into \"title\", and copy the first 8-12 words of the chapter's body text verbatim from the raw chunk into \"source_start\". Do not repeat the title or a \"CHAPTER N\" label inside markdown (the app displays the stored title).\n"
            "5. Indices must be ascending and contiguous within a response (k, k+1, k+2...). Never skip a listed chapter.\n"
            "6. Use chapter_index = null for text that belongs to no listed chapter: front matter before the first listed chapter (title page, copyright, dedication, foreword, preface, contents) and trailing back matter after the last chapter (Also by..., copyright, publisher addresses, about the author). Still return that text in markdown so coverage can be verified; the code discards it.\n"
            "7. Clean only: fix OCR typos and broken Ethiopic/Latin encoding, unwrap broken lines into paragraphs, remove running headers/footers and standalone page numbers. NEVER invent, summarize, translate or add text. Preserve every image tag ![...](...) verbatim; never create new ones. Text may be Amharic; do not alter language or script.\n"
            "8. Return ONLY JSON matching the schema: {\"segments\": [{\"chapter_index\": integer|null, \"title\": string, \"source_start\": string, \"markdown\": string}]}.\n\n"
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
            "PDF Gemini input chunk=%d/%d pages=%s chars=%d open_index=%s window=%s",
            chunk_index + 1,
            total_chunks,
            page_range,
            len(chunk_md),
            open_index,
            json.dumps(window_summary, ensure_ascii=False),
        )
        logger.info(
            "PDF Gemini full prompt BEGIN chunk=%d/%d\n%s\nPDF Gemini full prompt END chunk=%d/%d",
            chunk_index + 1,
            total_chunks,
            prompt,
            chunk_index + 1,
            total_chunks,
        )
        raw = self.generate_text(
            prompt,
            temperature=temperature,
            response_schema=_STRUCTURED_CHUNK_SCHEMA,
        )
        logger.info(
            "PDF Gemini raw response BEGIN chunk=%d/%d\n%s\nPDF Gemini raw response END chunk=%d/%d",
            chunk_index + 1,
            total_chunks,
            raw,
            chunk_index + 1,
            total_chunks,
        )
        cleaned = _strip_json_fences(raw)
        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise GeminiMalformedResponseError(f"Gemini returned invalid structured chunk JSON: {exc}") from exc

        if not isinstance(parsed, dict) or not isinstance(parsed.get("segments"), list):
            raise GeminiMalformedResponseError("Gemini structured response missing 'segments' list.")

        segment_summary = [
            (
                item.get("chapter_index") if isinstance(item, dict) else None,
                item.get("title") if isinstance(item, dict) else None,
                len(item["markdown"]) if isinstance(item, dict) and isinstance(item.get("markdown"), str) else None,
                item.get("source_start") if isinstance(item, dict) else None,
            )
            for item in parsed["segments"]
        ]
        logger.info(
            "PDF Gemini output chunk=%d/%d segments=%s",
            chunk_index + 1,
            total_chunks,
            json.dumps(segment_summary, ensure_ascii=False),
        )
        return parsed


def _strip_json_fences(raw: str) -> str:
    text = raw.strip()
    match = re.match(r"^```(?:json)?\s*\n(.*?)\n```$", text, re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return text
