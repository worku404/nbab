"""Single source of truth for plain-text chapter segment envelopes."""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Any, Optional, Sequence

from worker.providers.json_utils import safe_log_text

if TYPE_CHECKING:
    from worker.toc_detector import TocEntry


logger = logging.getLogger(__name__)

SEGMENT_END_MARKER = "<<<END_SEGMENT>>>"
SOURCE_START_OPEN = "<<<SOURCE_START>>>"
SOURCE_START_CLOSE = "<<<END_SOURCE_START>>>"
TITLE_AM_OPEN = "<<<TITLE_AM>>>"
TITLE_AM_CLOSE = "<<<END_TITLE_AM>>>"

_SEGMENT_MARKER_RE = re.compile(
    r"^[ \t]*<<<SEGMENT chapter_index=(null|-?\d+)>>>[ \t]*$",
    re.MULTILINE,
)
_SEGMENT_END_MARKER_RE = re.compile(
    rf"^[ \t]*{re.escape(SEGMENT_END_MARKER)}[ \t]*$",
    re.MULTILINE,
)
_SOURCE_START_MARKER_RE = re.compile(
    rf"^{re.escape(SOURCE_START_OPEN)}([^\r\n]*?){re.escape(SOURCE_START_CLOSE)}[ \t]*(?:\r?\n|$)"
)
_TITLE_AM_HEADER_RE = re.compile(
    rf"^{re.escape(TITLE_AM_OPEN)}([^\r\n]*?){re.escape(TITLE_AM_CLOSE)}[ \t]*(?:\r?\n|$)"
)
_DIAGNOSTIC_EXCERPT_CHARS = 200


def format_segment_open_marker(chapter_index: int | None) -> str:
    """Format the exact segment opening marker expected by the parser."""
    token = "null" if chapter_index is None else str(chapter_index)
    return f"<<<SEGMENT chapter_index={token}>>>"


def segment_format_instruction() -> str:
    """Build prompt format rule 8 directly from the parser's marker constants."""
    sample_open = format_segment_open_marker(1)
    null_open = format_segment_open_marker(None)
    return (
        "8. Return ONLY plain Markdown segment envelopes, with no JSON, code fences, or commentary. "
        "Do NOT put quotes around chapter_index. For each segment use exactly:\n"
        f"{sample_open}\n"
        f"{SOURCE_START_OPEN}short exact source quote{SOURCE_START_CLOSE}\n"
        f"Markdown body\n{SEGMENT_END_MARKER}\n"
        f"Omit the {SOURCE_START_OPEN}...{SOURCE_START_CLOSE} line for a continuation of the open chapter "
        f"and for {null_open}. Use {null_open} for droppable matter. Emit one complete envelope per segment, "
        f"including an empty {null_open} segment when the chunk is entirely droppable."
    )


def _diagnostic_excerpt(raw: str) -> str:
    if not raw:
        return "<empty>"
    if len(raw) <= _DIAGNOSTIC_EXCERPT_CHARS * 2:
        return safe_log_text(raw, _DIAGNOSTIC_EXCERPT_CHARS * 2)
    head = safe_log_text(raw[:_DIAGNOSTIC_EXCERPT_CHARS], _DIAGNOSTIC_EXCERPT_CHARS)
    tail = safe_log_text(raw[-_DIAGNOSTIC_EXCERPT_CHARS:], _DIAGNOSTIC_EXCERPT_CHARS)
    return f"{head} ... {tail}"


def parse_marked_segments(
    raw: str,
    window_entries: Sequence["TocEntry"],
    open_index: Optional[int],
    *,
    error_cls: type[Exception],
    provider_name: str = "Groq",
) -> dict[str, Any]:
    """Parse plain-text segment envelopes without JSON-encoding book text."""
    markers = list(_SEGMENT_MARKER_RE.finditer(raw))
    if not markers:
        logger.warning(
            "%s segment response missing markers: chars=%d excerpt=%r",
            provider_name,
            len(raw),
            _diagnostic_excerpt(raw),
        )
        raise error_cls(
            f"{provider_name} structured chunk response is missing segment markers."
        )
    if raw[: markers[0].start()].strip():
        logger.warning(
            "%s segment response had preamble before first marker: chars=%d excerpt=%r",
            provider_name,
            len(raw),
            _diagnostic_excerpt(raw),
        )
        raise error_cls(
            f"{provider_name} structured chunk response contains text before its first segment marker."
        )

    titles = {entry.index: entry.title for entry in window_entries}
    segments: list[dict[str, Any]] = []
    for marker_index, marker in enumerate(markers):
        next_start = (
            markers[marker_index + 1].start()
            if marker_index + 1 < len(markers)
            else len(raw)
        )
        end_markers = list(_SEGMENT_END_MARKER_RE.finditer(raw, marker.end(), next_start))
        if not end_markers:
            logger.warning(
                "%s segment response has unterminated segment: chars=%d excerpt=%r",
                provider_name,
                len(raw),
                _diagnostic_excerpt(raw[marker.start() : next_start]),
            )
            raise error_cls(
                f"{provider_name} structured chunk response has an unterminated segment."
            )
        end_marker = end_markers[0]
        if raw[end_marker.end() : next_start].strip():
            raise error_cls(
                f"{provider_name} structured chunk response contains text outside a segment."
            )

        body = raw[marker.end() : end_marker.start()].lstrip("\r\n")
        raw_index = marker.group(1)
        chapter_index = None if raw_index == "null" else int(raw_index)
        source_start = ""
        source_marker_present = SOURCE_START_OPEN in body
        if source_marker_present:
            leading = body.lstrip()
            source_match = _SOURCE_START_MARKER_RE.match(leading)
            if source_match is None:
                raise error_cls(
                    f"{provider_name} structured chunk response has a malformed source-start marker."
                )
            source_start = source_match.group(1).strip()
            body = leading[source_match.end() :]
        elif SOURCE_START_CLOSE in body:
            raise error_cls(
                f"{provider_name} structured chunk response has a malformed source-start marker."
            )

        if chapter_index is None and source_marker_present:
            raise error_cls("A null chapter segment cannot contain a source-start quote.")
        if chapter_index is not None and chapter_index != open_index and not source_start:
            raise error_cls("A new chapter segment is missing its source-start quote.")

        segments.append(
            {
                "chapter_index": chapter_index,
                "title": titles.get(chapter_index, "") if chapter_index is not None else "",
                "source_start": source_start,
                "markdown": body.strip(),
            }
        )

    return {"segments": segments}


def translation_part_format_instruction() -> str:
    """Build the plain-text Amharic translation output format rule from marker constants."""
    return (
        "መልስህን ያለ JSON፣ ያለ ኮድ አጥር እና ያለ ተጨማሪ አስተያየት በቀጥታ በሚከተለው ቅርጽ ብቻ መልስ፡\n"
        f"{TITLE_AM_OPEN}የተተረጎመ የአማርኛ ርዕስ{TITLE_AM_CLOSE}\n"
        "የተተረጎመው የአማርኛ ዋና ጽሑፍ (Markdown)"
    )


def parse_translated_chapter_part(
    raw: str,
    *,
    error_cls: type[Exception],
    provider_name: str = "Gemini",
) -> dict[str, str]:
    """Parse a plain-text translated chapter part with a single title header line."""
    leading = raw.lstrip()
    match = _TITLE_AM_HEADER_RE.match(leading)
    if match is None:
        logger.warning(
            "%s translation response missing title header: chars=%d excerpt=%r",
            provider_name,
            len(raw),
            _diagnostic_excerpt(raw),
        )
        raise error_cls(
            f"{provider_name} translation response is missing the {TITLE_AM_OPEN}...{TITLE_AM_CLOSE} title header."
        )
    title_am = match.group(1).strip()
    if not title_am:
        raise error_cls(
            f"{provider_name} translation response returned an empty Amharic chapter title."
        )
    translation = leading[match.end() :].strip()
    if not translation:
        raise error_cls(
            f"{provider_name} translation response returned empty Amharic text."
        )
    return {
        "title_am": title_am,
        "translation": translation,
    }
