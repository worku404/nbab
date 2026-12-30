"""Script-based Amharic/English language detection for PDF processing."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import re
import unicodedata


logger = logging.getLogger(__name__)

LANGUAGE_AMHARIC = "amharic"
LANGUAGE_ENGLISH = "english"
SUPPORTED_LANGUAGE_MODES = frozenset({LANGUAGE_AMHARIC, LANGUAGE_ENGLISH})

MIN_SCRIPT_LETTERS = 80
DOMINANT_SCRIPT_RATIO = 0.75

UNSUPPORTED_LANGUAGE_ERROR = (
    "This book is neither Amharic nor English. "
    "Nebab currently supports only Amharic and English books."
)

_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_MARKDOWN_IMAGE_RE = re.compile(r"!?\[[^\]]*\]\([^)]*\)")
_URL_RE = re.compile(r"\b(?:https?://|www\.)\S+", re.IGNORECASE)


@dataclass(frozen=True)
class LanguageDetection:
    """Detected language ('amharic', 'english', or None when unsupported)."""

    mode: str | None
    ethiopic_letters: int
    latin_letters: int
    sample_letters: int
    confidence: float

    @property
    def ethiopic_percent(self) -> float:
        return self.ethiopic_letters / self.sample_letters if self.sample_letters else 0.0

    @property
    def latin_percent(self) -> float:
        return self.latin_letters / self.sample_letters if self.sample_letters else 0.0


def detect_primary_language(text: str) -> LanguageDetection:
    """Classify extracted text as Amharic or English, or return mode=None.

    Counts all alphabetic characters so non-Ethiopic/non-Latin scripts
    (e.g. Arabic, Cyrillic, CJK) are rejected instead of ignored.
    """
    sample = _HTML_COMMENT_RE.sub(" ", text or "")
    sample = _MARKDOWN_IMAGE_RE.sub(" ", sample)
    sample = _URL_RE.sub(" ", sample)

    ethiopic = 0
    latin = 0
    total_alpha = 0
    for char in sample:
        if not char.isalpha():
            continue
        total_alpha += 1
        name = unicodedata.name(char, "")
        if name.startswith("ETHIOPIC "):
            ethiopic += 1
        elif name.startswith("LATIN "):
            latin += 1

    confidence = max(ethiopic, latin) / total_alpha if total_alpha else 0.0
    if total_alpha < MIN_SCRIPT_LETTERS:
        mode: str | None = None
    elif ethiopic / total_alpha >= DOMINANT_SCRIPT_RATIO:
        mode = LANGUAGE_AMHARIC
    elif latin / total_alpha >= DOMINANT_SCRIPT_RATIO:
        mode = LANGUAGE_ENGLISH
    else:
        mode = None

    result = LanguageDetection(
        mode=mode,
        ethiopic_letters=ethiopic,
        latin_letters=latin,
        sample_letters=total_alpha,
        confidence=confidence,
    )
    logger.info(
        "PDF language detected: mode=%s ethiopic_letters=%d ethiopic_percent=%.1f "
        "latin_letters=%d latin_percent=%.1f sample_letters=%d confidence=%.2f",
        result.mode or "unsupported",
        result.ethiopic_letters,
        result.ethiopic_percent * 100,
        result.latin_letters,
        result.latin_percent * 100,
        result.sample_letters,
        result.confidence,
    )
    return result
