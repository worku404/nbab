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
    """TOC entry with its source PDF page and printed-page hint."""

    index: int
    label: str
    title: str
    page_hint: Optional[int]
    skip: bool = False
    source_pdf_page: Optional[int] = None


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
    if m is None:
        m = re.match(
            r"^(\u121d\u12d5\u122b\u134d\s+[\u1200-\u137F]+)\s*[:\-–—.፡፦]?\s*(.*)$",
            cleaned,
        )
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
            if heading_pos is None and _is_toc_heading(line):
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
        if m_ch is None:
            m_ch = re.match(
                r"^(\u121d\u12d5\u122b\u134d\s+[\u1200-\u137F]+)\s*[:\-–—.፡፦]?\s*(.*)$",
                line,
            )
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
                        page_only = re.fullmatch(r"[\s|#\[\]()\-]*([0-9]{1,4})[\s|#\[\]()\-]*", cand)
                        if page_only:
                            page_hint = int(page_only.group(1))
                            title = label
                            idx = look + 1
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
                                    source_pdf_page=cur_page,
                                )
                            )
                            continue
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
                    source_pdf_page=cur_page,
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
                        source_pdf_page=cur_page,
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
                        source_pdf_page=cur_page,
                    )
                )
                idx += 1
                continue

        idx += 1

    return entries


def _page_numbers_non_decreasing(entries: Sequence[TocEntry]) -> bool:
    prev: Optional[int] = None
    for entry in entries:
        if entry.page_hint is None:
            continue
        if prev is not None and entry.page_hint < prev:
            return False
        prev = entry.page_hint
    return True


def _is_chapter_label(label: str) -> bool:
    value = label.strip()
    return bool(
        value
        and (
            _CHAPTER_LABEL_RE.match(value)
            or value.startswith("\u121d\u12d5\u122b\u134d ")
            or re.fullmatch(rf"(?:\d+|{_ETHIOPIC_NUM}|[IVXLCDM]{{1,6}})", value, re.IGNORECASE)
        )
    )


def _is_toc_heading(line: str) -> bool:
    normalized = normalize_for_match(_strip_markdown_noise(line))
    return bool(
        _TOC_HEADING_RE.match(_strip_markdown_noise(line))
        or normalized == normalize_for_match("\u121b\u12cd\u132b")
    )


def select_toc_source_pages(
    preview_markdown: str,
    regex_candidates: Sequence[TocEntry],
) -> tuple[int, ...]:
    """Select the contents page and contiguous pages with multiple TOC-like rows."""
    pages = split_pages(preview_markdown)
    heading_page = next(
        (
            page_num
            for page_num, body in pages
            if any(_is_toc_heading(line) for line in body.splitlines())
        ),
        None,
    )
    if heading_page is None:
        raise PdfExtractionError("No contents heading found in the first 10 PDF pages.")

    rows_by_page = Counter(
        entry.source_pdf_page
        for entry in regex_candidates
        if entry.source_pdf_page is not None
        and (entry.page_hint is not None or _is_chapter_label(entry.label))
    )
    selected = [heading_page]
    for page_num, _ in pages:
        if page_num <= heading_page:
            continue
        if page_num != selected[-1] + 1 or rows_by_page[page_num] < TOC_MIN_ENTRIES:
            break
        selected.append(page_num)

    candidates_on_heading_page = rows_by_page[heading_page]
    logger.info(
        "TOC regex source pages: heading_pdf_page=%d candidates_on_heading_page=%d selected_pdf_pages=%s",
        heading_page,
        candidates_on_heading_page,
        selected,
    )
    return tuple(selected)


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
            source_pdf_page=entry.source_pdf_page,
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
                    source_pdf_page=entry.source_pdf_page,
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
        return ([TocEntry(e.index, e.label, e.title, None, e.skip, e.source_pdf_page) for e in entries], None)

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
        return ([TocEntry(e.index, e.label, e.title, None, e.skip, e.source_pdf_page) for e in entries], None)

    calibrated = [
        TocEntry(
            index=e.index,
            label=e.label,
            title=e.title,
            page_hint=(e.page_hint + agreed_offset) if e.page_hint is not None else None,
            skip=e.skip,
            source_pdf_page=e.source_pdf_page,
        )
        for e in entries
    ]
    return (calibrated, agreed_offset)


def _detect_from_bookmarks(
    pdf_toc: Sequence[tuple[int, str, int]],
) -> Optional[TocDetectionResult]:
    """Use embedded PyMuPDF outline entries when they contain chapter labels."""
    valid = [
        (int(lvl), str(title).strip(), int(page))
        for lvl, title, page in (pdf_toc or ())
        if str(title).strip() and not isinstance(page, bool) and int(page) >= 1
    ]
    chosen = [item for item in valid if item[0] == 1]
    if len(chosen) < TOC_MIN_ENTRIES:
        logger.info(
            "TOC PDF bookmarks: insufficient level-1 outline entries; total_entries=%d level1_entries=%d required=%d",
            len(valid),
            len(chosen),
            TOC_MIN_ENTRIES,
        )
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
                source_pdf_page=page,
            )
        )

    logger.info("TOC PDF bookmark candidates detected: count=%d", len(parsed))
    active, all_marked = apply_skip_filter(parsed)
    if not active:
        return None

    logger.info("TOC detected via PDF bookmarks: total=%d active=%d", len(all_marked), len(active))
    return TocDetectionResult(entries=active, all_entries=all_marked, source="bookmarks", page_offset=0)


def _detect_from_gemini(
    toc_pages_md: str,
    source_pages: Sequence[int],
    formatter: TocExtractorFormatter,
) -> TocDetectionResult:
    raw_items = formatter.extract_toc_from_pages(toc_pages_md)
    candidate_count = len(raw_items) if isinstance(raw_items, list) else 0
    logger.info("TOC Gemini response received: candidate_count=%d", candidate_count)
    if not isinstance(raw_items, list) or not raw_items:
        raise PdfExtractionError("Gemini returned no chapter entries for the selected TOC page.")
    if len(raw_items) > TOC_MAX_ENTRIES:
        raise PdfExtractionError(
            f"Gemini returned {len(raw_items)} TOC entries; maximum is {TOC_MAX_ENTRIES}."
        )

    source_page_text = dict(split_pages(toc_pages_md))
    allowed_source_pages = set(source_pages)
    parsed: list[TocEntry] = []
    for idx, item in enumerate(raw_items, start=1):
        if not isinstance(item, dict):
            raise PdfExtractionError(f"Gemini TOC entry {idx} must be a JSON object.")
        raw_label = item.get("label")
        raw_title = item.get("title")
        raw_page = item.get("page")
        source_pdf_page = item.get("source_pdf_page")
        source_text = item.get("source_text")
        if not isinstance(raw_label, str) or not isinstance(raw_title, str):
            raise PdfExtractionError(f"Gemini TOC entry {idx} label/title must be strings.")
        if not raw_title.strip():
            raise PdfExtractionError(f"Gemini TOC entry {idx} has an empty title.")
        if raw_page is not None and (
            isinstance(raw_page, bool)
            or not isinstance(raw_page, int)
            or not 1 <= raw_page <= 2000
        ):
            raise PdfExtractionError(f"Gemini TOC entry {idx} has an invalid printed page number.")
        if isinstance(source_pdf_page, bool) or not isinstance(source_pdf_page, int):
            raise PdfExtractionError(f"Gemini TOC entry {idx} has an invalid source PDF page number.")
        if source_pdf_page not in allowed_source_pages:
            raise PdfExtractionError(
                f"Gemini TOC entry {idx} points to unselected PDF page {source_pdf_page}."
            )
        if not isinstance(source_text, str) or not source_text.strip():
            raise PdfExtractionError(f"Gemini TOC entry {idx} is missing its source text.")
        normalized_quote = normalize_for_match(source_text)
        normalized_page = normalize_for_match(source_page_text[source_pdf_page])
        if not normalized_quote or normalized_quote not in normalized_page:
            raise PdfExtractionError(
                f"Gemini TOC entry {idx} source text does not occur on PDF page {source_pdf_page}."
            )
        if not title_in_page_text(raw_title, source_text):
            raise PdfExtractionError(
                f"Gemini TOC entry {idx} title is not supported by its source text on PDF page {source_pdf_page}."
            )

        parsed.append(
            TocEntry(
                index=idx,
                label=raw_label.strip(),
                title=raw_title.strip(),
                page_hint=raw_page,
                skip=False,
                source_pdf_page=source_pdf_page,
            )
        )

    logger.info(
        "TOC Gemini grounded candidates: count=%d source_pdf_pages=%s",
        len(parsed),
        [e.source_pdf_page for e in parsed],
    )
    if len(parsed) < TOC_MIN_ENTRIES:
        raise PdfExtractionError(
            f"Gemini identified {len(parsed)} grounded chapter entries; "
            f"at least {TOC_MIN_ENTRIES} are required."
        )
    if not _page_numbers_non_decreasing(parsed):
        raise PdfExtractionError("Gemini TOC printed page numbers are not in reading order.")

    active, all_marked = apply_skip_filter(parsed)
    if not active:
        raise PdfExtractionError("Gemini TOC contains no active chapter entries.")

    logger.info("TOC detected via Gemini: total=%d active=%d", len(all_marked), len(active))
    return TocDetectionResult(
        entries=tuple(active),
        all_entries=tuple(all_marked),
        source="gemini",
        page_offset=None,
    )


def detect_toc(
    raw_markdown: str,
    pdf_toc: Sequence[tuple[int, str, int]],
    formatter: TocExtractorFormatter,
) -> TocDetectionResult:
    """Detect a TOC from PDF bookmarks or a bounded first-pages OCR preview."""
    first_pages_md = raw_markdown
    logger.info("TOC PDF bookmarks received: entry_count=%d", len(pdf_toc))
    from_bookmarks = _detect_from_bookmarks(pdf_toc)
    if from_bookmarks is not None:
        return from_bookmarks

    if not first_pages_md:
        raise PdfExtractionError("No text was extracted from the first 10 PDF pages for TOC detection.")

    regex_candidates = parse_toc_regex(first_pages_md)
    logger.info(
        "TOC regex candidates detected: count=%d source_pdf_pages=%s",
        len(regex_candidates),
        [e.source_pdf_page for e in regex_candidates],
    )
    page_text = dict(split_pages(first_pages_md))
    if not page_text:
        raise PdfExtractionError("No text pages were available for TOC detection.")

    heading_found = any(
        _is_toc_heading(line)
        for body in page_text.values()
        for line in body.splitlines()
    )
    if heading_found:
        source_pages = select_toc_source_pages(first_pages_md, regex_candidates)
    else:
        source_pages = tuple(page_text)
        logger.warning(
            "TOC regex page selection found no contents heading; asking Gemini to inspect all preview pages: pages=%s regex_candidates=%d",
            source_pages,
            len(regex_candidates),
        )

    toc_pages_md = "\n\n".join(
        f"<!-- page {page_num} -->\n{page_text[page_num]}"
        for page_num in source_pages
    )
    logger.info(
        "TOC Gemini input: source_pdf_pages=%s markdown_chars=%d regex_candidates=%d",
        source_pages,
        len(toc_pages_md),
        len(regex_candidates),
    )
    return _detect_from_gemini(toc_pages_md, source_pages, formatter)
