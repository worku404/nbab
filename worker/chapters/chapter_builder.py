"""Script-aware markdown chunking, running-margin cleanup, bisection, and asset rewriting."""

from __future__ import annotations

from collections import Counter
import re
import uuid
from typing import Callable, Optional

from worker.language_detection import LANGUAGE_AMHARIC, detect_primary_language


CHAPTER_SPLIT_TARGET_CHARS = 18000
CHAPTER_SPLIT_MAX_CHARS = 36000

_IMAGE_LINK_RE = re.compile(r"!\[([^\]]*)\]\((?:images/)?([^)\s]+)\)")
_MARKDOWN_SPAN_RE = re.compile(r"!?\[[^\]]*\]\([^)]+\)")
_SENTENCE_STOP_RE = re.compile(
    r"(?:\u1362(?:[\"”’'»\)\]]+)?|(?<![0-9])\.(?:[\"”’'»\)\]]+)?(?=\s|$))"
)
_SLUG_STRIP_RE = re.compile(r"[^a-z0-9]+")
_PAGE_MARKER_RE = re.compile(r"<!--\s*page\s+(\d+)\s*-->")
_EDGE_PAGE_NUM_RE = re.compile(
    r"^[\-\[\|\s•·–—]*(?:(?:page|p\.?)\s*)?\d{1,4}[\-\]\|\s•·–—]*$",
    re.IGNORECASE,
)
_ETHIOPIC_RE = re.compile(r"[\u1200-\u137F\u2D80-\u2DDF\uAB00-\uAB2F]")


class ChapterBuilder:
    """Chunks extracted markdown safely for Latin/Ethiopic LLMs and rewrites asset URLs."""

    MAX_CHUNK_CHARS = 8500
    MAX_ETHIOPIC_CHUNK_CHARS = 4800

    @classmethod
    def effective_max_chars(cls, text: str, base_max: Optional[int] = None) -> int:
        """
        Scale chunk size down for Ethiopic-heavy text because Ethiopic characters consume
        ~2x more LLM tokens per character than Latin prose.
        """
        ceiling = base_max if base_max is not None else cls.MAX_CHUNK_CHARS
        sample = (text or "")[:12000]
        non_ws = [c for c in sample if not c.isspace()]
        if not non_ws:
            return ceiling
        eth_count = len(_ETHIOPIC_RE.findall(sample))
        ratio = eth_count / len(non_ws)
        if ratio >= 0.35:
            return min(ceiling, cls.MAX_ETHIOPIC_CHUNK_CHARS)
        if ratio >= 0.10:
            blended = int(ceiling - (ceiling - cls.MAX_ETHIOPIC_CHUNK_CHARS) * (ratio / 0.35))
            return max(cls.MAX_ETHIOPIC_CHUNK_CHARS, blended)
        return ceiling

    @staticmethod
    def _norm_edge_line(line: str) -> str:
        return re.sub(r"\s+", " ", re.sub(r"\d+", "#", line.strip())).lower()

    @staticmethod
    def _counted_chars(text: str) -> int:
        return sum(not char.isspace() for char in text)

    @classmethod
    def strip_recurring_margin_lines(cls, raw_markdown: str) -> str:
        """Remove recurring running headers/footers (including numbered variants) and edge page numbers."""
        text = (raw_markdown or "").strip()
        if not text:
            return ""

        blocks = re.split(r"(?=<!--\s*page\s+\d+\s*-->)", text)
        edge_counts: Counter[str] = Counter()
        parsed_blocks: list[list[str]] = []
        valid_pages = 0

        for block in blocks:
            lines = block.splitlines()
            parsed_blocks.append(lines)
            non_empty = [
                ln.strip()
                for ln in lines
                if ln.strip()
                and not ln.strip().startswith("<!--")
                and not ln.strip().startswith("![")
                and not ln.strip().startswith("#")
            ]
            if not non_empty:
                continue
            valid_pages += 1
            seen_on_page: set[str] = set()
            for cand in (non_empty[:2] + non_empty[-2:]):
                if len(cand) <= 90 and not _EDGE_PAGE_NUM_RE.match(cand):
                    norm = cls._norm_edge_line(cand)
                    if len(norm) >= 3:
                        seen_on_page.add(norm)
            for norm in seen_on_page:
                edge_counts[norm] += 1

        min_repeats = max(3, int(0.15 * valid_pages)) if valid_pages >= 10 else 3
        recurring = {norm for norm, cnt in edge_counts.items() if cnt >= min_repeats}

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
                if idx in edge_indices and not stripped.startswith("#") and not stripped.startswith("!["):
                    if _EDGE_PAGE_NUM_RE.match(stripped) or cls._norm_edge_line(stripped) in recurring:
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
        base = _SLUG_STRIP_RE.sub("-", (title_en or "").lower()).strip("-")
        base = base[:48].rstrip("-")
        if not base:
            base = "uploaded-book"
        if not exists_fn(base):
            return base
        for _ in range(10):
            candidate = f"{base[:40].rstrip('-')}-{uuid.uuid4().hex[:6]}"
            if not exists_fn(candidate):
                return candidate
        return f"book-{uuid.uuid4().hex[:10]}"

    @staticmethod
    def _split_oversized_text(body: str, limit: int, page_header: str) -> list[str]:
        """Split an oversized page/block along paragraphs, lines, or words while keeping page markers."""
        prefix = f"{page_header}\n" if page_header else ""
        eff_limit = max(600, limit - ChapterBuilder._counted_chars(prefix))

        def _split_units(text: str, sep: str) -> list[str]:
            parts = [p.strip() for p in text.split(sep) if p.strip()]
            out: list[str] = []
            buf: list[str] = []
            buf_size = 0
            for part in parts:
                part_size = ChapterBuilder._counted_chars(part)
                if part_size > eff_limit:
                    if buf:
                        out.append(sep.join(buf))
                        buf, buf_size = [], 0
                    if sep == "\n\n":
                        out.extend(_split_units(part, "\n"))
                    elif sep == "\n":
                        out.extend(_split_units(part, " "))
                    else:
                        for i in range(0, len(part), eff_limit):
                            out.append(part[i : i + eff_limit])
                elif buf_size + part_size > eff_limit and buf:
                    out.append(sep.join(buf))
                    buf = [part]
                    buf_size = part_size
                else:
                    buf.append(part)
                    buf_size += part_size
            if buf:
                out.append(sep.join(buf))
            return out

        pieces = _split_units(body.strip(), "\n\n")
        return [f"{prefix}{piece}".strip() for piece in pieces if piece.strip()]

    @classmethod
    def chunk_markdown(cls, markdown_text: str, max_chars: Optional[int] = None) -> list[str]:
        """Split raw markdown into token-safe chunks at page or paragraph boundaries, preserving page tags."""
        text = (markdown_text or "").strip()
        if not text:
            return []

        limit = cls.effective_max_chars(text, base_max=max_chars)
        blocks = re.split(r"(?=<!--\s*page\s+\d+\s*-->)", text)
        chunks: list[str] = []
        current: list[str] = []
        current_size = 0

        for block in blocks:
            block = block.strip()
            if not block:
                continue
            block_size = cls._counted_chars(block)
            if block_size > limit:
                if current:
                    chunks.append("\n\n".join(current))
                    current, current_size = [], 0
                m = _PAGE_MARKER_RE.match(block)
                page_header = m.group(0) if m else ""
                body = block[m.end() :].strip() if m else block
                chunks.extend(cls._split_oversized_text(body, limit, page_header))
                continue

            if current_size + block_size > limit and current:
                chunks.append("\n\n".join(current))
                current = [block]
                current_size = block_size
            else:
                current.append(block)
                current_size += block_size

        if current:
            chunks.append("\n\n".join(current))
        return chunks

    @classmethod
    def bisect_chunk(cls, chunk_md: str) -> Optional[tuple[str, str]]:
        """
        Split a chunk into two balanced halves while propagating the active `<!-- page N -->`
        marker onto the second half. Used when a formatter truncates output or fails validation.
        """
        text = (chunk_md or "").strip()
        if len(text) < 400:
            return None

        # Prefer splitting at a page marker closest to the midpoint
        mid = len(text) // 2
        markers = list(_PAGE_MARKER_RE.finditer(text))
        if len(markers) >= 2:
            interior = [m for m in markers[1:] if 0.2 * len(text) <= m.start() <= 0.8 * len(text)]
            if interior:
                best = min(interior, key=lambda m: abs(m.start() - mid))
                left = text[: best.start()].strip()
                right = text[best.start() :].strip()
                if left and right:
                    return (left, right)

        # Otherwise split at the paragraph or newline closest to the midpoint and carry page marker
        for sep in ("\n\n", "\n", " "):
            positions = [m.start() for m in re.finditer(re.escape(sep), text)]
            valid = [p for p in positions if 0.2 * len(text) <= p <= 0.8 * len(text)]
            if not valid:
                continue
            cut = min(valid, key=lambda p: abs(p - mid))
            left = text[:cut].strip()
            right = text[cut + len(sep) :].strip()
            if not left or not right:
                continue
            if not _PAGE_MARKER_RE.match(right):
                left_markers = list(_PAGE_MARKER_RE.finditer(left))
                if left_markers:
                    right = f"{left_markers[-1].group(0)}\n{right}"
            return (left, right)

        return None

    @staticmethod
    def extract_trailing_context(text: str, max_chars: int = 320) -> str:
        """Return a short read-only tail snippet from the previous chunk for continuity."""
        cleaned = _PAGE_MARKER_RE.sub("", text or "").strip()
        if not cleaned:
            return ""
        if len(cleaned) <= max_chars:
            return cleaned
        tail = cleaned[-max_chars:]
        cut = tail.find(" ")
        return tail[cut + 1 :].strip() if 0 <= cut < 60 else tail.strip()

    @classmethod
    def split_oversized_chapter(
        cls,
        title: str,
        body_markdown: str,
        language: str,
        *,
        target_chars: int = CHAPTER_SPLIT_TARGET_CHARS,
        max_chars: int = CHAPTER_SPLIT_MAX_CHARS,
    ) -> list[tuple[str, str]]:
        """
        Split a finalized chapter above `max_chars` into readable sequential parts
        cut at sentence full stops (`.` or Ethiopic `።`) after `target_chars`.
        """
        if not isinstance(title, str) or not title.strip():
            raise ValueError("Chapter title must be a non-empty string.")
        if not isinstance(body_markdown, str):
            raise ValueError("body_markdown must be a string.")
        if not isinstance(language, str) or not language.strip():
            raise ValueError("language must be a non-empty string.")
        if target_chars <= 0 or max_chars <= target_chars:
            raise ValueError(
                "Invalid chapter split bounds: require 0 < target_chars < max_chars."
            )

        clean_title = title.strip()
        remaining = body_markdown.strip()
        if not remaining:
            return []
        if len(remaining) <= max_chars:
            return [(clean_title[:200], remaining)]

        part_label = cls._resolve_part_label(language, f"{clean_title}\n{remaining[:4000]}")
        chunks: list[str] = []
        while len(remaining) > max_chars:
            cut = cls._find_sentence_split_cut(remaining, target_chars=target_chars)
            piece = remaining[:cut].strip()
            if piece:
                chunks.append(piece)
            next_remaining = remaining[cut:].lstrip()
            if len(next_remaining) >= len(remaining):
                raise RuntimeError("Chapter split failed to advance remaining text.")
            remaining = next_remaining

        if remaining:
            chunks.append(remaining)

        if len(chunks) == 1:
            return [(clean_title[:200], chunks[0])]
        return [
            (cls._format_part_title(clean_title, part_label, idx), chunk)
            for idx, chunk in enumerate(chunks, start=1)
        ]

    @staticmethod
    def _resolve_part_label(language: str, sample_text: str) -> str:
        normalized = language.strip().lower()
        if normalized in {"am", "amh", "amharic"}:
            return "ክፍል"
        if normalized in {"en", "eng", "english"}:
            return "Part"
        if normalized == "mixed":
            detected = detect_primary_language(sample_text)
            return "ክፍል" if detected.mode == LANGUAGE_AMHARIC else "Part"
        raise ValueError(f"Unsupported language for chapter splitting: {language!r}")

    @staticmethod
    def _format_part_title(
        base_title: str,
        part_label: str,
        part_no: int,
        max_len: int = 200,
    ) -> str:
        suffix = f" - {part_label} {part_no}"
        allowed_base = max(1, max_len - len(suffix))
        trimmed_base = base_title[:allowed_base].rstrip()
        return f"{trimmed_base}{suffix}"[:max_len]

    @staticmethod
    def _find_sentence_split_cut(text: str, *, target_chars: int) -> int:
        protected_spans = [
            (m.start(), m.end()) for m in _MARKDOWN_SPAN_RE.finditer(text)
        ]

        def _in_protected_span(pos: int) -> bool:
            return any(start <= pos < end for start, end in protected_spans)

        for match in _SENTENCE_STOP_RE.finditer(text, pos=target_chars):
            if not _in_protected_span(match.start()):
                return match.end()

        for boundary_re in (re.compile(r"\n\s*\n"), re.compile(r"\n"), re.compile(r"\s+")):
            for match in boundary_re.finditer(text, pos=target_chars):
                if not any(start < match.start() < end for start, end in protected_spans):
                    return match.start()

        return min(target_chars, len(text))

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
