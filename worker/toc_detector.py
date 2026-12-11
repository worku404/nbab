"""Table of contents detection, heading-based auto-detection, skip filtering, and page calibration."""

from __future__ import annotations

from collections import Counter, defaultdict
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
TOC_SCAN_MAX_PAGES = 15
TOC_BACK_SCAN_PAGES = 5
TOC_MIN_ENTRIES = 2
TOC_MAX_ENTRIES = 100
TOC_FUZZY_THRESHOLD_LATIN = 0.75
TOC_FUZZY_THRESHOLD_ETHIOPIC = 0.65
PAGE_OFFSET_SEARCH_FORWARD = 45
PAGE_OFFSET_SEARCH_BACKWARD = 25
PAGE_OFFSET_SAMPLE_SIZE = 6
PAGE_OFFSET_MIN_AGREEMENT = 2
FALLBACK_SECTION_PAGES = 20

_MARKDOWN_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_MD_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+?)\s*#*$")


def _remove_markdown_images(text: str) -> str:
    """Remove image syntax from OCR Markdown before sending text-only TOC input."""
    return _MARKDOWN_IMAGE_RE.sub("", text)


# TOC entries excluded from chapter splitting. Back-matter patterns are also
# maintained separately for local pre-AI boundary detection.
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
    "acknowledgment",
    "acknowledgments",
    "acknowledgement",
    "acknowledgements",
    "appendix",
    "appendices",
    "appendixes",
    "annex",
    "annexes",
    "reference",
    "references",
    "bibliography",
    "bibliographies",
    "glossary",
    "glossaries",
    "index",
    "indexes",
    "indices",
    "endnote",
    "endnotes",
    "footnote",
    "footnotes",
    "further reading",
    "about the author",
    "colophon",
)

BACKMATTER_TOC_PATTERNS_EN: tuple[str, ...] = (
    "acknowledgment",
    "acknowledgments",
    "acknowledgement",
    "acknowledgements",
    "appendix",
    "appendices",
    "appendixes",
    "annex",
    "annexes",
    "reference",
    "references",
    "bibliography",
    "bibliographies",
    "glossary",
    "glossaries",
    "index",
    "indexes",
    "indices",
    "endnote",
    "endnotes",
    "footnote",
    "footnotes",
    "further reading",
    "about the author",
    "colophon",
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
    "ምስጋና",
    "ምስጋናዎች",
    "አባሪ",
    "አባሪዎች",
    "ማጣቀሻ",
    "ማጣቀሻዎች",
    "ዋቢ መጻሕፍት",
    "የመጻሕፍት ዝርዝር",
    "ቃላት መፍቻ",
    "ቃላት ማብራሪያ",
)

BACKMATTER_TOC_PATTERNS_AM: tuple[str, ...] = (
    "ምስጋና",
    "ምስጋናዎች",
    "አባሪ",
    "አባሪዎች",
    "ማጣቀሻ",
    "ማጣቀሻዎች",
    "ዋቢ መጻሕፍት",
    "የመጻሕፍት ዝርዝር",
    "ቃላት መፍቻ",
    "ቃላት ማብራሪያ",
    "ማውጫ",
)

_PART_DIVIDER_RE = re.compile(
    r"^(?:part|book|volume|section|unit|module|ክፍል|መጽሐፍ)\s+[\dIVXLCDM\u1369-\u137C]+",
    re.IGNORECASE | re.UNICODE,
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

_AM_CHAPTER_PREFIX = r"(?:ም[ዕእዐዓ]ራ[ፍፈ]|ክፍል|ትምህርት)"
_EN_CHAPTER_PREFIX = r"(?:chapter|part|section|book|lesson|unit|module|law)"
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
    """Formatter methods used for TOC and heading-based chapter detection."""

    def extract_toc_from_pages(
        self,
        toc_pages_md: str,
        retry_reason: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        ...

    def select_chapters_from_headings(
        self,
        candidates: Sequence[dict[str, Any]],
        total_pages: int,
    ) -> list[dict[str, Any]]:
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
    """TOC entries normalized for chunked structuring."""

    entries: tuple[TocEntry, ...]
    all_entries: tuple[TocEntry, ...]
    source: str
    page_offset: Optional[int]
    toc_pdf_pages: tuple[int, ...] = ()


def contains_ethiopic(text: str) -> bool:
    """Return True if text contains Ethiopic script characters."""
    return bool(_ETHIOPIC_CHAR_RE.search(text or ""))


def normalize_for_match(text: str) -> str:
    """Normalize text for fuzzy EN/AM matching (NFC, lower, unified quotes/dashes, no punct)."""
    nfc = unicodedata.normalize("NFC", text or "").lower()
    unified = nfc.translate(_DASH_TRANSLATION)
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


def _matches_title_patterns(value: str, patterns: Sequence[str]) -> bool:
    candidate = normalize_for_match(value)
    if not candidate:
        return False
    normalized_patterns = tuple(normalize_for_match(pattern) for pattern in patterns)
    return any(
        candidate == pattern or candidate.startswith(f"{pattern} ")
        for pattern in normalized_patterns
        if pattern
    )


def is_backmatter_toc_title(title: str, label: str = "") -> bool:
    """Return True for acknowledgements and supplemental sections after the main chapters."""
    patterns = (*BACKMATTER_TOC_PATTERNS_EN, *BACKMATTER_TOC_PATTERNS_AM)
    return any(_matches_title_patterns(candidate, patterns) for candidate in (title, label))


def is_skip_toc_title(title: str, label: str = "") -> bool:
    """Return True if a TOC entry is front matter or excluded back matter."""
    patterns = (*SKIP_TOC_PATTERNS_EN, *SKIP_TOC_PATTERNS_AM)
    return any(_matches_title_patterns(candidate, patterns) for candidate in (title, label))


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

    lines = [
        ln.strip()
        for ln in page_text.splitlines()
        if ln.strip() and not ln.strip().startswith("<!--")
    ]
    for idx, line in enumerate(lines):
        if line_fuzzy_score(title, line) >= thresh:
            return True
        if idx + 1 < len(lines):
            combined = f"{line} {lines[idx + 1]}"
            if line_fuzzy_score(title, combined) >= thresh:
                return True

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


def _is_toc_heading(line: str) -> bool:
    cleaned = _strip_markdown_noise(line)
    normalized = normalize_for_match(cleaned)
    return bool(
        _TOC_HEADING_RE.match(cleaned)
        or normalized == normalize_for_match("ማውጫ")
    )


def parse_toc_regex(first_pages_md: str) -> list[TocEntry]:
    """Extract raw candidate TOC entries from preview pages using regex rules."""
    pages = split_pages(first_pages_md)
    if not pages:
        return []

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
                            seen_titles.add(normalize_for_match(title))
                            last_entry_page = cur_page
                            entries.append(
                                TocEntry(len(entries) + 1, label, title, page_hint, False, cur_page)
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
                idx = look

            seen_titles.add(normalize_for_match(title))
            last_entry_page = cur_page
            entries.append(TocEntry(len(entries) + 1, label, title, page_hint, False, cur_page))
            continue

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
                seen_titles.add(normalize_for_match(rest))
                last_entry_page = cur_page
                entries.append(TocEntry(len(entries) + 1, label, rest, page_hint, False, cur_page))
                idx += 1
                continue

        m_dot = _TRAILING_DOTTED_PAGE_RE.match(line)
        if not m_dot and in_explicit_toc:
            m_dot = _TRAILING_SPACE_PAGE_RE.match(line)
        if m_dot:
            cand_title = m_dot.group(1).strip(" \t.:-–—")
            page_val = int(m_dot.group(2))
            if 1 <= page_val <= 2000 and len(cand_title) >= 3 and re.search(r"[A-Za-z\u1200-\u137F]", cand_title):
                label, clean_title = split_toc_label_and_title(cand_title)
                final_title = clean_title or cand_title
                seen_titles.add(normalize_for_match(final_title))
                last_entry_page = cur_page
                entries.append(TocEntry(len(entries) + 1, label, final_title, page_val, False, cur_page))
                idx += 1
                continue

        idx += 1

    return entries


def apply_skip_filter(entries: Sequence[TocEntry]) -> tuple[tuple[TocEntry, ...], tuple[TocEntry, ...]]:
    """Annotate excluded front/back-matter entries and return active and complete TOCs."""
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


def _sanitize_toc_entries(raw_items: Sequence[dict[str, Any]]) -> list[TocEntry]:
    """Validate, deduplicate, and enforce monotonic page sanity on formatter TOC output."""
    cleaned: list[TocEntry] = []
    seen_norm: set[str] = set()
    prev_page: Optional[int] = None

    for item in raw_items:
        if not isinstance(item, dict):
            continue
        raw_label = str(item.get("label") or "").strip()
        raw_title = str(item.get("title") or "").strip()
        if not raw_title and raw_label:
            raw_title = raw_label
        if not raw_title or len(raw_title) > 200:
            continue

        if not raw_label:
            parsed_label, parsed_title = split_toc_label_and_title(raw_title)
            if parsed_label and parsed_title:
                raw_label, raw_title = parsed_label, parsed_title

        norm_key = normalize_for_match(raw_title)
        if not norm_key or norm_key in seen_norm:
            continue

        raw_page = item.get("page")
        page_val: Optional[int] = None
        if isinstance(raw_page, int) and not isinstance(raw_page, bool) and 1 <= raw_page <= 5000:
            page_val = raw_page
        elif isinstance(raw_page, str) and raw_page.strip().isdigit():
            parsed_int = int(raw_page.strip())
            if 1 <= parsed_int <= 5000:
                page_val = parsed_int

        # Null out grossly non-monotonic OCR page misreads (e.g. 142 misread as 42)
        if page_val is not None and prev_page is not None and page_val < prev_page - 2:
            logger.warning(
                "Dropping non-monotonic TOC page hint %d after %d for title '%s'",
                page_val,
                prev_page,
                raw_title[:60],
            )
            page_val = None
        if page_val is not None:
            prev_page = page_val

        seen_norm.add(norm_key)
        cleaned.append(
            TocEntry(
                index=len(cleaned) + 1,
                label=raw_label,
                title=raw_title,
                page_hint=page_val,
                skip=False,
                source_pdf_page=None,
            )
        )
        if len(cleaned) >= TOC_MAX_ENTRIES:
            break

    return cleaned


def _find_toc_pages(pages: dict[int, str], toc_pdf_pages: Sequence[int] = ()) -> set[int]:
    """Identify physical PDF pages that contain the TOC itself so calibration ignores them."""
    excluded = set(toc_pdf_pages)
    for pnum, body in pages.items():
        if pnum > TOC_SCAN_MAX_PAGES and pnum <= max(pages.keys(), default=0) - TOC_BACK_SCAN_PAGES:
            continue
        for raw_ln in body.splitlines()[:12]:
            if _is_toc_heading(raw_ln):
                excluded.add(pnum)
                if pnum + 1 in pages:
                    excluded.add(pnum + 1)
                break
    return excluded


def calibrate_page_hints(
    entries: Sequence[TocEntry],
    raw_markdown: str,
    toc_pdf_pages: Sequence[int] = (),
) -> tuple[list[TocEntry], Optional[int]]:
    """
    Calibrate printed->PDF page offset by sampling entries across the book, excluding TOC pages,
    supporting both positive and negative offsets, and clustering consensus within ±1 page.
    """
    pages = dict(split_pages(raw_markdown))
    if not pages:
        return ([TocEntry(e.index, e.label, e.title, None, e.skip, e.source_pdf_page) for e in entries], None)

    max_pdf_page = max(pages.keys())
    excluded_toc_pages = _find_toc_pages(pages, toc_pdf_pages)
    with_hints = [e for e in entries if e.page_hint is not None and e.page_hint >= 1]
    if not with_hints:
        return (list(entries), None)

    # Sample evenly across the whole TOC (start, middle, end) rather than only the first 3 entries
    n_hints = len(with_hints)
    if n_hints <= PAGE_OFFSET_SAMPLE_SIZE:
        sample = with_hints
    else:
        idxs = sorted({
            int(i * (n_hints - 1) / (PAGE_OFFSET_SAMPLE_SIZE - 1))
            for i in range(PAGE_OFFSET_SAMPLE_SIZE)
        })
        sample = [with_hints[i] for i in idxs]

    matched_offsets: list[int] = []
    for entry in sample:
        assert entry.page_hint is not None
        printed = entry.page_hint
        lo = max(1, printed - PAGE_OFFSET_SEARCH_BACKWARD)
        hi = min(max_pdf_page, printed + PAGE_OFFSET_SEARCH_FORWARD)
        # Search forward from printed page first (most common case: front matter shifts pages forward),
        # then search backward for partial/excerpt PDFs.
        candidates = list(range(max(1, printed), hi + 1)) + list(range(min(max_pdf_page, printed - 1), lo - 1, -1))
        for pdf_page in candidates:
            if pdf_page in excluded_toc_pages:
                continue
            body = pages.get(pdf_page)
            if body and title_in_page_text(entry.title, body):
                matched_offsets.append(pdf_page - printed)
                break

    agreed_offset: Optional[int] = None
    if len(sample) == 1 and len(matched_offsets) == 1:
        agreed_offset = matched_offsets[0]
    elif matched_offsets:
        # Cluster offsets within ±1 page to tolerate minor half-title/OCR shifts
        best_center = None
        best_cluster: list[int] = []
        for off in set(matched_offsets):
            cluster = [m for m in matched_offsets if abs(m - off) <= 1]
            if len(cluster) > len(best_cluster):
                best_cluster = cluster
                best_center = Counter(cluster).most_common(1)[0][0]
        if best_center is not None and len(best_cluster) >= PAGE_OFFSET_MIN_AGREEMENT:
            agreed_offset = best_center

    if agreed_offset is None:
        logger.warning(
            "TOC page offset calibration did not reach agreement (matched=%s); clearing page hints.",
            matched_offsets,
        )
        return ([TocEntry(e.index, e.label, e.title, None, e.skip, e.source_pdf_page) for e in entries], None)

    calibrated: list[TocEntry] = []
    for e in entries:
        new_hint = None
        if e.page_hint is not None:
            cand_page = e.page_hint + agreed_offset
            if 1 <= cand_page <= max_pdf_page:
                new_hint = cand_page
        calibrated.append(
            TocEntry(
                index=e.index,
                label=e.label,
                title=e.title,
                page_hint=new_hint,
                skip=e.skip,
                source_pdf_page=e.source_pdf_page,
            )
        )
    logger.info(
        "TOC page offset calibrated: offset=%+d agreed_samples=%d/%d excluded_toc_pages=%s",
        agreed_offset,
        len(matched_offsets),
        len(sample),
        sorted(excluded_toc_pages),
    )
    return (calibrated, agreed_offset)


def _detect_from_bookmarks(
    pdf_toc: Sequence[tuple[int, str, int]],
) -> Optional[TocDetectionResult]:
    """Use embedded PyMuPDF outline entries, descending past root book or Part wrappers."""
    valid = [
        (int(lvl), str(title).strip(), int(page))
        for lvl, title, page in (pdf_toc or ())
        if str(title).strip() and not isinstance(page, bool) and int(page) >= 1
    ]
    if not valid:
        return None

    by_level: dict[int, list[tuple[int, str, int]]] = defaultdict(list)
    for item in valid:
        by_level[item[0]].append(item)

    levels = sorted(by_level.keys())
    chosen_level = levels[0]

    # Step down if level 1 is a single root book-title wrapper
    if len(by_level[chosen_level]) < TOC_MIN_ENTRIES and len(levels) > 1:
        next_lvl = levels[1]
        if len(by_level[next_lvl]) >= TOC_MIN_ENTRIES:
            chosen_level = next_lvl

    # Step down if top level is just 2-4 "Part / Book" dividers wrapping real chapters at next level
    chosen = by_level[chosen_level]
    if len(chosen) <= 4 and chosen_level + 1 in by_level:
        part_like = sum(1 for _, t, _ in chosen if _PART_DIVIDER_RE.match(t))
        sub = by_level[chosen_level + 1]
        if part_like >= max(1, len(chosen) // 2) and TOC_MIN_ENTRIES <= len(sub) <= TOC_MAX_ENTRIES:
            chosen = sub
            chosen_level = chosen_level + 1

    if len(chosen) < TOC_MIN_ENTRIES:
        logger.info(
            "TOC PDF bookmarks: insufficient outline entries at level=%d (count=%d, required=%d)",
            chosen_level,
            len(chosen),
            TOC_MIN_ENTRIES,
        )
        return None

    parsed: list[TocEntry] = []
    seen_norm: set[str] = set()
    for _, raw_title, page in chosen[:TOC_MAX_ENTRIES]:
        label, clean_title = split_toc_label_and_title(raw_title)
        title = clean_title or raw_title
        norm = normalize_for_match(title)
        if not norm or norm in seen_norm:
            continue
        seen_norm.add(norm)
        parsed.append(
            TocEntry(
                index=len(parsed) + 1,
                label=label,
                title=title,
                page_hint=page,
                skip=False,
                source_pdf_page=page,
            )
        )

    active, all_marked = apply_skip_filter(parsed)
    if len(active) < TOC_MIN_ENTRIES:
        logger.info(
            "TOC PDF bookmarks rejected after front-matter filter: active=%d required=%d",
            len(active),
            TOC_MIN_ENTRIES,
        )
        return None

    logger.info(
        "TOC detected via PDF bookmarks: level=%d total=%d active=%d",
        chosen_level,
        len(all_marked),
        len(active),
    )
    return TocDetectionResult(entries=active, all_entries=all_marked, source="bookmarks", page_offset=0)


def _detect_from_gemini(
    toc_pages_md: str,
    formatter: TocExtractorFormatter,
    preview_pdf_pages: tuple[int, ...] = (),
) -> Optional[TocDetectionResult]:
    """Ask the formatter to extract printed TOC rows with one retry on malformed output."""
    raw_items: list[dict[str, Any]] = []
    last_err: Optional[str] = None

    for attempt in (1, 2):
        try:
            if attempt == 1:
                raw_items = formatter.extract_toc_from_pages(toc_pages_md)
            else:
                raw_items = formatter.extract_toc_from_pages(toc_pages_md, retry_reason=last_err)
            break
        except Exception as exc:
            last_err = str(exc)
            logger.warning("TOC formatter attempt %d failed (%s): %s", attempt, type(exc).__name__, exc)
            if attempt == 2:
                return None

    sanitized = _sanitize_toc_entries(raw_items if isinstance(raw_items, list) else [])
    grounded = [
        entry
        for entry in sanitized
        if title_in_page_text(entry.title, toc_pages_md)
    ]
    dropped = len(sanitized) - len(grounded)
    if dropped:
        logger.warning(
            "Dropped %d TOC formatter entries not present in preview source text.",
            dropped,
        )
    active, all_marked = apply_skip_filter(grounded)
    logger.info(
        "TOC formatter response sanitized: raw=%d sanitized=%d grounded=%d active=%d",
        len(raw_items) if isinstance(raw_items, list) else 0,
        len(sanitized),
        len(grounded),
        len(active),
    )
    if len(active) < TOC_MIN_ENTRIES:
        return None

    return TocDetectionResult(
        entries=active,
        all_entries=all_marked,
        source="gemini",
        page_offset=None,
        toc_pdf_pages=preview_pdf_pages,
    )


def _validated_regex_fallback(preview_md: str, preview_pages: tuple[int, ...]) -> Optional[TocDetectionResult]:
    """Accept deterministic regex TOC only when an explicit TOC heading or strong numbering exists."""
    candidates = parse_toc_regex(preview_md)
    if len(candidates) < TOC_MIN_ENTRIES:
        return None

    # Require either an explicit TOC heading on preview pages OR strong chapter labels/page hints
    has_toc_heading = any(
        _is_toc_heading(ln)
        for _, body in split_pages(preview_md)
        for ln in body.splitlines()
    )
    with_pages = sum(1 for e in candidates if e.page_hint is not None)
    with_labels = sum(1 for e in candidates if e.label)
    if not has_toc_heading and with_pages < TOC_MIN_ENTRIES and with_labels < TOC_MIN_ENTRIES:
        return None

    deduped: list[TocEntry] = []
    seen: set[str] = set()
    for e in candidates[:TOC_MAX_ENTRIES]:
        norm = normalize_for_match(e.title)
        if not norm or norm in seen:
            continue
        seen.add(norm)
        deduped.append(
            TocEntry(len(deduped) + 1, e.label, e.title, e.page_hint, False, e.source_pdf_page)
        )
    active, all_marked = apply_skip_filter(deduped)
    if len(active) < TOC_MIN_ENTRIES:
        return None

    toc_pages = tuple(sorted({e.source_pdf_page for e in all_marked if e.source_pdf_page})) or preview_pages
    logger.info("TOC recovered via validated regex fallback: active=%d", len(active))
    return TocDetectionResult(
        entries=active,
        all_entries=all_marked,
        source="regex",
        page_offset=None,
        toc_pdf_pages=toc_pages,
    )


def detect_toc(
    raw_markdown: str,
    pdf_toc: Sequence[tuple[int, str, int]],
    formatter: TocExtractorFormatter,
) -> TocDetectionResult:
    """
    Detect a TOC from PDF bookmarks or bounded opening/closing preview pages.
    Returns `source='none'` (empty entries) when no printed TOC exists, allowing the
    pipeline to fall back to heading-based auto-detection after full extraction.
    """
    logger.info("TOC PDF bookmarks received: entry_count=%d", len(pdf_toc))
    from_bookmarks = _detect_from_bookmarks(pdf_toc)
    if from_bookmarks is not None:
        return from_bookmarks

    pages = split_pages(raw_markdown)
    if not pages:
        logger.warning("No text extracted from preview pages for TOC detection; deferring to heading fallback.")
        return TocDetectionResult(entries=(), all_entries=(), source="none", page_offset=None)

    source_pages = tuple(p for p, _ in pages)
    toc_pages_md = "\n\n".join(
        f"<!-- page {page_num} -->\n{_remove_markdown_images(body).strip()}"
        for page_num, body in pages
        if _remove_markdown_images(body).strip()
    )
    if not toc_pages_md.strip():
        return TocDetectionResult(entries=(), all_entries=(), source="none", page_offset=None)

    logger.info(
        "TOC formatter input: preview_pdf_pages=%s markdown_chars=%d",
        source_pages,
        len(toc_pages_md),
    )
    from_gemini = _detect_from_gemini(toc_pages_md, formatter, preview_pdf_pages=source_pages)
    if from_gemini is not None:
        return from_gemini

    from_regex = _validated_regex_fallback(toc_pages_md, preview_pages=source_pages)
    if from_regex is not None:
        return from_regex

    logger.info(
        "No printed TOC detected in preview pages %s; will auto-detect chapters from full-book headings.",
        source_pages,
    )
    return TocDetectionResult(entries=(), all_entries=(), source="none", page_offset=None)


# ----------------------------------------------------------------------------- heading-based fallback
def collect_heading_candidates(pages: Sequence[tuple[int, str]]) -> list[dict[str, Any]]:
    """Extract structural heading candidates across the full extracted document."""
    md_h1: list[dict[str, Any]] = []
    md_h2: list[dict[str, Any]] = []
    explicit_ch: list[dict[str, Any]] = []
    standalone: list[dict[str, Any]] = []

    for page_num, body in pages:
        lines = body.splitlines()
        for idx, raw_ln in enumerate(lines):
            stripped = raw_ln.strip()
            if not stripped or stripped.startswith("<!--") or stripped.startswith("![") or stripped.startswith(">"):
                continue

            m_md = _MD_HEADING_RE.match(stripped)
            if m_md:
                lvl = len(m_md.group(1))
                text = _strip_markdown_noise(m_md.group(2))
                if 2 <= len(text) <= 130 and not is_skip_toc_title(text):
                    rec = {"page": page_num, "level": lvl, "text": text, "kind": f"h{lvl}"}
                    if lvl == 1:
                        md_h1.append(rec)
                    elif lvl == 2:
                        md_h2.append(rec)
                continue

            clean = _strip_markdown_noise(stripped)
            if not (2 <= len(clean) <= 130) or _NOISE_WRAP_RE.match(clean):
                continue

            if _CHAPTER_LABEL_RE.match(clean):
                # Merge next short title line if this line is only "Chapter 1" / "ምዕራፍ 1"
                label, rest = split_toc_label_and_title(clean)
                full_text = clean
                if label and rest == label and idx + 1 < len(lines):
                    nxt = _strip_markdown_noise(lines[idx + 1])
                    if 2 <= len(nxt) <= 100 and not nxt.endswith((".", "።", ",")):
                        full_text = f"{label}: {nxt}"
                if not is_skip_toc_title(full_text):
                    explicit_ch.append({"page": page_num, "level": 1, "text": full_text, "kind": "chapter_label"})
                continue

            # Candidate standalone title at top of page or bounded by blank lines (for scanned books)
            prev_blank = idx == 0 or not lines[idx - 1].strip()
            next_blank = idx + 1 == len(lines) or not lines[idx + 1].strip()
            if (
                prev_blank
                and next_blank
                and 4 <= len(clean) <= 85
                and not clean.endswith((".", "።", ",", "፣", ";", "፤", ":", "-"))
                and not clean.isdigit()
                and not is_skip_toc_title(clean)
            ):
                if idx <= 3 or _NUMBERED_ENTRY_RE.match(clean):
                    standalone.append({"page": page_num, "level": 2, "text": clean, "kind": "standalone"})

    # Deduplicate while preserving order
    def _dedup(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out, seen = [], set()
        for it in items:
            key = normalize_for_match(it["text"])
            if key and key not in seen:
                seen.add(key)
                out.append(it)
        return out

    explicit_ch = _dedup(explicit_ch)
    md_h1 = _dedup(md_h1)
    md_h2 = _dedup(md_h2)
    standalone = _dedup(standalone)

    if len(explicit_ch) >= TOC_MIN_ENTRIES:
        return explicit_ch[:140]
    if len(md_h1) >= TOC_MIN_ENTRIES:
        return md_h1[:140]
    combined = _dedup(explicit_ch + md_h1 + md_h2)
    if len(combined) >= TOC_MIN_ENTRIES:
        return combined[:140]
    return _dedup(combined + standalone)[:140]


_collect_heading_candidates = collect_heading_candidates


def infer_toc_from_headings(
    raw_markdown: str,
    formatter: Optional[TocExtractorFormatter] = None,
) -> TocDetectionResult:
    """
    Auto-detect chapters/sections from full-book headings when a PDF has no bookmarks
    or printed Table of Contents. Guaranteed to return >= 1 usable entry for readable books.
    """
    pages = split_pages(raw_markdown)
    if not pages:
        raise PdfExtractionError("No readable pages were extracted to infer chapters.")

    total_pages = max(p for p, _ in pages)
    candidates = collect_heading_candidates(pages)
    logger.info(
        "Heading-based TOC fallback collected %d candidates across %d pages.",
        len(candidates),
        total_pages,
    )

    selected: list[TocEntry] = []

    # When there are enough candidates, ask the configured formatter to pick top-level chapters.
    if formatter is not None and len(candidates) >= TOC_MIN_ENTRIES and hasattr(formatter, "select_chapters_from_headings"):
        try:
            ai_items = formatter.select_chapters_from_headings(candidates, total_pages=total_pages)
            sanitized = _sanitize_toc_entries(ai_items)
            active, all_marked = apply_skip_filter(sanitized)
            if len(active) >= TOC_MIN_ENTRIES:
                logger.info("Heading-based TOC inferred by formatter: chapters=%d", len(active))
                return TocDetectionResult(
                    entries=active,
                    all_entries=all_marked,
                    source="inferred_headings_ai",
                    page_offset=0,
                )
        except Exception as exc:
            logger.warning("Formatter heading selection failed (%s); using deterministic headings.", exc)

    # Deterministic heading list fallback
    if len(candidates) >= TOC_MIN_ENTRIES:
        # Cap overly dense candidate lists by keeping well-spaced headings
        step = max(1, len(candidates) // 40) if len(candidates) > 50 else 1
        for cand in candidates[::step][:TOC_MAX_ENTRIES]:
            label, title = split_toc_label_and_title(cand["text"])
            selected.append(
                TocEntry(
                    index=len(selected) + 1,
                    label=label,
                    title=title or cand["text"],
                    page_hint=int(cand["page"]),
                    skip=False,
                    source_pdf_page=int(cand["page"]),
                )
            )
        active, all_marked = apply_skip_filter(selected)
        if active:
            logger.info("Heading-based TOC inferred deterministically: chapters=%d", len(active))
            return TocDetectionResult(
                entries=active,
                all_entries=all_marked,
                source="inferred_headings",
                page_offset=0,
            )

    # Last-resort structural floor: divide unstructured books into evenly spaced sections
    is_am = contains_ethiopic(raw_markdown[:15000])
    prefix = "ክፍል" if is_am else "Section"
    if total_pages <= FALLBACK_SECTION_PAGES + 5:
        fallback_entries = (
            TocEntry(index=1, label=f"{prefix} 1", title=f"{prefix} 1", page_hint=1, skip=False, source_pdf_page=1),
        )
    else:
        secs: list[TocEntry] = []
        for idx, start_p in enumerate(range(1, total_pages + 1, FALLBACK_SECTION_PAGES), start=1):
            end_p = min(total_pages, start_p + FALLBACK_SECTION_PAGES - 1)
            secs.append(
                TocEntry(
                    index=idx,
                    label=f"{prefix} {idx}",
                    title=f"{prefix} {idx} (pp. {start_p}-{end_p})",
                    page_hint=start_p,
                    skip=False,
                    source_pdf_page=start_p,
                )
            )
        fallback_entries = tuple(secs[:TOC_MAX_ENTRIES])

    logger.info(
        "No headings found; falling back to %d sequential page sections.",
        len(fallback_entries),
    )
    return TocDetectionResult(
        entries=fallback_entries,
        all_entries=fallback_entries,
        source="inferred_sections",
        page_offset=0,
    )
