"""Map validated chapter segments to their source PDF pages."""

from __future__ import annotations

from dataclasses import dataclass
import difflib
import logging
import re
from typing import Optional, Sequence

from worker.chapters.chapter_response_validation import ValidatedSegment
from worker.toc_detector import TocEntry, normalize_for_match, title_matches_line


logger = logging.getLogger(__name__)

SOURCE_START_FUZZY_THRESHOLD = 0.78

_PAGE_MARKER_RE = re.compile(r"<!--\s*page\s+(\d+)\s*-->")


@dataclass(frozen=True)
class PageMappedSegment:
    """A validated segment with its best-effort PDF page boundaries."""

    segment: ValidatedSegment
    start_page: int
    end_page: int


def chunk_page_range(chunk_md: str) -> tuple[int, int]:
    """Return the first and last page represented by page markers in a chunk."""
    pages = [int(match.group(1)) for match in _PAGE_MARKER_RE.finditer(chunk_md or "")]
    return (min(pages), max(pages)) if pages else (1, 1)


def strip_page_markers(chunk_md: str) -> str:
    """Remove extraction-only page markers from source text retained for review."""
    return _PAGE_MARKER_RE.sub("", chunk_md or "")


def _locate_source_start_in_chunk(
    source_start: str,
    chunk_md: str,
    search_from: int = 0,
    threshold: float = SOURCE_START_FUZZY_THRESHOLD,
) -> Optional[int]:
    """Return raw char offset where normalized source_start matches the chunk."""
    target_norm = normalize_for_match(source_start)
    if not target_norm:
        return None

    region = chunk_md[search_from:]
    masked = _PAGE_MARKER_RE.sub(lambda match: " " * (match.end() - match.start()), region)
    tokens: list[tuple[int, str]] = []
    for match in re.finditer(r"\S+", masked):
        token_norm = normalize_for_match(match.group(0))
        if token_norm:
            for token in token_norm.split():
                tokens.append((search_from + match.start(), token))

    if not tokens:
        return None

    target_words = target_norm.split()
    word_count = len(target_words)
    joined_tokens = [token for _, token in tokens]

    for index in range(0, len(joined_tokens) - word_count + 1):
        if joined_tokens[index : index + word_count] == target_words:
            return tokens[index][0]

    best_score = 0.0
    best_pos: Optional[int] = None
    spans = sorted({max(1, word_count - 1), word_count, word_count + 1})
    for span in spans:
        if span > len(joined_tokens):
            continue
        for index in range(0, len(joined_tokens) - span + 1):
            candidate = " ".join(joined_tokens[index : index + span])
            matcher = difflib.SequenceMatcher(None, target_norm, candidate)
            if matcher.quick_ratio() < threshold:
                continue
            ratio = matcher.ratio()
            if ratio >= threshold and ratio > best_score:
                best_score = ratio
                best_pos = tokens[index][0]
                if ratio >= 0.98:
                    return best_pos

    return best_pos


def _page_at_offset(
    page_markers: list[tuple[int, int]], pos: int, fallback_page: int
) -> int:
    page = fallback_page
    for marker_pos, marker_page in page_markers:
        if marker_pos <= pos:
            page = marker_page
        else:
            break
    return page


def _end_page_before_next_boundary(
    chunk_md: str,
    page_markers: list[tuple[int, int]],
    next_start_pos: int,
    next_chapter_title: str,
    fallback_page: int,
) -> int:
    """Determine the final page containing prose before the next chapter starts."""
    marker_idx = -1
    for index, (marker_pos, _) in enumerate(page_markers):
        if marker_pos <= next_start_pos:
            marker_idx = index
        else:
            break
    if marker_idx <= 0:
        return fallback_page

    marker_pos, next_page = page_markers[marker_idx]
    prev_page = page_markers[marker_idx - 1][1]
    between = chunk_md[marker_pos:next_start_pos]
    lines_before = [
        line.strip()
        for line in between.splitlines()
        if line.strip() and not line.strip().startswith("<!--")
    ]
    non_heading = [
        line for line in lines_before if not title_matches_line(next_chapter_title, line)
    ]
    return next_page if non_heading else prev_page


def map_segments_to_pages(
    segments: Sequence[ValidatedSegment],
    *,
    chunk_md: str,
    seen_indices: set[int],
    window_entries: Sequence[TocEntry],
) -> list[PageMappedSegment]:
    """Attach best-effort page boundaries without changing the validated segments."""
    page_markers = [
        (match.start(), int(match.group(1)))
        for match in _PAGE_MARKER_RE.finditer(chunk_md)
    ]
    chunk_first_page, chunk_last_page = chunk_page_range(chunk_md)
    titles_by_index = {entry.index: entry.title for entry in window_entries}

    positions: list[Optional[int]] = []
    cursor = 0
    for segment in segments:
        if (
            segment.chapter_index is not None
            and segment.chapter_index not in seen_indices
            and segment.source_start
        ):
            pos = _locate_source_start_in_chunk(
                segment.source_start, chunk_md, search_from=cursor
            )
            if pos is None:
                pos = _locate_source_start_in_chunk(
                    segment.source_start, chunk_md, search_from=0
                )
            if pos is None:
                logger.warning(
                    "Could not locate chapter %d source_start; using page %d "
                    "as the start-page fallback.",
                    segment.chapter_index,
                    chunk_first_page,
                )
            else:
                cursor = pos
            positions.append(pos)
        else:
            positions.append(None)

    mapped: list[PageMappedSegment] = []
    for index, segment in enumerate(segments):
        next_info: Optional[tuple[int, int]] = None
        for next_index in range(index + 1, len(segments)):
            next_pos = positions[next_index]
            next_chapter_index = segments[next_index].chapter_index
            if next_pos is not None and next_chapter_index is not None:
                next_info = (next_pos, next_chapter_index)
                break

        if next_info is not None:
            next_pos, next_chapter_index = next_info
            end_page = _end_page_before_next_boundary(
                chunk_md=chunk_md,
                page_markers=page_markers,
                next_start_pos=next_pos,
                next_chapter_title=titles_by_index[next_chapter_index],
                fallback_page=chunk_first_page,
            )
        else:
            end_page = chunk_last_page

        start_pos = positions[index]
        start_page = (
            _page_at_offset(page_markers, start_pos, chunk_first_page)
            if start_pos is not None
            else chunk_first_page
        )
        mapped.append(
            PageMappedSegment(
                segment=segment,
                start_page=start_page,
                end_page=end_page,
            )
        )

    return mapped
