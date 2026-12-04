"""Gemini API client with multi-key rotation for PDF cleaning and structuring."""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
import os
import re
import threading
import time
from typing import Callable, Mapping, Optional
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


DEFAULT_GEMINI_MODEL = "gemini-3.1-flash-lite"
logger = logging.getLogger(__name__)

_STRUCTURED_CHUNK_SCHEMA: dict = {
    "type": "OBJECT",
    "properties": {
        "closed_chapters": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "title": {"type": "STRING"},
                    "start_page": {"type": "INTEGER"},
                    "end_page": {"type": "INTEGER"},
                    "markdown": {"type": "STRING"},
                },
                "required": ["title", "start_page", "end_page", "markdown"],
            },
        },
        "open_chapter_tail": {
            "type": "OBJECT",
            "properties": {
                "title": {"type": "STRING"},
                "last_page_processed": {"type": "INTEGER"},
                "markdown": {"type": "STRING"},
            },
            "required": ["title", "last_page_processed", "markdown"],
        },
    },
    "required": ["closed_chapters"],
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

    def process_structured_chunk(
        self,
        chunk_md: str,
        previous_tail_title: Optional[str],
        chunk_index: int,
        total_chunks: int,
    ) -> dict:
        """Clean one chunk and return `{closed_chapters, open_chapter_tail?}` JSON."""
        prev_line = (
            f"Previous unfinished chapter title: {previous_tail_title}\n"
            if previous_tail_title
            else "Previous unfinished chapter title: (none - this is a fresh start)\n"
        )
        is_final_chunk = (chunk_index + 1) >= total_chunks
        prompt = (
            "You are organizing and cleaning one sequential PDF chunk into clean chapters for a reading app.\n"
            "Strict editing rules:\n"
            "1. Fix OCR typos, broken Ethiopic/Latin encoding, split words, and unwrap broken single-line OCR wraps into clean paragraphs.\n"
            "2. Remove repeated book/author running headers, footers, and standalone page numbers.\n"
            "3. NEVER invent, summarize, or add any new text. Keep all real author content intact.\n"
            "4. Preserve EVERY image tag ![...](...) that exists in the supplied chunk verbatim. NEVER invent placeholder images.\n"
            "5. Detect ONLY true chapter / major topic boundaries present in this chunk; never split subheadings, quotes, or running headers into separate chapters.\n"
            "6. Continuation rules:\n"
            "   - If `Previous unfinished chapter title` is set and this chunk begins with leftover text continuing that chapter before any new chapter begins, either:\n"
            "     (a) close that continued chapter as the FIRST entry of `closed_chapters` using that exact previous title when a new chapter boundary appears after it, OR\n"
            "     (b) if the entire chunk stays inside that same chapter with no new chapter boundary, return `closed_chapters: []` and put this chunk's cleaned text in `open_chapter_tail` using that exact previous title.\n"
            "   - If this chunk immediately starts with a brand new chapter boundary, put any finished chapters in `closed_chapters`.\n"
            f"   - {'This is the FINAL chunk of the book: close every chapter cleanly into `closed_chapters` and omit `open_chapter_tail`.' if is_final_chunk else 'Put any trailing unfinished chapter that continues past the end of this chunk into `open_chapter_tail` (omit `open_chapter_tail` if no unfinished text remains).'}\n"
            "7. Each chapter's `markdown` should use `###` for subsections inside the chapter.\n"
            "8. Return ONLY JSON matching the schema (`closed_chapters` and optional `open_chapter_tail`). Do NOT add `continue`, `warnings`, `confidence`, or top-level `last_page_processed`.\n\n"
            f"Chunk {chunk_index + 1} of {total_chunks}\n"
            f"{prev_line}"
            f"Source Chunk:\n{chunk_md}"
        )
        pages = [int(page) for page in re.findall(r"<!--\s*page\s+(\d+)\s*-->", chunk_md)]
        page_range = f"{min(pages)}-{max(pages)}" if pages else "not present"
        logger.info(
            "PDF Gemini input chunk=%d/%d pages=%s chars=%d previous_tail_title_present=%s",
            chunk_index + 1,
            total_chunks,
            page_range,
            len(chunk_md),
            bool(previous_tail_title),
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
            temperature=0.1,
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
            raise GeminiError(f"Gemini returned invalid structured chunk JSON: {exc}") from exc

        if not isinstance(parsed, dict) or not isinstance(parsed.get("closed_chapters"), list):
            raise GeminiError("Gemini structured response missing closed_chapters list.")
        closed_summary = [
            {
                "title_chars": len(item.get("title", "")) if isinstance(item.get("title"), str) else None,
                "start_page": item.get("start_page"),
                "end_page": item.get("end_page"),
                "markdown_chars": len(item["markdown"]) if isinstance(item.get("markdown"), str) else None,
            }
            for item in parsed["closed_chapters"]
            if isinstance(item, dict)
        ]
        tail = parsed.get("open_chapter_tail")
        tail_summary = None
        if isinstance(tail, dict):
            tail_summary = {
                "title_chars": len(tail.get("title", "")) if isinstance(tail.get("title"), str) else None,
                "last_page_processed": tail.get("last_page_processed"),
                "markdown_chars": len(tail["markdown"]) if isinstance(tail.get("markdown"), str) else None,
            }
        logger.info(
            "PDF Gemini output chunk=%d/%d closed=%s tail=%s",
            chunk_index + 1,
            total_chunks,
            json.dumps(closed_summary, ensure_ascii=False),
            json.dumps(tail_summary, ensure_ascii=False),
        )
        return parsed


def _strip_json_fences(raw: str) -> str:
    text = raw.strip()
    match = re.match(r"^```(?:json)?\s*\n(.*?)\n```$", text, re.DOTALL | re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return text
