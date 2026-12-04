"""Sequential chapter continuation accumulator for Stage 5 PDF structuring."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Optional


class ChapterAssemblyError(RuntimeError):
    """Raised when structured chunk data violates the continuation contract."""


@dataclass(frozen=True)
class ClosedChapter:
    """A finalized chapter ready for persistence and frontend preview."""

    title: str
    start_page: int
    end_page: int
    markdown: str


@dataclass
class OpenChapterTail:
    """Internal unfinished chapter state buffered between sequential chunks."""

    title: str
    start_page: int
    last_page_processed: int
    markdown_parts: list[str]


def _norm_title(title: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[#*_:`\-]+", " ", (title or "").strip().lower())).strip()


def _titles_match(a: str, b: str) -> bool:
    na, nb = _norm_title(a), _norm_title(b)
    return bool(na and nb and na == nb)


class ChapterContinuationAccumulator:
    """Buffers unfinished chapter tails across sequential LLM chunks."""

    def __init__(self) -> None:
        self._pending_tail: Optional[OpenChapterTail] = None
        self._closed_count: int = 0

    @property
    def previous_tail_title(self) -> Optional[str]:
        """Title of the currently open chapter tail (title only, never body text)."""
        return self._pending_tail.title if self._pending_tail else None

    @property
    def closed_count(self) -> int:
        return self._closed_count

    @property
    def pending_tail_chars(self) -> int:
        """Character count buffered for the unfinished chapter, without exposing its text."""
        if self._pending_tail is None:
            return 0
        return sum(len(part) for part in self._pending_tail.markdown_parts)

    def apply_chunk_result(
        self,
        result: dict[str, Any],
        default_start_page: int,
    ) -> list[ClosedChapter]:
        """Integrate one chunk response and return newly completed chapters only."""
        if not isinstance(result, dict):
            raise ChapterAssemblyError("Structured chunk result must be a dict.")

        raw_closed = result.get("closed_chapters")
        if not isinstance(raw_closed, list):
            raise ChapterAssemblyError("Structured chunk missing 'closed_chapters' list.")

        parsed_closed: list[ClosedChapter] = []
        for idx, item in enumerate(raw_closed):
            if not isinstance(item, dict):
                raise ChapterAssemblyError(f"closed_chapters[{idx}] must be an object.")
            title = str(item.get("title") or "").strip()
            md = str(item.get("markdown") or "").strip()
            start_page = item.get("start_page")
            end_page = item.get("end_page")
            if not title or not md:
                raise ChapterAssemblyError(f"closed_chapters[{idx}] missing title or markdown.")
            if isinstance(start_page, bool) or not isinstance(start_page, int):
                raise ChapterAssemblyError(f"closed_chapters[{idx}] invalid start_page.")
            if isinstance(end_page, bool) or not isinstance(end_page, int):
                raise ChapterAssemblyError(f"closed_chapters[{idx}] invalid end_page.")
            parsed_closed.append(
                ClosedChapter(
                    title=title,
                    start_page=start_page,
                    end_page=max(start_page, end_page),
                    markdown=md,
                )
            )

        raw_tail = result.get("open_chapter_tail")
        parsed_tail: Optional[tuple[str, int, str]] = None
        if raw_tail is not None:
            if not isinstance(raw_tail, dict):
                raise ChapterAssemblyError("'open_chapter_tail' must be an object when present.")
            tail_title = str(raw_tail.get("title") or "").strip()
            tail_md = str(raw_tail.get("markdown") or "").strip()
            last_page = raw_tail.get("last_page_processed")
            if not tail_title or not tail_md:
                raise ChapterAssemblyError("open_chapter_tail missing title or markdown.")
            if isinstance(last_page, bool) or not isinstance(last_page, int):
                raise ChapterAssemblyError("open_chapter_tail invalid last_page_processed.")
            parsed_tail = (tail_title, last_page, tail_md)

        newly_closed: list[ClosedChapter] = []

        if self._pending_tail is not None:
            if parsed_closed:
                first = parsed_closed[0]
                if _titles_match(first.title, self._pending_tail.title):
                    merged_parts = self._pending_tail.markdown_parts + [first.markdown]
                    newly_closed.append(
                        ClosedChapter(
                            title=self._pending_tail.title,
                            start_page=self._pending_tail.start_page,
                            end_page=max(self._pending_tail.last_page_processed, first.end_page),
                            markdown="\n\n".join(merged_parts).strip(),
                        )
                    )
                    newly_closed.extend(parsed_closed[1:])
                else:
                    newly_closed.append(
                        ClosedChapter(
                            title=self._pending_tail.title,
                            start_page=self._pending_tail.start_page,
                            end_page=self._pending_tail.last_page_processed,
                            markdown="\n\n".join(self._pending_tail.markdown_parts).strip(),
                        )
                    )
                    newly_closed.extend(parsed_closed)
                self._pending_tail = None
            elif parsed_tail is not None:
                tail_title, last_page, tail_md = parsed_tail
                if _titles_match(tail_title, self._pending_tail.title):
                    self._pending_tail.markdown_parts.append(tail_md)
                    self._pending_tail.last_page_processed = max(
                        self._pending_tail.last_page_processed, last_page
                    )
                    parsed_tail = None
                else:
                    newly_closed.append(
                        ClosedChapter(
                            title=self._pending_tail.title,
                            start_page=self._pending_tail.start_page,
                            end_page=self._pending_tail.last_page_processed,
                            markdown="\n\n".join(self._pending_tail.markdown_parts).strip(),
                        )
                    )
                    self._pending_tail = None
        else:
            newly_closed.extend(parsed_closed)

        if parsed_tail is not None:
            tail_title, last_page, tail_md = parsed_tail
            self._pending_tail = OpenChapterTail(
                title=tail_title,
                start_page=min(default_start_page, last_page) if newly_closed else default_start_page,
                last_page_processed=last_page,
                markdown_parts=[tail_md],
            )

        self._closed_count += len(newly_closed)
        return newly_closed

    def finalize(self) -> list[ClosedChapter]:
        """Flush any remaining unfinished chapter tail once the final chunk ends."""
        if self._pending_tail is None:
            return []
        closed = ClosedChapter(
            title=self._pending_tail.title,
            start_page=self._pending_tail.start_page,
            end_page=self._pending_tail.last_page_processed,
            markdown="\n\n".join(self._pending_tail.markdown_parts).strip(),
        )
        self._pending_tail = None
        self._closed_count += 1
        return [closed]
