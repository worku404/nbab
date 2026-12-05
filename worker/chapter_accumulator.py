"""Index-based TOC chapter accumulator and structural chunk response checks."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
import difflib
import logging
import re
from typing import Any, Optional, Sequence

from worker.gemini_client import DEFAULT_LOOKAHEAD
from worker.toc_detector import (
    TocEntry,
    contains_ethiopic,
    normalize_for_match,
    title_matches_line,
)


logger = logging.getLogger(__name__)

# Named validation and join thresholds.
COVERAGE_MIN_DIGITAL = 0.80
COVERAGE_MAX_DIGITAL = 1.10
COVERAGE_MIN_LENIENT = 0.70
COVERAGE_MAX_LENIENT = 1.15
SOURCE_START_FUZZY_THRESHOLD = 0.80
PAGE_HINT_WARN_DISTANCE = 10
VALIDATION_RETRY_TEMPERATURE = 0.0

_PAGE_MARKER_RE = re.compile(r"<!--\s*page\s+(\d+)\s*-->")
_IMAGE_TAG_RE = re.compile(r"!\[[^\]]*\]\([^)]+\)")
_BLOCK_START_RE = re.compile(r"^(?:#|>|!\[|[-*]|\d+\.)")
_TERMINAL_PUNCT_RE = re.compile(r"(?:[.!?:;።፧፤፥]|፡፡|\.\.\.|…|[)\"'\]\}”’»])$")


class ChapterAssemblyError(RuntimeError):
    """Raised when structured chunk assembly fails."""


class ChunkValidationError(ChapterAssemblyError):
    """Raised when one Gemini chunk response violates validation rules."""


class EmptyCleanedChunkError(ChunkValidationError):
    """Raised when Gemini returns no readable text for a chunk containing text."""


@dataclass(frozen=True)
class ClosedChapter:
    """A finalized chapter ready for persistence and frontend preview."""

    title: str
    start_page: int
    end_page: int
    markdown: str
    review_note: str = ""


@dataclass(frozen=True)
class ValidatedSegment:
    """A type-checked, bounded segment parsed from a Gemini chunk response."""

    chapter_index: Optional[int]
    title: str
    source_start: str
    markdown: str


def _strip_markers_and_images(text: str) -> str:
    without_markers = _PAGE_MARKER_RE.sub(" ", text or "")
    return _IMAGE_TAG_RE.sub(" ", without_markers)


def _count_non_whitespace(text: str) -> int:
    return len(re.sub(r"\s+", "", text))


def smart_join_parts(prev: str, nxt: str) -> str:
    """Join two markdown parts across a chunk boundary for Latin or Ethiopic prose."""
    left = (prev or "").rstrip()
    right = (nxt or "").lstrip()
    if not left:
        return right
    if not right:
        return left

    if _TERMINAL_PUNCT_RE.search(left) or _BLOCK_START_RE.match(right):
        return f"{left}\n\n{right}"
    return f"{left} {right}"


def _locate_source_start_in_chunk(
    source_start: str,
    chunk_md: str,
    search_from: int = 0,
    threshold: float = SOURCE_START_FUZZY_THRESHOLD,
) -> Optional[int]:
    """Return raw char offset in `chunk_md` where normalized `source_start` matches (>= threshold)."""
    target_norm = normalize_for_match(source_start)
    if not target_norm:
        return None

    # Build normalized token stream with raw character start offsets in `chunk_md`.
    region = chunk_md[search_from:]
    # Mask page markers with spaces of equal length to preserve exact raw character offsets.
    masked = _PAGE_MARKER_RE.sub(lambda m: " " * (m.end() - m.start()), region)
    tokens: list[tuple[int, str]] = []
    for m in re.finditer(r"\S+", masked):
        tok_norm = normalize_for_match(m.group(0))
        if tok_norm:
            for sub in tok_norm.split():
                tokens.append((search_from + m.start(), sub))

    if not tokens:
        return None

    target_words = target_norm.split()
    w = len(target_words)
    joined_tokens = [t[1] for t in tokens]

    # Exact contiguous token sequence fast path.
    for i in range(0, len(joined_tokens) - w + 1):
        if joined_tokens[i : i + w] == target_words:
            return tokens[i][0]

    # Fuzzy sliding window (handle OCR split/merged tokens with [w-1, w, w+1] spans).
    best_score = 0.0
    best_pos: Optional[int] = None
    spans = sorted({max(1, w - 1), w, w + 1})
    for span in spans:
        if span > len(joined_tokens):
            continue
        for i in range(0, len(joined_tokens) - span + 1):
            candidate = " ".join(joined_tokens[i : i + span])
            sm = difflib.SequenceMatcher(None, target_norm, candidate)
            if sm.quick_ratio() < threshold:
                continue
            ratio = sm.ratio()
            if ratio >= threshold and ratio > best_score:
                best_score = ratio
                best_pos = tokens[i][0]
                if ratio >= 0.98:
                    return best_pos

    return best_pos


def validate_chunk_response(
    result: dict[str, Any],
    chunk_md: str,
    open_index: Optional[int],
    window_entries: Sequence[TocEntry],
    all_toc_entries: Sequence[TocEntry],
    seen_indices: set[int],
    is_scanned: bool = False,
) -> list[ValidatedSegment]:
    """Check response structure and index order; report text coverage as a warning."""
    if not isinstance(result, dict):
        raise ChunkValidationError("Structured chunk result must be a JSON object.")

    raw_segments = result.get("segments")
    if not isinstance(raw_segments, list) or not raw_segments:
        raise ChunkValidationError("Structured chunk must contain a non-empty 'segments' list.")

    parsed: list[ValidatedSegment] = []
    for idx, item in enumerate(raw_segments):
        if not isinstance(item, dict):
            raise ChunkValidationError(f"segments[{idx}] must be an object.")
        ch_idx = item.get("chapter_index")
        if ch_idx is not None and (isinstance(ch_idx, bool) or not isinstance(ch_idx, int)):
            raise ChunkValidationError(f"segments[{idx}].chapter_index must be integer or null.")
        title = item.get("title")
        source_start = item.get("source_start")
        markdown = item.get("markdown")
        if not isinstance(title, str) or not isinstance(source_start, str) or not isinstance(markdown, str):
            raise ChunkValidationError(f"segments[{idx}] fields title, source_start, and markdown must be strings.")
        if not markdown.strip():
            raise ChunkValidationError(f"segments[{idx}].markdown must not be empty.")
        parsed.append(
            ValidatedSegment(
                chapter_index=ch_idx,
                title=title.strip(),
                source_start=source_start.strip(),
                markdown=markdown.strip(),
            )
        )

    first_toc_index = all_toc_entries[0].index
    last_toc_index = all_toc_entries[-1].index
    window_set = {entry.index for entry in window_entries}

    prev_non_null: Optional[int] = open_index
    has_reached_last_chapter = last_toc_index in seen_indices
    normalized: list[ValidatedSegment] = []

    for seg in parsed:
        if seg.chapter_index is None:
            if prev_non_null is not None and not has_reached_last_chapter:
                logger.warning(
                    "Unassigned text between chapters kept with the open chapter: chapter_index=%d",
                    prev_non_null,
                )
                seg = ValidatedSegment(prev_non_null, "", "", seg.markdown)
            elif prev_non_null is None and not has_reached_last_chapter:
                logger.warning(
                    "Unassigned text before the first chapter provisionally assigned to TOC chapter %d.",
                    first_toc_index,
                )
                seg = ValidatedSegment(first_toc_index, "", "", seg.markdown)
            else:
                normalized.append(seg)
                continue

        if seg.chapter_index not in window_set:
            raise ChunkValidationError(
                f"chapter_index={seg.chapter_index} is outside allowed window {sorted(window_set)}."
            )
        if prev_non_null is not None and seg.chapter_index < prev_non_null:
            raise ChunkValidationError(
                f"Non-ascending chapter_index {seg.chapter_index} after {prev_non_null}."
            )
        # OCR may hide a heading. Preserve forward order and let final review
        # notes identify TOC entries that never received a segment.
        prev_non_null = seg.chapter_index
        if seg.chapter_index == last_toc_index:
            has_reached_last_chapter = True
        normalized.append(seg)
    parsed = normalized

    # Coverage check across ALL segments (including null).
    input_chars = _count_non_whitespace(_strip_markers_and_images(chunk_md))
    output_md_all = "\n\n".join(seg.markdown for seg in parsed)
    output_chars = _count_non_whitespace(_strip_markers_and_images(output_md_all))
    if input_chars > 0:
        lenient = is_scanned or contains_ethiopic(chunk_md)
        cov_min = COVERAGE_MIN_LENIENT if lenient else COVERAGE_MIN_DIGITAL
        cov_max = COVERAGE_MAX_LENIENT if lenient else COVERAGE_MAX_DIGITAL
        ratio = output_chars / input_chars
        if output_chars == 0:
            raise EmptyCleanedChunkError(
                "Gemini returned no readable text for a chunk that contains source text."
            )
        if ratio < cov_min or ratio > cov_max:
            logger.warning(
                "Gemini chunk text coverage outside advisory range: ratio=%.2f expected=[%.2f, %.2f] input_chars=%d output_chars=%d",
                ratio,
                cov_min,
                cov_max,
                input_chars,
                output_chars,
            )

    # Image tag preservation check.
    expected_images = Counter(_IMAGE_TAG_RE.findall(chunk_md))
    actual_images = Counter(_IMAGE_TAG_RE.findall(output_md_all))
    if expected_images != actual_images:
        missing = list((expected_images - actual_images).elements())
        extra = list((actual_images - expected_images).elements())
        raise ChunkValidationError(
            f"Image tag mismatch (missing={missing}, unexpected={extra})."
        )

    return parsed


def _page_at_offset(page_markers: list[tuple[int, int]], pos: int, fallback_page: int) -> int:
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
    """Determine the last page before `next_start_pos` that still contains prior-chapter prose."""
    marker_idx = -1
    for i, (m_pos, _) in enumerate(page_markers):
        if m_pos <= next_start_pos:
            marker_idx = i
        else:
            break
    if marker_idx <= 0:
        return fallback_page

    marker_pos, next_page = page_markers[marker_idx]
    prev_page = page_markers[marker_idx - 1][1]
    between = chunk_md[marker_pos:next_start_pos]
    lines_before = [
        ln.strip()
        for ln in between.splitlines()
        if ln.strip() and not ln.strip().startswith("<!--")
    ]
    non_heading = [
        ln
        for ln in lines_before
        if not title_matches_line(next_chapter_title, ln)
    ]
    return next_page if non_heading else prev_page


class ChapterContinuationAccumulator:
    """Index-based accumulator merging validated TOC segments across sequential chunks."""

    def __init__(self, toc_entries: Sequence[TocEntry]) -> None:
        if not toc_entries:
            raise ValueError("ChapterContinuationAccumulator requires non-empty toc_entries.")
        indices = [entry.index for entry in toc_entries]
        if indices != list(range(1, len(toc_entries) + 1)):
            raise ValueError(f"TOC indices must be contiguous 1..N, got {indices}.")

        self._entries: tuple[TocEntry, ...] = tuple(toc_entries)
        self._toc_map: dict[int, TocEntry] = {entry.index: entry for entry in self._entries}
        self._open_index: Optional[int] = None
        self._open_markdown: str = ""
        self._open_start_page: int = 1
        self._open_end_page: int = 1
        self._seen_indices: set[int] = set()
        self._deferred_indices: set[int] = set()
        self._closed_count: int = 0
        self._open_review_notes: list[str] = []

    def checkpoint(self) -> dict[str, Any]:
        """Return the complete continuation state needed to resume after a chunk."""
        return {
            "open_index": self._open_index,
            "open_markdown": self._open_markdown,
            "open_start_page": self._open_start_page,
            "open_end_page": self._open_end_page,
            "seen_indices": sorted(self._seen_indices),
            "deferred_indices": sorted(self._deferred_indices),
            "closed_count": self._closed_count,
            "open_review_notes": list(self._open_review_notes),
        }

    @classmethod
    def from_checkpoint(
        cls, toc_entries: Sequence[TocEntry], state: dict[str, Any]
    ) -> "ChapterContinuationAccumulator":
        """Restore accumulator state saved after a successfully persisted chunk."""
        if not isinstance(state, dict):
            raise ValueError("Accumulator checkpoint must be an object.")
        accumulator = cls(toc_entries)
        open_index = state.get("open_index")
        if open_index is not None and (
            isinstance(open_index, bool)
            or not isinstance(open_index, int)
            or open_index not in accumulator._toc_map
        ):
            raise ValueError("Accumulator checkpoint has an invalid open_index.")
        open_markdown = state.get("open_markdown")
        seen_indices = state.get("seen_indices")
        deferred_indices = state.get("deferred_indices", [])
        closed_count = state.get("closed_count")
        open_review_notes = state.get("open_review_notes", [])
        open_start_page = state.get("open_start_page")
        open_end_page = state.get("open_end_page")
        if not isinstance(open_markdown, str):
            raise ValueError("Accumulator checkpoint open_markdown must be a string.")
        if not isinstance(seen_indices, list) or any(
            isinstance(index, bool) or not isinstance(index, int) or index not in accumulator._toc_map
            for index in seen_indices
        ):
            raise ValueError("Accumulator checkpoint has invalid seen_indices.")
        if not isinstance(deferred_indices, list) or any(
            isinstance(index, bool) or not isinstance(index, int) or index not in accumulator._toc_map
            for index in deferred_indices
        ):
            raise ValueError("Accumulator checkpoint has invalid deferred_indices.")
        if not isinstance(open_review_notes, list) or any(not isinstance(note, str) for note in open_review_notes):
            raise ValueError("Accumulator checkpoint has invalid open_review_notes.")
        if isinstance(closed_count, bool) or not isinstance(closed_count, int) or closed_count < 0:
            raise ValueError("Accumulator checkpoint has an invalid closed_count.")
        if (
            isinstance(open_start_page, bool)
            or not isinstance(open_start_page, int)
            or open_start_page < 1
            or isinstance(open_end_page, bool)
            or not isinstance(open_end_page, int)
            or open_end_page < open_start_page
        ):
            raise ValueError("Accumulator checkpoint has an invalid open page range.")
        if open_index is None and open_markdown:
            raise ValueError("Accumulator checkpoint has open text but no open chapter.")
        accumulator._open_index = open_index
        accumulator._open_markdown = open_markdown
        accumulator._open_start_page = open_start_page
        accumulator._open_end_page = open_end_page
        accumulator._seen_indices = set(seen_indices)
        accumulator._deferred_indices = set(deferred_indices)
        accumulator._closed_count = closed_count
        accumulator._open_review_notes = list(open_review_notes)
        return accumulator

    @property
    def open_index(self) -> Optional[int]:
        """Index of the currently open chapter, or None before the first chapter starts."""
        return self._open_index

    @property
    def seen_indices(self) -> set[int]:
        return set(self._seen_indices)

    @property
    def closed_count(self) -> int:
        return self._closed_count

    def mark_boundary_for_review(self, chapter_index: int, title: str) -> None:
        """Defer an ungrounded TOC boundary into the currently open chapter."""
        if self._open_index is None:
            raise ChunkValidationError("Cannot defer an ungrounded chapter boundary before any chapter is open.")
        if chapter_index not in self._toc_map:
            raise ChunkValidationError(f"Unknown TOC chapter index {chapter_index}.")
        self._deferred_indices.add(chapter_index)
        note = f"Chapter boundary {chapter_index} ({title}) was not confirmed on nearby source pages."
        if note not in self._open_review_notes:
            self._open_review_notes.append(note)

    @property
    def pending_chars(self) -> int:
        """Character count buffered in the currently open chapter."""
        return len(self._open_markdown)

    def get_prompt_window(self, lookahead: int = DEFAULT_LOOKAHEAD) -> list[TocEntry]:
        """Return `[open_chapter] + next lookahead` (or `first lookahead+1` if none open)."""
        if self._open_index is None:
            return list(self._entries[: lookahead + 1])
        pos = self._open_index - 1
        return list(self._entries[pos : pos + 1 + lookahead])

    def missing_entries(self) -> list[TocEntry]:
        """Return non-skipped TOC entries that never appeared in any chunk."""
        resolved = self._seen_indices | self._deferred_indices
        return [entry for entry in self._entries if entry.index not in resolved]

    def apply_chunk_result(
        self,
        result: dict[str, Any],
        chunk_md: str,
        is_scanned: bool = False,
        is_final_chunk: bool = False,
    ) -> list[ClosedChapter]:
        """Validate one chunk response, update state by chapter index, and return closed chapters."""
        window_entries = self.get_prompt_window()
        segments = validate_chunk_response(
            result=result,
            chunk_md=chunk_md,
            open_index=self._open_index,
            window_entries=window_entries,
            all_toc_entries=self._entries,
            seen_indices=self._seen_indices,
            is_scanned=is_scanned,
        )

        page_markers = [(m.start(), int(m.group(1))) for m in _PAGE_MARKER_RE.finditer(chunk_md)]
        chunk_first_page = page_markers[0][1] if page_markers else 1
        chunk_last_page = page_markers[-1][1] if page_markers else chunk_first_page

        # Locate start character offset in raw chunk for every segment that introduces a boundary.
        seg_positions: list[Optional[int]] = []
        cursor = 0
        for seg in segments:
            if seg.chapter_index is not None and seg.chapter_index not in self._seen_indices and seg.source_start:
                pos = _locate_source_start_in_chunk(seg.source_start, chunk_md, search_from=cursor)
                if pos is None:
                    pos = _locate_source_start_in_chunk(seg.source_start, chunk_md, search_from=0)
                seg_positions.append(pos)
                if pos is not None:
                    cursor = pos
            else:
                seg_positions.append(None)

        newly_closed: list[ClosedChapter] = []

        for idx, seg in enumerate(segments):
            if seg.chapter_index is None:
                continue

            # Determine last page in this chunk that contributed text to this segment.
            next_info: Optional[tuple[int, int]] = None
            for nxt_idx in range(idx + 1, len(segments)):
                nxt_pos = seg_positions[nxt_idx]
                nxt_ch_idx = segments[nxt_idx].chapter_index
                if nxt_pos is not None and nxt_ch_idx is not None:
                    next_info = (nxt_pos, nxt_ch_idx)
                    break
            if next_info is not None:
                nxt_pos, nxt_ch_idx = next_info
                seg_end_page = _end_page_before_next_boundary(
                    chunk_md=chunk_md,
                    page_markers=page_markers,
                    next_start_pos=nxt_pos,
                    next_chapter_title=self._toc_map[nxt_ch_idx].title,
                    fallback_page=chunk_first_page,
                )
            else:
                seg_end_page = chunk_last_page

            if self._open_index == seg.chapter_index:
                self._open_markdown = smart_join_parts(self._open_markdown, seg.markdown)
                self._open_end_page = max(self._open_end_page, seg_end_page)
                continue

            # New chapter starts -> close previously open chapter first.
            if self._open_index is not None:
                prev_entry = self._toc_map[self._open_index]
                newly_closed.append(
                    ClosedChapter(
                        title=prev_entry.title,
                        start_page=self._open_start_page,
                        end_page=max(self._open_start_page, self._open_end_page),
                        markdown=self._open_markdown.strip(),
                        review_note=" ".join(self._open_review_notes),
                    )
                )
                self._closed_count += 1

            start_pos = seg_positions[idx]
            start_page = (
                _page_at_offset(page_markers, start_pos, chunk_first_page)
                if start_pos is not None
                else chunk_first_page
            )
            toc_entry = self._toc_map[seg.chapter_index]
            if toc_entry.page_hint is not None and abs(start_page - toc_entry.page_hint) > PAGE_HINT_WARN_DISTANCE:
                logger.warning(
                    "Chapter %d started at PDF page %d, far from its calibrated page hint %d.",
                    toc_entry.index,
                    start_page,
                    toc_entry.page_hint,
                )

            self._open_index = seg.chapter_index
            self._open_markdown = seg.markdown.strip()
            self._open_start_page = start_page
            self._open_end_page = max(start_page, seg_end_page)
            self._seen_indices.add(seg.chapter_index)
            self._open_review_notes = []

        if is_final_chunk:
            if self._open_index is not None:
                for entry in self.missing_entries():
                    note = f"TOC chapter {entry.index} ({entry.title}) was not confidently placed and needs review."
                    if note not in self._open_review_notes:
                        self._open_review_notes.append(note)
            newly_closed.extend(self.finalize())

        return newly_closed

    def apply_raw_chunk_fallback(
        self,
        chunk_md: str,
        is_scanned: bool = False,
        is_final_chunk: bool = False,
    ) -> list[ClosedChapter]:
        """Retain the source chunk in a chapter when Gemini cleaning stays empty."""
        target_index = self._open_index
        if target_index is None:
            target_index = next(
                (entry.index for entry in self._entries if entry.index not in self._seen_indices),
                self._entries[0].index,
            )
        result = {
            "segments": [{
                "chapter_index": target_index,
                "title": "",
                "source_start": "",
                "markdown": chunk_md,
            }]
        }
        closed = self.apply_chunk_result(
            result,
            chunk_md=chunk_md,
            is_scanned=is_scanned,
            is_final_chunk=is_final_chunk,
        )
        note = "Raw OCR text was retained because Gemini returned no readable text after retry. Review this chapter."
        if self._open_index is not None and note not in self._open_review_notes:
            self._open_review_notes.append(note)
        return [
            replace(chapter, review_note=" ".join(filter(None, (chapter.review_note, note))))
            for chapter in closed
        ]

    def finalize(self) -> list[ClosedChapter]:
        """Flush and close the final open chapter at the end of the book."""
        if self._open_index is None:
            return []
        entry = self._toc_map[self._open_index]
        closed = ClosedChapter(
            title=entry.title,
            start_page=self._open_start_page,
            end_page=max(self._open_start_page, self._open_end_page),
            markdown=self._open_markdown.strip(),
            review_note=" ".join(self._open_review_notes),
        )
        self._open_index = None
        self._open_markdown = ""
        self._open_review_notes = []
        self._closed_count += 1
        return [closed]
