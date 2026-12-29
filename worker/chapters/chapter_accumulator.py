"""Index-based TOC chapter accumulator with page-aware windows, front/back drop policy, and image preservation."""

from __future__ import annotations

from dataclasses import dataclass, replace
import logging
import re
from typing import Any, Optional, Sequence

from worker.chapters.chapter_page_mapping import (
    PageMappedSegment,
    chunk_page_range,
    map_segments_to_pages,
    strip_page_markers,
)
from worker.chapters.chapter_response_validation import ValidatedSegment
from worker.formatters.formatter_settings import DEFAULT_LOOKAHEAD, PAGE_HINT_SLACK_PAGES
from worker.toc_detector import TocEntry


logger = logging.getLogger(__name__)

PAGE_HINT_WARN_DISTANCE = 10
MAX_WINDOW_SPAN = 15

_BLOCK_START_RE = re.compile(r"^(?:#|>|!\[|```|\||[-*]|\d+\.)")
_TERMINAL_PUNCT_RE = re.compile(r"(?:[.!?:;።፧፤፥]|፡፡|\.\.\.|…|[)\"'\]\}”’»])$")


@dataclass(frozen=True)
class ClosedChapter:
    """A finalized chapter ready for persistence and frontend preview."""

    title: str
    start_page: int
    end_page: int
    markdown: str
    review_note: str = ""
    chapter_index: Optional[int] = None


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
        return self._open_index

    @property
    def toc_entries(self) -> tuple[TocEntry, ...]:
        return self._entries

    @property
    def seen_indices(self) -> set[int]:
        return set(self._seen_indices)

    @property
    def closed_count(self) -> int:
        return self._closed_count

    @property
    def pending_chars(self) -> int:
        return len(self._open_markdown)

    def get_prompt_window(
        self,
        lookahead: int = DEFAULT_LOOKAHEAD,
        chunk_pages: Optional[tuple[int, int]] = None,
    ) -> list[TocEntry]:
        """
        Return a page-aware TOC window: `[open_chapter] + next lookahead`, automatically
        expanded to cover any TOC entries whose calibrated page_hint falls near `chunk_pages`.
        Prevents deadlocks when multiple short chapters fit in one chunk or OCR misses headings.
        """
        start_pos = 0 if self._open_index is None else self._open_index - 1
        end_pos = min(len(self._entries), start_pos + 1 + lookahead)

        if chunk_pages is not None:
            _, chunk_end_page = chunk_pages
            reach_page = chunk_end_page + PAGE_HINT_SLACK_PAGES + 4
            for pos in range(start_pos, len(self._entries)):
                hint = self._entries[pos].page_hint
                if hint is not None and hint <= reach_page:
                    end_pos = max(end_pos, min(len(self._entries), pos + 3))

        end_pos = min(end_pos, start_pos + MAX_WINDOW_SPAN)
        return list(self._entries[start_pos:end_pos])

    def missing_entries(self) -> list[TocEntry]:
        """Return active TOC entries that never received a chapter segment."""
        resolved = self._seen_indices | self._deferred_indices
        return [entry for entry in self._entries if entry.index not in resolved]

    def apply_validated_segments(
        self,
        segments: Sequence[PageMappedSegment],
        *,
        is_final_chunk: bool = False,
    ) -> list[ClosedChapter]:
        """Apply page-mapped segments to the open-chapter state."""
        newly_closed: list[ClosedChapter] = []

        for mapped_segment in segments:
            segment = mapped_segment.segment
            chapter_index = segment.chapter_index
            if chapter_index is None:
                continue

            if self._open_index == chapter_index:
                self._open_markdown = smart_join_parts(
                    self._open_markdown, segment.markdown
                )
                self._open_end_page = max(
                    self._open_end_page, mapped_segment.end_page
                )
                continue

            if self._open_index is not None:
                prev_entry = self._toc_map[self._open_index]
                newly_closed.append(
                    ClosedChapter(
                        title=prev_entry.title,
                        start_page=self._open_start_page,
                        end_page=max(self._open_start_page, self._open_end_page),
                        markdown=self._open_markdown.strip(),
                        review_note=" ".join(self._open_review_notes),
                        chapter_index=prev_entry.index,
                    )
                )
                self._closed_count += 1

            toc_entry = self._toc_map[chapter_index]
            start_page = mapped_segment.start_page
            if toc_entry.page_hint is not None and abs(start_page - toc_entry.page_hint) > PAGE_HINT_WARN_DISTANCE:
                logger.warning(
                    "Chapter %d started at PDF page %d, far from calibrated page hint %d.",
                    toc_entry.index,
                    start_page,
                    toc_entry.page_hint,
                )

            self._open_index = chapter_index
            self._open_markdown = segment.markdown.strip()
            self._open_start_page = start_page
            self._open_end_page = max(start_page, mapped_segment.end_page)
            self._seen_indices.add(chapter_index)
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
        is_final_chunk: bool = False,
        reason: str = "",
    ) -> list[ClosedChapter]:
        """
        Retain cleaned raw source text when the formatter fails after retry & bisection so a single
        stubborn chunk never destroys an entire book job.
        """
        cleaned_raw = strip_page_markers(chunk_md).strip()
        if not cleaned_raw:
            return self.finalize() if is_final_chunk else []

        # If Chapter 1 hasn't opened yet and this isn't the final chunk, don't force front matter into Ch 1
        if self._open_index is None and not is_final_chunk:
            first_hint = self._entries[0].page_hint
            _, chunk_max_page = chunk_page_range(chunk_md)
            if first_hint is not None and chunk_max_page < first_hint:
                logger.warning("Dropping failed pre-Chapter-1 front-matter chunk (page %d < hint %d).", chunk_max_page, first_hint)
                return []

        target_index = self._open_index
        if target_index is None:
            target_index = next(
                (entry.index for entry in self._entries if entry.index not in self._seen_indices),
                self._entries[0].index,
            )
        window_entries = [self._toc_map[target_index]]
        mapped_segments = map_segments_to_pages(
            [
                ValidatedSegment(
                    chapter_index=target_index,
                    title="",
                    source_start="",
                    markdown=cleaned_raw,
                )
            ],
            chunk_md=chunk_md,
            seen_indices=self._seen_indices,
            window_entries=window_entries,
        )
        closed = self.apply_validated_segments(
            mapped_segments,
            is_final_chunk=is_final_chunk,
        )
        note = (
            f"Raw source text was retained for one section because text structuring failed ({reason}). Review this chapter."
            if reason
            else "Raw source text was retained for one section because text structuring failed. Review this chapter."
        )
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
            chapter_index=entry.index,
        )
        self._open_index = None
        self._open_markdown = ""
        self._open_review_notes = []
        self._closed_count += 1
        return [closed]
