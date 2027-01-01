"""Lossless Amharic sentence splitting (with max-char cap) and foreign-script detection."""

from __future__ import annotations

import re
from typing import Callable, Sequence

DEFAULT_MAX_SENTENCE_CHARS = 500

# 1. Lossless sentence splitter:
#    - Whitespace/newlines are emitted as their own tokens so "".join(tokens) is exact.
#    - Always splits after Ethiopic sentence enders (።, ፧) + optional closing quotes/brackets.
#    - Splits after Latin ?, !, or non-decimal . (+ optional closing quotes/brackets) when
#      followed by whitespace or end-of-line (prevents splitting URLs, filenames, or 3.5).
SENTENCE_TOKEN_RE = re.compile(
    r'\s+'
    r'|[^\n]+?(?:[።፧]|(?:[?!]|(?<!\d)\.+(?!\d))(?=["”’\')\]»]*(?:\s|$)))["”’\')\]»]*'
    r'|[^\n]+'
)

# 2. Foreign-character detector (non-raw strings for \u / \U so Python decodes them):
#    Flags any character outside Ethiopic, Basic ASCII, whitespace, and allowed punctuation/symbols.
FOREIGN_CHAR_RE = re.compile(
    '[^\u1200-\u139F'           # Ethiopic + Ethiopic Supplement
    '\u2D80-\u2DDF'             # Ethiopic Extended
    '\uAB00-\uAB2F'             # Ethiopic Extended-A
    '\U0001E7E0-\U0001E7FF'     # Ethiopic Extended-B
    r'\x20-\x7E'                # Basic ASCII (English, numbers, Markdown symbols)
    r'\s'                       # Whitespace
    '\u00A2-\u00A5\u00A7\u00A9\u00AB\u00AE\u00B0-\u00B3\u00B7\u00BB\u00D7\u00F7'
    '\u2000-\u206F'             # General Punctuation (includes ZWJ \u200D)
    '\u20A0-\u20CF'             # Currency Symbols
    '\u2100-\u214F'             # Letterlike Symbols
    '\u2190-\u21FF'             # Arrows
    '\u2200-\u22FF'             # Mathematical Operators
    '\u2300-\u23FF'             # Miscellaneous Technical
    '\u25A0-\u25FF'             # Geometric Shapes
    '\u2600-\u27BF'             # Miscellaneous Symbols and Dingbats
    '\u2B00-\u2BFF'             # Miscellaneous Symbols and Arrows
    '\uFE00-\uFE0F'             # Variation Selectors
    '\U0001F000-\U0001F1FF'     # Playing Cards & Enclosed Alphanumerics
    '\U0001F300-\U0001FAFF'     # Emoji and Pictographs (excludes 1F200-1F2FF Japanese ideographs)
    ']'
)


def has_foreign_chars(text: str) -> bool:
    """Return True if text contains any disallowed non-Amharic/non-English character."""
    return bool(text and FOREIGN_CHAR_RE.search(text))


def _split_oversized_token(token: str, max_chars: int) -> list[str]:
    """Losslessly split one oversized sentence token into chunks <= max_chars."""
    if max_chars <= 0 or len(token) <= max_chars:
        return [token]

    parts: list[str] = []
    length = len(token)
    pos = 0

    while pos < length:
        if token[pos].isspace():
            ws_end = pos + 1
            while ws_end < length and token[ws_end].isspace():
                ws_end += 1
            parts.append(token[pos:ws_end])
            pos = ws_end
            continue

        if length - pos <= max_chars:
            parts.append(token[pos:])
            break

        limit = pos + max_chars
        if token[limit].isspace():
            split_at = limit
        else:
            split_at = -1
            for idx in range(limit - 1, pos, -1):
                if token[idx].isspace():
                    split_at = idx
                    break
            if split_at == -1:
                split_at = limit

        parts.append(token[pos:split_at])
        pos = split_at

    return parts


def split_sentences_lossless(
    text: str,
    max_chars: int = DEFAULT_MAX_SENTENCE_CHARS,
) -> list[str]:
    """Split text into sentence and whitespace tokens such that ''.join(tokens) == text."""
    if not text:
        return []

    tokens: list[str] = []
    for raw_token in SENTENCE_TOKEN_RE.findall(text):
        if raw_token.isspace() or len(raw_token) <= max_chars:
            tokens.append(raw_token)
        else:
            tokens.extend(_split_oversized_token(raw_token, max_chars))
    return tokens


def find_broken_sentence_indices(tokens: Sequence[str]) -> list[int]:
    """Return indices of non-whitespace tokens containing foreign characters."""
    return [
        idx
        for idx, token in enumerate(tokens)
        if not token.isspace() and FOREIGN_CHAR_RE.search(token)
    ]


def clean_chunk_sentences(
    chunk: str,
    clean_sentence_fn: Callable[[str], str],
    *,
    max_chars: int = DEFAULT_MAX_SENTENCE_CHARS,
) -> tuple[str, int]:
    """Clean only sentences with foreign chars and rejoin the chunk losslessly.

    Accepts each cleaned sentence directly from clean_sentence_fn without re-checking.
    Returns (rejoined_chunk, cleaned_sentence_count).
    """
    if not chunk or not has_foreign_chars(chunk):
        return chunk, 0

    tokens = split_sentences_lossless(chunk, max_chars=max_chars)
    dirty_indices = find_broken_sentence_indices(tokens)
    if not dirty_indices:
        return chunk, 0

    for idx in dirty_indices:
        cleaned = clean_sentence_fn(tokens[idx]).strip()
        if cleaned:
            tokens[idx] = cleaned

    return "".join(tokens), len(dirty_indices)