"""Structural contracts implemented by text-formatting providers."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, Optional, Protocol, Sequence, runtime_checkable

if TYPE_CHECKING:
    from worker.toc_detector import TocEntry

from worker.chapters.chapter_contract import ChapterPart


@runtime_checkable
class MetadataFormatter(Protocol):
    """Provider capability for extracting bilingual book metadata."""

    def extract_metadata(self, opening_markdown: str, pdf_meta: dict) -> dict: ...


@runtime_checkable
class TocFormatter(Protocol):
    """Provider capability for TOC extraction and heading-based chapter selection."""

    def extract_toc_from_pages(
        self, toc_pages_md: str, retry_reason: Optional[str] = None
    ) -> list[dict[str, Any]]: ...

    def select_chapters_from_headings(
        self, candidates: Sequence[dict[str, Any]], total_pages: int
    ) -> list[dict[str, Any]]: ...


class ChunkFormatter(Protocol):
    """Provider capability for cleaning or summarizing sequential book chunks."""

    @property
    def provider(self) -> str: ...

    @property
    def model(self) -> str: ...

    def set_retry_observer(
        self, observer: Optional[Callable[[dict[str, object]], None]]
    ) -> None: ...

    def set_prompt_context(
        self,
        language_mode: str,
        source_mode: str,
        *,
        processing_mode: str = "standard",
    ) -> None: ...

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
    ) -> dict[str, Any]: ...


class TextFormatter(ChunkFormatter, TocFormatter, Protocol):
    """Full formatter supporting both TOC detection and chunk structuring."""


class TranslationFormatter(TextFormatter, Protocol):
    """Formatter that can translate the shared chapter structure into Amharic."""

    def set_prompt_context(
        self,
        language_mode: str,
        source_mode: str,
        *,
        translate_to_amharic: bool = False,
        processing_mode: str = "standard",
    ) -> None: ...

    def translate_toc_titles(self, entries: Sequence["TocEntry"]) -> dict[int, str]: ...

    def translate_chapter_part(
        self,
        part: ChapterPart,
        *,
        request_attempt: int = 1,
        retry_reason: Optional[str] = None,
    ) -> dict[str, Any]: ...
