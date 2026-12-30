"""Reusable prompt policy fragments composed by PDF worker prompt builders."""

from __future__ import annotations

from worker.language_detection import (
    LANGUAGE_AMHARIC,
    LANGUAGE_ENGLISH,
)


def _language_name(language_mode: str) -> str:
    if language_mode == LANGUAGE_AMHARIC:
        return "Amharic (Ethiopic script)"
    if language_mode == LANGUAGE_ENGLISH:
        return "English (Latin script)"
    raise ValueError(f"Unsupported language mode: {language_mode!r}")


def _toc_language_policy(language_mode: str) -> str:
    if language_mode == LANGUAGE_AMHARIC:
        return (
            "LANGUAGE: Primarily Amharic (Ethiopic script). Keep every title in its printed language "
            "(do not translate Amharic or English titles). Repair clear OCR damage only when the intended "
            "wording is supported by local context.\n"
        )
    if language_mode == LANGUAGE_ENGLISH:
        return (
            "LANGUAGE: Primarily English (Latin script). Keep every title in its printed language "
            "(do not translate). Repair clear OCR damage only when the intended wording is supported by context.\n"
        )
    raise ValueError(f"Unsupported language mode: {language_mode!r}")


def _amharic_output_contract(
    *,
    is_translation: bool,
    allow_english: bool,
    marker_delimited: bool = False,
) -> str:
    target = "segment body" if marker_delimited else "'markdown' / 'translation' body"
    meta_fields = (
        "SOURCE_START header"
        if marker_delimited
        else "'source_start', 'title' (when matching TOC), 'part_id', and 'source_hash'"
    )

    if is_translation:
        header = (
            "LANGUAGE & TRANSLATION GOAL (ENGLISH -> AMHARIC):\n"
            f"Write the {target} entirely in natural, fluent, everyday Amharic using standard Ethiopic script (ፊደል).\n"
            "Write as a native Amharic author explaining the same ideas clearly to an Amharic reader.\n"
        )
    else:
        header = (
            "LANGUAGE GOAL (AMHARIC):\n"
            f"Write the {target} in natural, fluent, correctly spaced Amharic using standard Ethiopic script (ፊደል).\n"
        )

    if allow_english:
        script_rules = (
            f"Keep meaningful English words, names, citations, acronyms, and technical terms where they belong naturally, "
            f"use standard Western digits 0-9 (e.g., 1, 2, 3.2, 6.1, 7.3), and keep pipeline metadata ({meta_fields}) "
            "and image tags ![...](...) unchanged.\n"
        )
    else:
        script_rules = (
            f"Every single word of prose, every heading, every table cell, and every title in the {target} must use "
            "standard modern Amharic Ethiopic letters (such as ሀ-ፖ, e.g., ፕሮሰሰር, ፕሪቪሌጅ, ሞጁል, ኮንትሮለር), "
            "standard Western digits 0-9 (always write 6.1, 7.2, 7.3, 3.2, 7.0 — always ASCII 0-9), "
            "Ethiopic punctuation (፡ ። ፣ ፤ ፥ ፦), and Markdown syntax.\n"
            f"Keep non-Amharic text only inside pipeline metadata ({meta_fields}), image tags ![...](...), URLs, or code blocks.\n"
        )

    freedom_rules = (
        "FULL EDITORIAL FREEDOM:\n"
        "- If any word, loanword, phrase, or number feels uncertain, awkward, corrupted, or hard to translate, "
        "do NOT copy broken text or substitute characters from another alphabet or numeral system. "
        "You have full freedom to remove it, rewrite the sentence cleanly, or supply the most logical natural "
        "Amharic word or meaning that fits the surrounding context.\n"
        "- For technical loanwords, write the entire word from the very first letter to the last letter in "
        "Amharic Ethiopic script (for example: 'processor' -> 'ፕሮሰሰር', 'privileges' -> 'ፕሪቪሌጆች', 'module' -> 'ሞጁል').\n"
        "- Before answering, scan every character in your output (headings, table cells, numbers, and loanwords) "
        "and rewrite any word that is not pure Amharic or any digit that is not ASCII 0-9.\n"
    )
    return header + script_rules + freedom_rules


def _prose_language_policy(
    language_mode: str,
    *,
    translate_to_amharic: bool = False,
    marker_delimited: bool = False,
) -> str:
    if translate_to_amharic:
        return _amharic_output_contract(
            is_translation=True,
            allow_english=False,  # Ethiopic-only prose in English -> Amharic translation mode
            marker_delimited=marker_delimited,
        )
    if language_mode == LANGUAGE_AMHARIC:
        return _amharic_output_contract(
            is_translation=False,
            allow_english=True,  # Keep meaningful English words/sentences/quotes/citations/names/acronyms/terms
            marker_delimited=marker_delimited,
        )
    if language_mode == LANGUAGE_ENGLISH:
        return (
            "LANGUAGE POLICY: Primarily English. Produce natural, fluent English prose. Keep intentional "
            "Amharic or foreign words, quotations, names, citations, and terms in their original script. "
            "Remove stray foreign-script or garbled letter clusters only when they are meaningless extraction noise.\n"
        )
    raise ValueError(f"Unsupported language mode: {language_mode!r}")


def _metadata_language_policy(language_mode: str) -> str:
    if language_mode == LANGUAGE_AMHARIC:
        return (
            "The source book is primarily Amharic. Ground metadata in the Amharic source, then populate "
            "both the Amharic and English fields faithfully without altering names or inventing details.\n"
        )
    if language_mode == LANGUAGE_ENGLISH:
        return (
            "The source book is primarily English. Ground metadata in the English source, then populate "
            "both the English and Amharic fields faithfully without altering names or inventing details.\n"
        )
    raise ValueError(f"Unsupported language mode: {language_mode!r}")


def _source_policy(
    source_mode: str,
    *,
    text_only_scanned_pdf: bool = False,
    preserve_image_tags: bool = False,
) -> str:
    if source_mode == "ocr":
        policy = (
            "SOURCE QUALITY (OCR): Reconstruct broken line wraps, split words, missing spaces, and "
            "corrupted characters using sentence grammar and surrounding ideas. You may replace wrong "
            "characters/words, insert missing words needed for coherent grammar, and delete unrecoverable "
            "garbage tokens. Never keep visibly broken OCR wording or nonsense words.\n"
        )
    elif source_mode == "native":
        policy = (
            "SOURCE QUALITY (NATIVE PDF): Preserve the author's clear prose and ideas while fixing broken "
            "line wraps, hyphenation, encoding glitches, and spacing artifacts.\n"
        )
    else:
        policy = (
            "SOURCE QUALITY (MIXED NATIVE + OCR): Preserve clean native prose, and reconstruct visibly "
            "fragmented or OCR-damaged passages into fluent, meaningful text using surrounding context—"
            "replacing corrupted words, inserting missing connectors, and deleting unrecoverable noise.\n"
        )

    if text_only_scanned_pdf:
        policy += (
            "ASSETS: Text-only scan mode—no image assets exist. Treat readable figure/caption OCR as normal "
            "text in reading order. Never emit image tags or invent descriptions of unseen visuals.\n"
        )
    elif preserve_image_tags:
        policy += (
            "ASSETS: Preserve every valid source image tag ![...](...) verbatim in source order; never invent new ones.\n"
        )
    return policy


def _noise_removal_policy() -> str:
    return (
        "NOISE & PAGE-CHROME REMOVAL (CRITICAL):\n"
        "- We want ONLY the book's clean, uninterrupted body content and ideas—remove anything disruptive "
        "that does not belong to the author's prose.\n"
        "- Remove ALL page chrome whenever it appears (at page tops, bottoms, or embedded mid-paragraph after "
        "line merging): running headers, running footers, repeated book titles, repeated chapter titles, "
        "repeated author names, standalone page numbers, watermarks, publisher/scanner stamps, and URLs.\n"
        "- Remove ALL `<!-- page N -->` HTML comments from your output (they are location hints only).\n"
        "- Remove ANY stray token, random letter/character cluster, meaningless isolated digit, stray symbol, "
        "or divider artifact that interrupts a sentence and carries no grammatical or informational role in the "
        "surrounding idea—regardless of script or position.\n"
        "- Preserve ALL meaningful numbers, dates, measurements, citations, list numbers, proper names, "
        "acronyms, formulas, and technical terms that belong to the content.\n"
        "- If ANY corrupted word, fragment, or line has no recoverable meaning—regardless of length—drop "
        "the noise cleanly. If its intended meaning IS recoverable from surrounding context, rewrite it "
        "naturally and insert any missing grammatical words needed. Never insert placeholder tags or editorial "
        "notes into the prose.\n"
    )


def _chunk_boundary_policy() -> str:
    return (
        "CHUNK BOUNDARY CONTINUITY (CRITICAL):\n"
        "- You are viewing ONE sequential slice of a larger book. Unseen text may exist immediately before "
        "the start and immediately after the end of this chunk.\n"
        "- If the chunk begins mid-sentence or mid-paragraph, start directly with the cleaned continuation. "
        "Do NOT repeat the read-only previous-chunk tail, and do NOT invent an opening phrase or recap.\n"
        "- If the chunk ends mid-sentence or mid-paragraph, STOP EXACTLY where the source stops. Do NOT "
        "finish the sentence, do NOT guess what comes next, do NOT write a concluding remark, and do NOT "
        "append closing punctuation (such as '.' or '።') to an incomplete clause—the pipeline merges your "
        "output directly with the next chunk.\n"
        "- Preserve every recoverable idea, fact, example, and sequence from the source without summarizing, "
        "reordering ideas, or inventing new factual claims. However, you MUST delete unrecoverable OCR noise, "
        "nonsense tokens, and broken fragments, and you ARE explicitly allowed to create/insert missing "
        "grammatical words needed to restore clear, natural meaning to OCR-damaged sentences.\n"
    )


def _markdown_policy() -> str:
    return (
        "MARKDOWN FORMATTING:\n"
        "- Group related sentences into clean, readable paragraphs with proper punctuation.\n"
        "- Use Markdown structures only when clearly supported by the source: ### for subsection headings, "
        "bullet or numbered lists for enumerated items, > blockquotes for quoted passages, fenced ``` code "
        "blocks for code/commands, Markdown tables for tabular data, and **bold**/*italic* for emphasis.\n"
        "- When layout is uncertain, prefer clean plain paragraphs rather than guessing complex markup.\n"
    )