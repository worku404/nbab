"""Table of contents detection, validation, skip filtering, and soft page-offset calibration."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import difflib
import logging
import re
from typing import Any, Optional, Protocol, Sequence
import unicodedata


logger = logging.getLogger(__name__)


class PdfExtractionError(RuntimeError):
    """Raised when PDF validation, rendering, extraction, or TOC detection fails."""


# Configurable constants for TOC detection, fuzzy matching, and page-hint calibration.
TOC_SCAN_MAX_PAGES = 10
TOC_MIN_ENTRIES = 2
TOC_MAX_ENTRIES = 100
TOC_MIN_FOUND_RATIO = 0.70
TOC_FUZZY_THRESHOLD_LATIN = 0.75
TOC_FUZZY_THRESHOLD_ETHIOPIC = 0.65
PAGE_OFFSET_SEARCH_WINDOW = 30
PAGE_OFFSET_SAMPLE_SIZE = 3
PAGE_OFFSET_MIN_AGREEMENT = 2

# Normalized patterns for front-matter sections excluded from chapter splitting.
# Note: Introduction / መግቢያ and Acknowledgments / ምስጋና are intentionally NOT skipped.
SKIP_TOC_PATTERNS_EN: tuple[str, ...] = (
    "cover",
    "cover page",
    "front cover",
    "title page",
    "half title",
    "copyright",
    "copyright page",
    "dedication",
    "preface",
    "foreword",
    "contents",
    "table of contents",
)

SKIP_TOC_PATTERNS_AM: tuple[str, ...] = (
    "ሽፋን",
    "የሽፋን ገጽ",
    "የርዕስ ገጽ",
    "ርዕስ ገጽ",
    "የቅጂ መብት",
    "ቅጂ መብት",
    "መታሰቢያ",
    "መታሰቢያነቱ",
    "መቅድም",
    "ቅድመ ቃል",
    "ቀዳሚ ቃል",
    "ማውጫ",
    "የይዘት ማውጫ",
    "ዝርዝር ይዘት",
)

_ETHIOPIC_CHAR_RE = re.compile(r"[\u1200-\u137F\u2D80-\u2DDF\uAB00-\uAB2F]")
_PAGE_BLOCK_RE = re.compile(r"<!--\s*page\s+(\d+)\s*-->")

_DASH_TRANSLATION = str.maketrans(
    {
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2015": "-",
        "\u2212": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201b": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u201e": '"',
        "\u201f": '"',
        "\u00ab": '"',
        "\u00bb": '"',
        "\u1361": " ",  # Ethiopic wordspace (፡)
        "\u1362": " ",  # ።
        "\u1363": " ",  # ፣
        "\u1364": " ",  # ፤
        "\u1365": " ",  # ፥
        "\u1366": " ",  # ፦
        "\u1367": " ",  # ፧
        "\u1368": " ",  # ፨
    }
)
_PUNCT_STRIP_RE = re.compile(r"[^\w\s\u1200-\u137F\u2D80-\u2DDF\uAB00-\uAB2F]", re.UNICODE)

# Amharic number words (1..99) + OCR-tolerant variants, Ethiopic numerals, and English words/Roman numerals.
_AM_NUM_WORD = (
    r"(?:አንድ|ሁለት|ሦስት|ሶስት|አራት|አምስት|ስድስት|ሰባት|ስምንት|ዘጠኝ|"
    r"አስር|አሥር|ዐሥር|"
    r"(?:አስራ|አሥራ|ዐሥራ|ሃያ|ሀያ|ሠላሳ|ሰላሳ|አርባ|ሀምሳ|ሃምሳ|ስልሳ|ሰባ|ሰማንያ|ዘጠና)"
    r"(?:\s+(?:አንድ|ሁለት|ሦስት|ሶስት|አራት|አምስት|ስድስት|ሰባት|ስምንት|ዘጠኝ))?)"
    r"(?:ኛ)?"
)
_ETHIOPIC_NUM = r"[\u1369-\u137C]+"
_EN_NUM_WORD = (
    r"(?:one|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|"
    r"first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth)"
)
_ROMAN_NUM = r"(?=[IVXLCDM]+\b)[IVXLCDM]+"

_AM_CHAPTER_PREFIX = r"ም[ዕእዐዓ]ራ[ፍፈ]"
_EN_CHAPTER_PREFIX = r"(?:chapter|part|section|book|lesson|law)"
_CHAPTER_NUM_TOKEN = rf"(?:\d+|{_ETHIOPIC_NUM}|{_AM_NUM_WORD}|{_EN_NUM_WORD}|{_ROMAN_NUM})"

_CHAPTER_LABEL_RE = re.compile(
    rf"^((?:{_EN_CHAPTER_PREFIX}|{_AM_CHAPTER_PREFIX})\s+{_CHAPTER_NUM_TOKEN})\s*[:\-–—\.፡፦]?\s*(.*)$",
    re.IGNORECASE | re.UNICODE,
)
_SUB_LABEL_ONLY_RE = re.compile(
    rf"^(?:(?:lesson|part|section|ትምህርት|ክፍል)\s+{_CHAPTER_NUM_TOKEN})\s*[:\-–—\.፡፦]?$",
    re.IGNORECASE | re.UNICODE,
)
_NUMBERED_ENTRY_RE = re.compile(
    rf"^(\d{{1,3}}|{_ETHIOPIC_NUM}|[IVXLCDM]{{1,6}})\s*[\.\)፡፦]\s+(.+)$",
    re.UNICODE,
)
_TRAILING_DOTTED_PAGE_RE = re.compile(
    r"^(.*?)\s*(?:[.\u2026·•_-]{2,}|\s{2,})(\d{1,4})\s*$"
)
_TRAILING_SPACE_PAGE_RE = re.compile(r"^(.{3,}?)\s+(\d{1,4})\s*$")
_TOC_HEADING_RE = re.compile(
    r"^(?:#*\s*)?(?:table\s+of\s+contents|contents|ማውጫ|የይዘት\s+ማውጫ|ዝርዝር\s+ይዘት|ይዘት)\s*[:\-፡፦]?$",
    re.IGNORECASE | re.UNICODE,
)
_NOISE_WRAP_RE = re.compile(r"^[\s*_`~•·\-–—=|:፡።]+$")


class TocExtractorFormatter(Protocol):
    """Subset of GeminiFormatter used for Gemini TOC fallback detection."""

    def extract_toc_from_pages(self, first_pages_md: str) -> list[dict[str, Any]]:
        ...


@dataclass(frozen=True)
class TocEntry:
    """Single table-of-contents entry with cleaned title and soft page hint."""

    index: int
    label: str
    title: str
    page_hint: Optional[int]
    skip: bool = False


@dataclass(frozen=True)
class TocDetectionResult:
    """Validated TOC detection output ready for chunked structuring."""

    entries: tuple[TocEntry, ...]
    all_entries: tuple[TocEntry, ...]
    source: str
    page_offset: Optional[int]


def contains_ethiopic(text: str) -> bool:
    """Return True if text contains Ethiopic script characters."""
    return bool(_ETHIOPIC_CHAR_RE.search(text or ""))


def normalize_for_match(text: str) -> str:
    """Normalize text for fuzzy EN/AM matching (NFC, lower, unified quotes/dashes, no punct)."""
    nfc = unicodedata.normalize("NFC", text or "").lower()
    unified = nfc.translate(_DASH_TRANSLATION)
    # Replace ASCII/remaining hyphens with spaces so "Are-Intense" matches "Are—Intense" or "Are Intense".
    unified = unified.replace("-", " ")
    no_punct = _PUNCT_STRIP_RE.sub(" ", unified)
    return re.sub(r"\s+", " ", no_punct).strip()


def split_pages(raw_markdown: str) -> list[tuple[int, str]]:
    """Split raw markdown into ordered `(page_num, page_text)` pairs."""
    text = (raw_markdown or "").strip()
    if not text:
        return []
    matches = list(_PAGE_BLOCK_RE.finditer(text))
    if not matches:
        return [(1, text)]

    pages: list[tuple[int, str]] = []
    for idx, match in enumerate(matches):
        page_num = int(match.group(1))
        start = match.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        pages.append((page_num, text[start:end].strip()))
    return pages


def extract_first_pages_markdown(raw_markdown: str, max_pages: int = TOC_SCAN_MAX_PAGES) -> str:
    """Return markdown belonging strictly to the first `max_pages` pages."""
    pages = split_pages(raw_markdown)
    if not pages:
        return ""
    selected = pages[:max_pages]
    return "\n\n".join(f"<!-- page {p} -->\n{body}" for p, body in selected).strip()


def split_toc_label_and_title(raw_text: str) -> tuple[str, str]:
    """Separate a 'Chapter N' / 'ምዕራፍ ...' / 'N.' label prefix from its descriptive title."""
    cleaned = re.sub(r"\s+", " ", (raw_text or "").strip())
    if not cleaned:
        return ("", "")

    m = _CHAPTER_LABEL_RE.match(cleaned)
    if m:
        label = m.group(1).strip()
        rest = m.group(2).strip(" \t:-–—.፡፦")
        return (label, rest if rest else label)

    m_num = _NUMBERED_ENTRY_RE.match(cleaned)
    if m_num:
        label = m_num.group(1).strip()
        rest = m_num.group(2).strip()
        return (label, rest if rest else label)

    return ("", cleaned)


def is_skip_toc_title(title: str, label: str = "") -> bool:
    """Return True if a TOC entry represents skippable front matter."""
    norm_title = normalize_for_match(title)
    norm_label = normalize_for_match(label)
    skip_set = {normalize_for_match(p) for p in (*SKIP_TOC_PATTERNS_EN, *SKIP_TOC_PATTERNS_AM)}

    for candidate in (norm_title, norm_label):
        if not candidate:
            continue
        if candidate in skip_set:
            return True
        for pat in skip_set:
            if candidate.startswith(f"{pat} ") and pat in {"preface", "foreword", "cover", "copyright"}:
                return True
    return False


def fuzzy_threshold_for(text: str) -> float:
    """Use a slightly more lenient fuzzy threshold for Ethiopic OCR text."""
    return TOC_FUZZY_THRESHOLD_ETHIOPIC if contains_ethiopic(text) else TOC_FUZZY_THRESHOLD_LATIN


def line_fuzzy_score(title: str, candidate_line: str) -> float:
    """Score how closely `candidate_line` matches `title`, handling leading prefixes."""
    nt = normalize_for_match(title)
    nl = normalize_for_match(candidate_line)
    if not nt or not nl:
        return 0.0
    if nt == nl:
        return 1.0
    if nt in nl and len(nt) >= 5:
        return 1.0

    ratio = difflib.SequenceMatcher(None, nt, nl).ratio()
    # Also try stripping an inline "Chapter N" / "ምዕራፍ X" / "N." prefix from the line.
    _, stripped_line = split_toc_label_and_title(candidate_line)
    nsl = normalize_for_match(stripped_line)
    if nsl and nsl != nl:
        if nt == nsl or (nt in nsl and len(nt) >= 5):
            return 1.0
        ratio = max(ratio, difflib.SequenceMatcher(None, nt, nsl).ratio())
    return ratio


def title_matches_line(title: str, line: str, threshold: Optional[float] = None) -> bool:
    """Return True if `title` fuzzy-matches `line` at or above the language threshold."""
    thresh = threshold if threshold is not None else fuzzy_threshold_for(title)
    return line_fuzzy_score(title, line) >= thresh


def title_in_page_text(title: str, page_text: str, threshold: Optional[float] = None) -> bool:
    """Return True if `title` matches the page body (line, 2-line wrap, or normalized substring)."""
    nt = normalize_for_match(title)
    if not nt:
        return False
    thresh = threshold if threshold is not None else fuzzy_threshold_for(title)

    norm_page = normalize_for_match(page_text)
    if nt in norm_page:
        return True

    lines = [ln.strip() for ln in page_text.splitlines() if ln.strip() and not ln.strip().startswith("<!--")]
    for idx, line in enumerate(lines):
        if line_fuzzy_score(title, line) >= thresh:
            return True
        if idx + 1 < len(lines):
            combined = f"{line} {lines[idx + 1]}"
            if line_fuzzy_score(title, combined) >= thresh:
                return True

    # Fallback sliding word window for noisy OCR where title sits inline after formatting quirks.
    title_words = nt.split()
    page_words = norm_page.split()
    w = len(title_words)
    if w >= 2 and len(page_words) >= w:
        for i in range(0, len(page_words) - w + 1):
            window = " ".join(page_words[i : i + w])
            sm = difflib.SequenceMatcher(None, nt, window)
            if sm.quick_ratio() >= thresh and sm.ratio() >= thresh:
                return True
    return False


def _strip_markdown_noise(line: str) -> str:
    stripped = re.sub(r"^#{1,6}\s*", "", line.strip())
    stripped = stripped.strip("*_` ")
    return re.sub(r"\s+", " ", stripped).strip()


def parse_toc_regex(first_pages_md: str) -> list[TocEntry]:
    """Extract raw candidate TOC entries from the first 10 pages using regex rules."""
    pages = split_pages(first_pages_md)
    if not pages:
        return []

    # Flatten into (page_num, line) pairs.
    flat_lines: list[tuple[int, str]] = []
    heading_pos: Optional[int] = None
    for page_num, body in pages:
        for raw_line in body.splitlines():
            line = _strip_markdown_noise(raw_line)
            if not line or _NOISE_WRAP_RE.match(line):
                continue
            if heading_pos is None and _TOC_HEADING_RE.match(line):
                heading_pos = len(flat_lines)
            flat_lines.append((page_num, line))

    if not flat_lines:
        return []

    in_explicit_toc = heading_pos is not None
    scan_lines = flat_lines[heading_pos + 1 :] if heading_pos is not None else flat_lines
    last_entry_page: Optional[int] = None
    seen_titles: set[str] = set()

    entries: list[TocEntry] = []
    idx = 0
    while idx < len(scan_lines):
        cur_page, line = scan_lines[idx]
        if len(line) > 180:
            idx += 1
            continue
        if in_explicit_toc and len(entries) >= 2 and last_entry_page is not None and cur_page > last_entry_page:
            _, cand_title = split_toc_label_and_title(line)
            if (
                normalize_for_match(line) in seen_titles
                or (cand_title and normalize_for_match(cand_title) in seen_titles)
            ):
                break

        # Form A: Explicit "Chapter N ..." or "ምዕራፍ ..." line.
        m_ch = _CHAPTER_LABEL_RE.match(line)
        if m_ch:
            label = m_ch.group(1).strip()
            rest = m_ch.group(2).strip(" \t:-–—.፡፦")
            page_hint: Optional[int] = None

            if rest:
                m_dp = _TRAILING_DOTTED_PAGE_RE.match(rest) or _TRAILING_SPACE_PAGE_RE.match(rest)
                if m_dp and int(m_dp.group(2)) <= 2000:
                    rest = m_dp.group(1).strip(" \t.:-–—")
                    page_hint = int(m_dp.group(2))
                title = rest if rest else label
                idx += 1
            else:
                # Multi-line TOC entry: optional intermediate sub-label line ("Lesson 1" / "ትምህርት አንድ")
                # followed by the actual descriptive title line.
                title = label
                look = idx + 1
                if look < len(scan_lines) and _SUB_LABEL_ONLY_RE.match(scan_lines[look][1]):
                    sub_lbl = scan_lines[look][1].strip(" \t:-–—.፡፦")
                    label = f"{label} - {sub_lbl}"
                    look += 1
                if look < len(scan_lines):
                    cand = scan_lines[look][1]
                    if (
                        len(cand) <= 140
                        and not _CHAPTER_LABEL_RE.match(cand)
                        and not _NUMBERED_ENTRY_RE.match(cand)
                        and not _TOC_HEADING_RE.match(cand)
                    ):
                        m_dp = _TRAILING_DOTTED_PAGE_RE.match(cand) or _TRAILING_SPACE_PAGE_RE.match(cand)
                        if m_dp and int(m_dp.group(2)) <= 2000:
                            cand_title = m_dp.group(1).strip(" \t.:-–—")
                            page_hint = int(m_dp.group(2))
                        else:
                            cand_title = cand
                        if cand_title and not cand_title.isdigit():
                            title = cand_title
                            look += 1
                        else:
                            title = label
                    else:
                        title = label
                idx = look

            norm_t = normalize_for_match(title)
            seen_titles.add(norm_t)
            last_entry_page = cur_page
            entries.append(
                TocEntry(
                    index=len(entries) + 1,
                    label=label,
                    title=title,
                    page_hint=page_hint,
                    skip=False,
                )
            )
            continue

        # Form B: Numbered entry ("1. Title", "I. Title", "፩. Title"), with optional trailing page.
        m_num = _NUMBERED_ENTRY_RE.match(line)
        if m_num:
            label = m_num.group(1).strip()
            rest = m_num.group(2).strip()
            page_hint = None
            m_dp = _TRAILING_DOTTED_PAGE_RE.match(rest) or _TRAILING_SPACE_PAGE_RE.match(rest)
            if m_dp and int(m_dp.group(2)) <= 2000:
                rest = m_dp.group(1).strip(" \t.:-–—")
                page_hint = int(m_dp.group(2))
            if rest and len(rest) <= 140 and not rest.isdigit():
                norm_t = normalize_for_match(rest)
                seen_titles.add(norm_t)
                last_entry_page = cur_page
                entries.append(
                    TocEntry(
                        index=len(entries) + 1,
                        label=label,
                        title=rest,
                        page_hint=page_hint,
                        skip=False,
                    )
                )
                idx += 1
                continue

        # Form C: "Title ........ 25" dotted/wide-space leader, OR "Title 25" inside explicit TOC section.
        m_dot = _TRAILING_DOTTED_PAGE_RE.match(line)
        if not m_dot and in_explicit_toc:
            m_dot = _TRAILING_SPACE_PAGE_RE.match(line)
        if m_dot:
            cand_title = m_dot.group(1).strip(" \t.:-–—")
            page_val = int(m_dot.group(2))
            if 1 <= page_val <= 2000 and len(cand_title) >= 3 and re.search(r"[A-Za-z\u1200-\u137F]", cand_title):
                label, clean_title = split_toc_label_and_title(cand_title)
                final_title = clean_title or cand_title
                norm_t = normalize_for_match(final_title)
                seen_titles.add(norm_t)
                last_entry_page = cur_page
                entries.append(
                    TocEntry(
                        index=len(entries) + 1,
                        label=label,
                        title=final_title,
                        page_hint=page_val,
                        skip=False,
                    )
                )
                idx += 1
                continue

        idx += 1

    return entries


def _locate_toc_end_page(first_pages_md: str, raw_entries: Sequence[TocEntry]) -> int:
    """Estimate the last PDF page in pages 1..10 where the TOC itself is printed."""
    pages = split_pages(first_pages_md)
    if not pages:
        return 1

    heading_page: Optional[int] = None
    page_hits: list[tuple[int, int]] = []

    for page_num, body in pages:
        for raw_ln in body.splitlines():
            if _TOC_HEADING_RE.match(_strip_markdown_noise(raw_ln)):
                heading_page = page_num
                break

        norm_body = normalize_for_match(body)
        hits = sum(
            1
            for entry in raw_entries[:30]
            if normalize_for_match(entry.title) and normalize_for_match(entry.title) in norm_body
        )
        page_hits.append((page_num, hits))

    toc_cluster = [
        p
        for p, h in page_hits
        if h >= 2 and (heading_page is None or p >= heading_page)
    ]
    if toc_cluster:
        # Advance across consecutive high-hit pages only so body pages later in 1..10 stay excluded.
        end_p = toc_cluster[0]
        prev_idx = next(i for i, (p, _) in enumerate(page_hits) if p == end_p)
        for cand_p in toc_cluster[1:]:
            cand_idx = next(i for i, (p, _) in enumerate(page_hits) if p == cand_p)
            if cand_idx == prev_idx + 1:
                end_p = cand_p
                prev_idx = cand_idx
            else:
                break
        return max(end_p, heading_page or end_p)
    if heading_page is not None:
        return heading_page
    return pages[0][0]


def _page_numbers_non_decreasing(entries: Sequence[TocEntry]) -> bool:
    prev: Optional[int] = None
    for entry in entries:
        if entry.page_hint is None:
            continue
        if prev is not None and entry.page_hint < prev:
            return False
        prev = entry.page_hint
    return True


def _validate_and_filter_detected_entries(
    raw_entries: Sequence[TocEntry],
    raw_markdown: str,
    first_pages_md: str,
    source_name: str,
) -> Optional[list[TocEntry]]:
    """Validate count, monotonic pages, and >=70% body grounding after the TOC pages."""
    if not (TOC_MIN_ENTRIES <= len(raw_entries) <= TOC_MAX_ENTRIES):
        logger.info("TOC %s rejected: count=%d outside [%d..%d]", source_name, len(raw_entries), TOC_MIN_ENTRIES, TOC_MAX_ENTRIES)
        return None

    if not _page_numbers_non_decreasing(raw_entries):
        logger.warning("TOC %s rejected: non-monotonic printed page numbers.", source_name)
        return None

    toc_end_page = _locate_toc_end_page(first_pages_md, raw_entries)
    all_pages = split_pages(raw_markdown)
    body_pages = [(p, body) for p, body in all_pages if p > toc_end_page]
    if not body_pages:
        body_pages = all_pages

    found_entries: list[TocEntry] = []
    for entry in raw_entries:
        matched = any(title_in_page_text(entry.title, body) for _, body in body_pages)
        if matched:
            found_entries.append(entry)
        else:
            logger.warning("TOC %s entry not grounded in body after page %d (dropped): %s", source_name, toc_end_page, entry.title)

    found_ratio = len(found_entries) / len(raw_entries)
    if found_ratio < TOC_MIN_FOUND_RATIO or len(found_entries) < TOC_MIN_ENTRIES:
        logger.info(
            "TOC %s rejected: found %d/%d entries (%.2f < %.2f)",
            source_name,
            len(found_entries),
            len(raw_entries),
            found_ratio,
            TOC_MIN_FOUND_RATIO,
        )
        return None

    return found_entries


def apply_skip_filter(entries: Sequence[TocEntry]) -> tuple[tuple[TocEntry, ...], tuple[TocEntry, ...]]:
    """Annotate skip=True on front-matter entries and return (active_entries, all_entries)."""
    all_marked: list[TocEntry] = []
    active: list[TocEntry] = []
    for entry in entries:
        should_skip = is_skip_toc_title(entry.title, entry.label)
        marked = TocEntry(
            index=entry.index,
            label=entry.label,
            title=entry.title,
            page_hint=entry.page_hint,
            skip=should_skip,
        )
        all_marked.append(marked)
        if not should_skip:
            active.append(
                TocEntry(
                    index=len(active) + 1,
                    label=entry.label,
                    title=entry.title,
                    page_hint=entry.page_hint,
                    skip=False,
                )
            )
    return (tuple(active), tuple(all_marked))


def calibrate_page_hints(
    entries: Sequence[TocEntry],
    raw_markdown: str,
) -> tuple[list[TocEntry], Optional[int]]:
    """Calibrate printed->PDF page offset over up to 3 entries in [printed .. printed+30]."""
    pages = dict(split_pages(raw_markdown))
    if not pages:
        return ([TocEntry(e.index, e.label, e.title, None, e.skip) for e in entries], None)

    max_pdf_page = max(pages.keys())
    with_hints = [e for e in entries if e.page_hint is not None and e.page_hint >= 1]
    if not with_hints:
        return (list(entries), None)

    sample = with_hints[:PAGE_OFFSET_SAMPLE_SIZE]
    matched_offsets: list[int] = []
    for entry in sample:
        assert entry.page_hint is not None
        printed = entry.page_hint
        hi = min(max_pdf_page, printed + PAGE_OFFSET_SEARCH_WINDOW)
        for pdf_page in range(printed, hi + 1):
            body = pages.get(pdf_page)
            if body and title_in_page_text(entry.title, body):
                matched_offsets.append(pdf_page - printed)
                break

    agreed_offset: Optional[int] = None
    if len(sample) == 1 and len(matched_offsets) == 1:
        agreed_offset = matched_offsets[0]
    elif matched_offsets:
        top_offset, top_count = Counter(matched_offsets).most_common(1)[0]
        if top_count >= PAGE_OFFSET_MIN_AGREEMENT:
            agreed_offset = top_offset

    if agreed_offset is None:
        logger.warning(
            "TOC page offset calibration failed to reach agreement (matched=%s); discarding all page hints.",
            matched_offsets,
        )
        return ([TocEntry(e.index, e.label, e.title, None, e.skip) for e in entries], None)

    calibrated = [
        TocEntry(
            index=e.index,
            label=e.label,
            title=e.title,
            page_hint=(e.page_hint + agreed_offset) if e.page_hint is not None else None,
            skip=e.skip,
        )
        for e in entries
    ]
    return (calibrated, agreed_offset)


def _detect_from_bookmarks(
    pdf_toc: Sequence[tuple[int, str, int]],
    raw_markdown: str,
) -> Optional[TocDetectionResult]:
    """Use embedded PyMuPDF outline entries (level 1, fallback to level 2 if < 2 entries)."""
    valid = [
        (int(lvl), str(title).strip(), int(page))
        for lvl, title, page in (pdf_toc or ())
        if str(title).strip() and not isinstance(page, bool) and int(page) >= 1
    ]
    chosen = [item for item in valid if item[0] == 1]
    if len(chosen) < TOC_MIN_ENTRIES:
        chosen = [item for item in valid if item[0] == 2]
    if len(chosen) < TOC_MIN_ENTRIES:
        return None

    parsed: list[TocEntry] = []
    for idx, (_, raw_title, page) in enumerate(chosen[:TOC_MAX_ENTRIES], start=1):
        label, clean_title = split_toc_label_and_title(raw_title)
        parsed.append(
            TocEntry(
                index=idx,
                label=label,
                title=clean_title or raw_title,
                page_hint=page,
                skip=False,
            )
        )

    all_pages = split_pages(raw_markdown)
    if all_pages:
        found = sum(1 for e in parsed if any(title_in_page_text(e.title, b) for _, b in all_pages))
        if (found / len(parsed)) < TOC_MIN_FOUND_RATIO:
            logger.warning(
                "PDF bookmark titles only matched %d/%d entries in extracted text; proceeding with bookmarks anyway.",
                found,
                len(parsed),
            )

    active, all_marked = apply_skip_filter(parsed)
    if not active:
        return None

    logger.info("TOC detected via PDF bookmarks: total=%d active=%d", len(all_marked), len(active))
    return TocDetectionResult(entries=active, all_entries=all_marked, source="bookmarks", page_offset=0)


def _detect_from_gemini(
    first_pages_md: str,
    raw_markdown: str,
    formatter: TocExtractorFormatter,
) -> Optional[TocDetectionResult]:
    raw_items = formatter.extract_toc_from_pages(first_pages_md)
    if not raw_items:
        return None

    parsed: list[TocEntry] = []
    for idx, item in enumerate(raw_items, start=1):
        if not isinstance(item, dict):
            continue
        raw_label = str(item.get("label") or "").strip()
        raw_title = str(item.get("title") or "").strip()
        raw_page = item.get("page")
        page_val: Optional[int] = None
        if raw_page is not None and not isinstance(raw_page, bool) and isinstance(raw_page, int) and raw_page >= 1:
            page_val = raw_page

        if not raw_title and not raw_label:
            continue
        if raw_title and not raw_label:
            label, title = split_toc_label_and_title(raw_title)
        else:
            _, stripped_title = split_toc_label_and_title(raw_title)
            label = raw_label
            title = stripped_title if raw_title else raw_label

        parsed.append(
            TocEntry(
                index=idx,
                label=label,
                title=title or label,
                page_hint=page_val,
                skip=False,
            )
        )

    grounded = _validate_and_filter_detected_entries(parsed, raw_markdown, first_pages_md, source_name="gemini")
    if grounded is None:
        return None

    active, all_marked = apply_skip_filter(grounded)
    if not active:
        return None

    calibrated, offset = calibrate_page_hints(active, raw_markdown)
    all_calibrated, _ = calibrate_page_hints(all_marked, raw_markdown)
    logger.info("TOC detected via Gemini fallback: total=%d active=%d offset=%s", len(all_calibrated), len(calibrated), offset)
    return TocDetectionResult(
        entries=tuple(calibrated),
        all_entries=tuple(all_calibrated),
        source="gemini",
        page_offset=offset,
    )


def detect_toc(
    raw_markdown: str,
    pdf_toc: Sequence[tuple[int, str, int]],
    formatter: TocExtractorFormatter,
) -> TocDetectionResult:
    """Detect and validate a book's Table of Contents using bookmarks -> regex -> Gemini."""
    from_bookmarks = _detect_from_bookmarks(pdf_toc, raw_markdown)
    if from_bookmarks is not None:
        return from_bookmarks

    first_pages_md = extract_first_pages_markdown(raw_markdown, max_pages=TOC_SCAN_MAX_PAGES)
    if first_pages_md:
        regex_candidates = parse_toc_regex(first_pages_md)
        if regex_candidates:
            grounded = _validate_and_filter_detected_entries(
                regex_candidates, raw_markdown, first_pages_md, source_name="regex"
            )
            if grounded is not None:
                active, all_marked = apply_skip_filter(grounded)
                if active:
                    calibrated, offset = calibrate_page_hints(active, raw_markdown)
                    all_calibrated, _ = calibrate_page_hints(all_marked, raw_markdown)
                    logger.info(
                        "TOC detected via regex: total=%d active=%d offset=%s",
                        len(all_calibrated),
                        len(calibrated),
                        offset,
                    )
                    return TocDetectionResult(
                        entries=tuple(calibrated),
                        all_entries=tuple(all_calibrated),
                        source="regex",
                        page_offset=offset,
                    )

        from_gemini = _detect_from_gemini(first_pages_md, raw_markdown, formatter)
        if from_gemini is not None:
            return from_gemini

    raise PdfExtractionError("No table of contents detected. Please upload another PDF.")
