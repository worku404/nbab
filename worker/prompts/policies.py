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
    return "mixed Amharic and English"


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
    return (
        "LANGUAGE: Mixed Amharic and English. Preserve each title in its original printed language "
        "without translating; repair only clear OCR damage.\n"
    )


def _prose_language_policy(language_mode: str, *, translate_to_amharic: bool = False) -> str:
    if translate_to_amharic:
        return (
            "LANGUAGE & TRANSLATION POLICY (ENGLISH -> AMHARIC):\n"
            "- The source chunk is English. First resolve OCR noise, broken hyphenation, split words, and "
            "unreadable fragments in context, then translate ALL chapter prose into natural, fluent, "
            "idiomatic Amharic (Ethiopic script) with clear paragraph rhythm that is engaging to read.\n"
            "- OUTPUT LANGUAGE FOR THE 'markdown' FIELD: AMHARIC ONLY. It must contain only the Amharic "
            "translation of the source prose. Never include the English original alongside the translation, "
            "before or after it, in parentheses, as a quote, or in side-by-side/line-by-line form. Do not "
            "write bilingual paragraphs or labels such as 'Original:' or 'Translation:'.\n"
            "- Translate every human-readable sentence, subsection heading (###), list item, caption, and "
            "blockquote in 'markdown'; do not leave its English source wording in the output. English may "
            "remain in 'markdown' only when necessary for code/CLI commands, URLs, standard acronyms, proper "
            "names, recognized technical terms, or verbatim image tags.\n"
            "- Preserve every idea, fact, argument, story, and example faithfully without summarizing, "
            "omitting content, or adding outside commentary. Keep the original order and paragraph structure.\n"
            "- CRITICAL PIPELINE RULES FOR TRANSLATION:\n"
            "  * Keep 'source_start' VERBATIM in the original English from the source chunk; it is alignment "
            "metadata, not chapter prose, and must not be copied into 'markdown'.\n"
            "  * Keep 'title' matching the listed English chapter title when opening a listed chapter; the "
            "application displays this title separately, so do not repeat it in 'markdown'.\n"
            "  * Preserve every image tag ![...](...) completely verbatim (do not translate alt text or URL).\n"
        )
    if language_mode == LANGUAGE_AMHARIC:
        return (
            "LANGUAGE POLICY: Primarily Amharic. Produce natural, fluent, correctly spaced Amharic prose. "
            "Keep meaningful English words, sentences, quotations, citations, names, acronyms, and technical "
            "terms in English—do NOT translate them. Remove random Latin-letter or foreign-script clusters "
            "only when context shows they are meaningless OCR/extraction garbage.\n"
        )
    if language_mode == LANGUAGE_ENGLISH:
        return (
            "LANGUAGE POLICY: Primarily English. Produce natural, fluent English prose. Keep intentional "
            "Amharic or foreign words, quotations, names, citations, and terms in their original script. "
            "Remove stray foreign-script or garbled letter clusters only when they are meaningless extraction noise.\n"
        )
    return (
        "LANGUAGE POLICY: Mixed Amharic and English. Clean each passage in its own language without "
        "translating between languages. Remove random stray-script fragments only when they are clearly "
        "meaningless extraction noise.\n"
    )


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
    return (
        "The source book mixes Amharic and English. Ground metadata in the supplied text and populate "
        "both language fields faithfully without inventing details.\n"
    )


def _source_policy(
    source_mode: str,
    *,
    text_only_scanned_pdf: bool = False,
    preserve_image_tags: bool = False,
) -> str:
    if source_mode == "ocr":
        policy = (
            "SOURCE QUALITY (OCR): Reconstruct broken line wraps, split words, missing spaces, and "
            "corrupted characters using sentence grammar and surrounding ideas. Prioritize clear, natural, "
            "uninterrupted prose that faithfully conveys every idea, fact, argument, and example—never keep "
            "visibly broken OCR wording.\n"
        )
    elif source_mode == "native":
        policy = (
            "SOURCE QUALITY (NATIVE PDF): Preserve the author's clear prose and ideas while fixing broken "
            "line wraps, hyphenation, encoding glitches, and spacing artifacts.\n"
        )
    else:
        policy = (
            "SOURCE QUALITY (MIXED NATIVE + OCR): Preserve clean native prose, and reconstruct visibly "
            "fragmented or OCR-damaged passages into fluent, natural text using surrounding context.\n"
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
        "- If a tiny garbled fragment has no recoverable meaning, drop the noise cleanly; never insert "
        "placeholder tags or editorial notes into the prose.\n"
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
        "- Preserve every idea, fact, example, and sequence from the source without summarizing, omitting "
        "content, reordering ideas, or adding outside knowledge.\n"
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
