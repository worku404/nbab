"""Normalize and validate provider responses for sequential chapter cleanup."""

from __future__ import annotations

from dataclasses import dataclass, replace
import logging
import re
from typing import Any, Optional, Sequence

from app.services.pdf_jobs import ProcessingMode
from worker.chapters.chapter_errors import ChunkValidationError, EmptyCleanedChunkError
from worker.toc_detector import (
    TocEntry,
    contains_ethiopic,
    normalize_for_match,
    title_matches_line,
)


logger = logging.getLogger(__name__)

COVERAGE_MIN_DIGITAL = 0.78
COVERAGE_MAX_DIGITAL = 1.12
COVERAGE_MIN_LENIENT = 0.65
COVERAGE_MAX_LENIENT = 1.18

_PAGE_MARKER_RE = re.compile(r"<!--\s*page\s+(\d+)\s*-->")
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_IMAGE_TAG_RE = re.compile(r"!\[[^\]]*\]\([^)]+\)")


@dataclass(frozen=True)
class ValidatedSegment:
    """A type-checked segment bounded to the active TOC window."""

    chapter_index: Optional[int]
    title: str
    source_start: str
    markdown: str


def _strip_markers_and_images(text: str) -> str:
    without_comments = _HTML_COMMENT_RE.sub(" ", text or "")
    return _IMAGE_TAG_RE.sub(" ", without_comments)


def _count_non_whitespace(text: str) -> int:
    return len(re.sub(r"\s+", "", text))


def has_meaningful_content(chunk_md: str) -> bool:
    """Return True if a chunk has readable text or valid image tags worth formatting."""
    if _IMAGE_TAG_RE.search(chunk_md or ""):
        return True
    return _count_non_whitespace(_strip_markers_and_images(chunk_md)) >= 5


def structured_segment_indices(
    segments: Sequence[ValidatedSegment],
) -> list[int]:
    """Return each non-null chapter index once per adjacent run of validated segments."""
    indices: list[int] = []
    for segment in segments:
        chapter_index = segment.chapter_index
        if chapter_index is not None and segment.markdown.strip():
            if not indices or indices[-1] != chapter_index:
                indices.append(chapter_index)
    return indices


def _restore_dropped_images(
    chunk_md: str,
    segments: list[ValidatedSegment],
    text_only_scanned_pdf: bool,
) -> list[ValidatedSegment]:
    """Ensure valid image tags from native/mixed PDFs are never silently deleted by the formatter."""
    if text_only_scanned_pdf or not segments:
        return segments
    input_tags = _IMAGE_TAG_RE.findall(chunk_md or "")
    if not input_tags:
        return segments
    output_all = "\n".join(segment.markdown for segment in segments)
    missing = [tag for tag in input_tags if tag not in output_all]
    if not missing:
        return segments

    logger.warning(
        "Formatter dropped %d valid image tag(s); re-attaching to chunk output.",
        len(missing),
    )
    last = segments[-1]
    repaired = replace(
        last,
        markdown=(last.markdown + "\n\n" + "\n\n".join(missing)).strip(),
    )
    return segments[:-1] + [repaired]


def validate_chunk_response(
    result: Any,
    chunk_md: str,
    open_index: Optional[int],
    window_entries: Sequence[TocEntry],
    all_toc_entries: Sequence[TocEntry],
    seen_indices: set[int],
    is_scanned: bool = False,
    text_only_scanned_pdf: bool = False,
    translate_to_amharic: bool = False,
    processing_mode: str = ProcessingMode.STANDARD,
) -> list[ValidatedSegment]:
    """Validate response shape and chapter assignments; coverage remains advisory."""
    if not isinstance(result, dict):
        raise ChunkValidationError("Structured chunk result must be a JSON object.")

    raw_segments = result.get("segments")
    if not isinstance(raw_segments, list):
        raise ChunkValidationError("Structured chunk must contain a 'segments' list.")

    input_chars = _count_non_whitespace(_strip_markers_and_images(chunk_md))
    if not raw_segments:
        if input_chars < 15:
            return []
        if open_index is None:
            readable_lines = _IMAGE_TAG_RE.sub(
                " ", _HTML_COMMENT_RE.sub(" ", chunk_md)
            ).splitlines()
            has_chapter_heading = any(
                normalize_for_match(entry.title)
                in normalize_for_match(line.lstrip("# ").strip())
                or title_matches_line(entry.title, line.lstrip("# ").strip())
                for line in readable_lines
                if line.strip()
                for entry in window_entries
                if normalize_for_match(entry.title)
            )
            if not has_chapter_heading:
                first_page_hint = next(
                    (
                        entry.page_hint
                        for entry in all_toc_entries
                        if entry.page_hint is not None
                    ),
                    None,
                )
                source_pages = [
                    int(marker.group(1))
                    for marker in _PAGE_MARKER_RE.finditer(chunk_md)
                ]
                if (
                    first_page_hint is not None
                    and source_pages
                    and max(source_pages) < first_page_hint
                ):
                    return []
        raise EmptyCleanedChunkError(
            "Formatter must return non-empty 'segments' for readable chapter text."
        )

    last_toc_index = all_toc_entries[-1].index
    window_set = {entry.index for entry in window_entries}

    prev_non_null: Optional[int] = open_index
    has_reached_last_chapter = last_toc_index in seen_indices
    kept: list[ValidatedSegment] = []
    dropped_null_chars = 0

    for idx, item in enumerate(raw_segments):
        if not isinstance(item, dict):
            raise ChunkValidationError(f"segments[{idx}] must be an object.")
        chapter_index = item.get("chapter_index")
        if chapter_index is not None and (
            isinstance(chapter_index, bool) or not isinstance(chapter_index, int)
        ):
            raise ChunkValidationError(
                f"segments[{idx}].chapter_index must be integer or null."
            )
        title = item.get("title")
        source_start = item.get("source_start")
        markdown = item.get("markdown")
        if (
            not isinstance(title, str)
            or not isinstance(source_start, str)
            or not isinstance(markdown, str)
        ):
            raise ChunkValidationError(
                f"segments[{idx}] fields title, source_start, and markdown must be strings."
            )
        markdown = markdown.strip()

        if chapter_index is None:
            if prev_non_null is None:
                dropped_null_chars += _count_non_whitespace(
                    _strip_markers_and_images(markdown)
                )
                continue
            if has_reached_last_chapter:
                dropped_null_chars += _count_non_whitespace(
                    _strip_markers_and_images(markdown)
                )
                continue
            if not markdown:
                continue
            logger.warning(
                "Unassigned mid-book text attached to open chapter_index=%d",
                prev_non_null,
            )
            chapter_index = prev_non_null
            title = ""
            source_start = ""

        if not markdown:
            continue

        if chapter_index not in window_set:
            raise ChunkValidationError(
                f"chapter_index={chapter_index} is outside allowed window "
                f"{sorted(window_set)}."
            )
        if prev_non_null is not None and chapter_index < prev_non_null:
            raise ChunkValidationError(
                f"Non-ascending chapter_index {chapter_index} after {prev_non_null}."
            )
        prev_non_null = chapter_index
        if chapter_index == last_toc_index:
            has_reached_last_chapter = True
        kept.append(
            ValidatedSegment(
                chapter_index=chapter_index,
                title=title.strip(),
                source_start=source_start.strip(),
                markdown=markdown,
            )
        )

    kept = _restore_dropped_images(
        chunk_md, kept, text_only_scanned_pdf=text_only_scanned_pdf
    )

    if not kept:
        if (
            open_index is None
            or has_reached_last_chapter
            or dropped_null_chars > 0
            or input_chars < 15
        ):
            logger.info(
                "Chunk contained only droppable front/back matter or blank text "
                "(dropped_chars=%d).",
                dropped_null_chars,
            )
            return []
        raise EmptyCleanedChunkError(
            "Formatter returned no readable text for a chapter chunk containing source text."
        )

    output_md_all = "\n\n".join(segment.markdown for segment in kept)
    output_chars = (
        _count_non_whitespace(_strip_markers_and_images(output_md_all))
        + dropped_null_chars
    )
    if (
        input_chars >= 20
        and not translate_to_amharic
        and ProcessingMode.validate(processing_mode) != ProcessingMode.SUMMARIZE
    ):
        lenient = is_scanned or contains_ethiopic(chunk_md)
        cov_min = COVERAGE_MIN_LENIENT if lenient else COVERAGE_MIN_DIGITAL
        cov_max = COVERAGE_MAX_LENIENT if lenient else COVERAGE_MAX_DIGITAL
        ratio = output_chars / input_chars
        if ratio < cov_min or ratio > cov_max:
            logger.warning(
                "Formatter chunk text coverage outside advisory range: "
                "ratio=%.2f expected=[%.2f, %.2f] input_chars=%d output_chars=%d",
                ratio,
                cov_min,
                cov_max,
                input_chars,
                output_chars,
            )

    return kept
