"""Local detection and removal of back matter before chapter text reaches an AI provider."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Sequence

from worker.toc_detector import (
    TocEntry,
    collect_heading_candidates,
    is_backmatter_toc_title,
    normalize_for_match,
)


_PAGE_MARKER_RE = re.compile(r"<!--\s*page\s+(\d+)\s*-->")
_MARKDOWN_HEADING_RE = re.compile(r"^\s{0,3}#{1,6}\s+(.+?)\s*#*\s*$")
_MAX_PAGE_TOP_LINES = 8


@dataclass(frozen=True)
class BackMatterTrimResult:
    """The chapter-safe prefix and any back-matter boundary diagnostics."""

    markdown: str
    cutoff_page: int | None = None
    cutoff_heading: str | None = None
    cutoff_method: str | None = None
    removed_chars: int = 0
    unresolved_titles: tuple[str, ...] = ()


@dataclass(frozen=True)
class _PageBlock:
    page: int
    marker_start: int | None
    content_start: int
    content_end: int


def _page_blocks(markdown: str) -> list[_PageBlock]:
    markers = list(_PAGE_MARKER_RE.finditer(markdown))
    if not markers:
        return [_PageBlock(1, None, 0, len(markdown))]

    blocks: list[_PageBlock] = []
    if markdown[: markers[0].start()].strip():
        blocks.append(_PageBlock(1, None, 0, markers[0].start()))
    for index, marker in enumerate(markers):
        end = markers[index + 1].start() if index + 1 < len(markers) else len(markdown)
        blocks.append(
            _PageBlock(
                page=int(marker.group(1)),
                marker_start=marker.start(),
                content_start=marker.end(),
                content_end=end,
            )
        )
    return blocks


def _page_text(markdown: str, block: _PageBlock) -> str:
    return markdown[block.content_start : block.content_end]


def _normalized_heading(line: str) -> tuple[str, bool]:
    match = _MARKDOWN_HEADING_RE.match(line.strip())
    text = match.group(1) if match else line.strip()
    return normalize_for_match(text), bool(match)


def _matches_chapter_title(line: str, title: str) -> bool:
    line_norm, is_markdown_heading = _normalized_heading(line)
    title_norm = normalize_for_match(title)
    if not line_norm or not title_norm:
        return False
    if not is_markdown_heading and len(line_norm) > 130:
        return False
    return (
        line_norm == title_norm
        or line_norm.endswith(f" {title_norm}")
        or line_norm.startswith(f"{title_norm} ")
    )


def _find_chapter_anchor(
    markdown: str,
    blocks: Sequence[_PageBlock],
    title: str,
    page_hint: int | None,
) -> tuple[int, int] | None:
    matches: list[tuple[int, int]] = []
    for block in blocks:
        if page_hint is not None and block.page < page_hint:
            continue
        position = block.content_start
        nonempty_line_number = 0
        for line in _page_text(markdown, block).splitlines(keepends=True):
            line_text = line.rstrip("\r\n")
            if line_text.strip():
                nonempty_line_number += 1
                _, is_markdown_heading = _normalized_heading(line_text)
                if (
                    (is_markdown_heading or nonempty_line_number <= _MAX_PAGE_TOP_LINES)
                    and _matches_chapter_title(line_text, title)
                ):
                    matches.append((block.page, position))
            position += len(line)
    if not matches:
        return None
    if page_hint is not None:
        on_hint_page = [item for item in matches if item[0] == page_hint]
        if on_hint_page:
            return on_hint_page[0]
    return matches[0]


def _backmatter_headings(
    markdown: str,
    blocks: Sequence[_PageBlock],
) -> list[tuple[int, int, str]]:
    found: list[tuple[int, int, str]] = []
    for block in blocks:
        nonempty_line_number = 0
        position = block.content_start
        for line in _page_text(markdown, block).splitlines(keepends=True):
            stripped = line.strip()
            if stripped:
                nonempty_line_number += 1
                heading, is_markdown_heading = _normalized_heading(stripped)
                page_top_heading = (
                    nonempty_line_number <= _MAX_PAGE_TOP_LINES
                    and not stripped.endswith((".", "?", "!", ";"))
                    and not re.search(r"[.!?]\s", stripped)
                )
                if (
                    (is_markdown_heading or page_top_heading)
                    and is_backmatter_toc_title(heading)
                ):
                    found.append((block.page, position, stripped))
            position += len(line)
    return found


def _heading_matches_toc_entry(heading: str, entry: TocEntry) -> bool:
    heading_norm = normalize_for_match(_normalized_heading(heading)[0])
    if not heading_norm:
        return False
    for candidate in (entry.title, entry.label):
        candidate_norm = normalize_for_match(candidate)
        if candidate_norm and (
            heading_norm == candidate_norm
            or heading_norm.startswith(f"{candidate_norm} ")
            or candidate_norm.startswith(f"{heading_norm} ")
        ):
            return True
    return False


def trim_back_matter_markdown(
    markdown: str,
    chapter_entries: Sequence[TocEntry] = (),
    all_toc_entries: Sequence[TocEntry] = (),
) -> BackMatterTrimResult:
    """Return the document prefix before a safely located back-matter section.

    TOC/bookmark entries constrain page-based detection. Without a TOC, locally
    detected chapter headings provide the final-chapter anchor. Back-matter-like
    lines in prose are ignored: a match must be a Markdown heading or appear near
    the top of a PDF page. If a listed back-matter section cannot be located
    safely, the unmodified markdown is returned alongside unresolved_titles so
    the caller can log diagnostics and continue without local trimming.
    """
    text = markdown or ""
    if not text.strip():
        return BackMatterTrimResult(markdown=text)

    blocks = _page_blocks(text)
    backmatter_entries = [
        entry
        for entry in all_toc_entries
        if is_backmatter_toc_title(entry.title, entry.label)
    ]

    final_title = ""
    final_page: int | None = None
    anchor: tuple[int, int] | None = None
    if chapter_entries:
        final_chapter = chapter_entries[-1]
        final_title = final_chapter.title
        final_page = final_chapter.page_hint
        if final_title:
            anchor = _find_chapter_anchor(text, blocks, final_title, final_page)
    else:
        # This local heading scan intentionally does not invoke the formatter.
        local_candidates = collect_heading_candidates(
            [(block.page, _page_text(text, block)) for block in blocks]
        )
        if local_candidates:
            final_candidate = local_candidates[-1]
            final_title = str(final_candidate.get("text") or "")
            raw_page = final_candidate.get("page")
            final_page = raw_page if isinstance(raw_page, int) else None
            if final_title:
                anchor = _find_chapter_anchor(text, blocks, final_title, final_page)

    if anchor is not None and final_page is None:
        final_page = anchor[0]

    candidates = _backmatter_headings(text, blocks)
    eligible: list[tuple[int, int, str]] = []
    ambiguous: list[str] = []
    boundary_page = anchor[0] if anchor is not None else final_page
    for page, offset, heading in candidates:
        if boundary_page is None:
            ambiguous.append(heading)
            continue
        if page < boundary_page:
            continue
        if page == boundary_page:
            if anchor is None:
                ambiguous.append(heading)
                continue
            if offset <= anchor[1]:
                continue
        eligible.append((page, offset, heading))

    if eligible:
        cutoff_page, cutoff_offset, cutoff_heading = min(eligible, key=lambda item: item[1])
        kept = text[:cutoff_offset].rstrip()
        return BackMatterTrimResult(
            markdown=kept,
            cutoff_page=cutoff_page,
            cutoff_heading=cutoff_heading,
            cutoff_method="standalone_heading",
            removed_chars=len(text) - len(kept),
        )

    # A calibrated TOC/bookmark page is a safe fallback when OCR omitted the
    # heading text, but only if it is after the final regular chapter's start.
    hinted_pages = sorted(
        {
            entry.page_hint
            for entry in backmatter_entries
            if anchor is not None
            and entry.page_hint is not None
            and entry.page_hint > anchor[0]
        }
    )
    if hinted_pages:
        hinted_page = hinted_pages[0]
        block = next((item for item in blocks if item.page == hinted_page), None)
        if block is not None and block.marker_start is not None:
            kept = text[: block.marker_start].rstrip()
            title = next(
                (
                    entry.title or entry.label
                    for entry in backmatter_entries
                    if entry.page_hint == hinted_page
                ),
                "",
            )
            return BackMatterTrimResult(
                markdown=kept,
                cutoff_page=hinted_page,
                cutoff_heading=title or None,
                cutoff_method="toc_page_hint",
                removed_chars=len(text) - len(kept),
            )

    unresolved: list[str] = []
    for entry in backmatter_entries:
        if anchor is not None:
            if entry.page_hint is not None and entry.page_hint < anchor[0]:
                continue
            found_before_chapter = any(
                (page < anchor[0] or (page == anchor[0] and offset <= anchor[1]))
                and _heading_matches_toc_entry(heading, entry)
                for page, offset, heading in candidates
            )
            if found_before_chapter:
                continue
        unresolved.append(entry.title or entry.label)
    unresolved.extend(ambiguous)
    if unresolved:
        return BackMatterTrimResult(
            markdown=text,
            unresolved_titles=tuple(dict.fromkeys(title for title in unresolved if title)),
        )

    return BackMatterTrimResult(markdown=text)
