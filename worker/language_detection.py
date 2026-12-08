"""Lightweight script-based language selection for Stage 5 text-cleaning prompts.

This module only inspects already-extracted text. It does not select or alter
the PDF/Tesseract extraction path.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
import re
import unicodedata


logger = logging.getLogger(__name__)

LANGUAGE_AMHARIC = "amharic"
LANGUAGE_ENGLISH = "english"
LANGUAGE_MIXED = "mixed"
SUPPORTED_LANGUAGE_MODES = frozenset(
    {LANGUAGE_AMHARIC, LANGUAGE_ENGLISH, LANGUAGE_MIXED}
)

MIN_SCRIPT_LETTERS = 80
DOMINANT_SCRIPT_RATIO = 0.60

_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_MARKDOWN_IMAGE_RE = re.compile(r"!?\[[^\]]*\]\([^)]*\)")
_URL_RE = re.compile(r"\b(?:https?://|www\.)\S+", re.IGNORECASE)


@dataclass(frozen=True)
class LanguageDetection:
    """Detected dominant script and the counts used to make that decision."""

    mode: str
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
    """Classify extracted text by Ethiopic versus Latin alphabetic characters.

    A deliberately conservative mixed result is returned for short samples or
    when neither script clearly dominates. English is inferred from Latin script
    only under the application's stated Amharic/English language scope.
    """
    sample = _HTML_COMMENT_RE.sub(" ", text or "")
    sample = _MARKDOWN_IMAGE_RE.sub(" ", sample)
    sample = _URL_RE.sub(" ", sample)

    ethiopic = 0
    latin = 0
    for char in sample:
        if not char.isalpha():
            continue
        name = unicodedata.name(char, "")
        if name.startswith("ETHIOPIC "):
            ethiopic += 1
        elif name.startswith("LATIN "):
            latin += 1

    counted = ethiopic + latin
    confidence = max(ethiopic, latin) / counted if counted else 0.0
    if counted < MIN_SCRIPT_LETTERS:
        mode = LANGUAGE_MIXED
    elif ethiopic / counted >= DOMINANT_SCRIPT_RATIO:
        mode = LANGUAGE_AMHARIC
    elif latin / counted >= DOMINANT_SCRIPT_RATIO:
        mode = LANGUAGE_ENGLISH
    else:
        mode = LANGUAGE_MIXED

    result = LanguageDetection(
        mode=mode,
        ethiopic_letters=ethiopic,
        latin_letters=latin,
        sample_letters=counted,
        confidence=confidence,
    )
    logger.info(
        "PDF prompt language detected: mode=%s ethiopic_letters=%d ethiopic_percent=%.1f "
        "latin_letters=%d latin_percent=%.1f sample_letters=%d confidence=%.2f",
        result.mode,
        result.ethiopic_letters,
        result.ethiopic_percent * 100,
        result.latin_letters,
        result.latin_percent * 100,
        result.sample_letters,
        result.confidence,
    )
    return result
