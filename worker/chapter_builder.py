"""Markdown chunking, image URL rewriting, and chapter splitting for PDF books."""

from __future__ import annotations

from collections import Counter
import re
import uuid
from typing import Callable


_IMAGE_LINK_RE = re.compile(r"!\[([^\]]*)\]\((?:images/)?([^)\s]+)\)")
_SLUG_STRIP_RE = re.compile(r"[^a-z0-9]+")
_PAGE_MARKER_RE = re.compile(r"<!--\s*page\s+(\d+)\s*-->")
_EDGE_PAGE_NUM_RE = re.compile(r"^[\-\[\|\s]*\d{1,4}[\-\]\|\s]*$")


class ChapterBuilder:
    """Chunks extracted markdown, strips running margins, and protects asset URLs."""

    MAX_CHUNK_CHARS = 9000

    @staticmethod
    def strip_recurring_margin_lines(raw_markdown: str) -> str:
        """Remove recurring running headers/footers and edge page numbers across pages."""
        text = (raw_markdown or "").strip()
        if not text:
            return ""

        blocks = re.split(r"(?=<!-- page \d+ -->)", text)
        edge_counts: Counter[str] = Counter()
        parsed_blocks: list[list[str]] = []

        for block in blocks:
            lines = block.splitlines()
            parsed_blocks.append(lines)
            non_empty = [
                ln.strip()
                for ln in lines
                if ln.strip() and not ln.strip().startswith("<!--") and not ln.strip().startswith("![")
            ]
            for cand in (non_empty[:2] + non_empty[-2:]):
                if len(cand) <= 80 and not _EDGE_PAGE_NUM_RE.match(cand):
                    edge_counts[cand] += 1

        recurring = {txt for txt, cnt in edge_counts.items() if cnt >= 3}
        cleaned_blocks: list[str] = []
        for lines in parsed_blocks:
            content_idx = [
                idx
                for idx, ln in enumerate(lines)
                if ln.strip() and not ln.strip().startswith("<!--")
            ]
            edge_indices = set(content_idx[:2] + content_idx[-2:])
            kept: list[str] = []
            for idx, ln in enumerate(lines):
                stripped = ln.strip()
                if idx in edge_indices and (stripped in recurring or _EDGE_PAGE_NUM_RE.match(stripped)):
                    continue
                kept.append(ln)
            cleaned_blocks.append("\n".join(kept))

        return "\n".join(cleaned_blocks).strip()

    @staticmethod
    def extract_page_range(chunk_md: str) -> tuple[int, int]:
        """Return (start_page, end_page) found in `<!-- page N -->` markers."""
        pages = [int(m.group(1)) for m in _PAGE_MARKER_RE.finditer(chunk_md or "")]
        if not pages:
            return (1, 1)
        return (min(pages), max(pages))

    @staticmethod
    def build_slug(title_en: str, exists_fn: Callable[[str], bool]) -> str:
        """Generate a unique URL-safe slug from the English title."""
        base = _SLUG_STRIP_RE.sub("-", (title_en or "").lower()).strip("-")[:48]
        if not base:
            base = "uploaded-book"
        if not exists_fn(base):
            return base
        for _ in range(10):
            candidate = f"{base[:40]}-{uuid.uuid4().hex[:6]}"
            if not exists_fn(candidate):
                return candidate
        return f"book-{uuid.uuid4().hex[:10]}"

    @classmethod
    def chunk_markdown(cls, markdown_text: str, max_chars: int = MAX_CHUNK_CHARS) -> list[str]:
        """Split raw extracted markdown into bounded chunks at page or paragraph boundaries."""
        text = (markdown_text or "").strip()
        if not text:
            return []

        blocks = re.split(r"(?=\n<!-- page \d+ -->)", text)
        chunks: list[str] = []
        current: list[str] = []
        current_len = 0

        for block in blocks:
            block = block.strip()
            if not block:
                continue
            if current_len + len(block) + 2 > max_chars and current:
                chunks.append("\n\n".join(current))
                current = [block]
                current_len = len(block)
            elif len(block) > max_chars:
                if current:
                    chunks.append("\n\n".join(current))
                    current = []
                    current_len = 0
                for para in block.split("\n\n"):
                    para = para.strip()
                    if not para:
                        continue
                    if current_len + len(para) + 2 > max_chars and current:
                        chunks.append("\n\n".join(current))
                        current = [para]
                        current_len = len(para)
                    else:
                        current.append(para)
                        current_len += len(para) + 2
            else:
                current.append(block)
                current_len += len(block) + 2

        if current:
            chunks.append("\n\n".join(current))
        return chunks

    @staticmethod
    def rewrite_asset_urls(
        markdown_text: str,
        slug: str,
        filename_map: dict[str, str],
    ) -> str:
        """Rewrite extracted image paths to `/api/books/<slug>/assets/<file>` and drop hallucinated ones."""
        valid_outputs = set(filename_map.values())

        def _replace(match: re.Match[str]) -> str:
            alt = match.group(1)
            raw_name = match.group(2).rsplit("/", 1)[-1]
            if raw_name in filename_map:
                final_name = filename_map[raw_name]
            elif raw_name in valid_outputs:
                final_name = raw_name
            else:
                return ""
            return f"![{alt}](/api/books/{slug}/assets/{final_name})"

        return _IMAGE_LINK_RE.sub(_replace, markdown_text)

    @staticmethod
    def estimate_read_time_seconds(markdown_text: str) -> int:
        """Estimate reading time for English or Amharic markdown."""
        plain = re.sub(r"!\[[^\]]*\]\([^)]+\)", " ", markdown_text)
        plain = re.sub(r"[#>*`_\-\[\]()]", " ", plain)
        words = len(plain.split())
        chars = len(re.sub(r"\s+", "", plain))
        by_words = round((words / 200.0) * 60)
        by_chars = round((chars / 1000.0) * 60)
        return max(30, max(by_words, by_chars))
