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
            "LANGUAGE & TRANSLATION POLICY (ENGLISH -> AMHARIC — HIGHEST PRIORITY):\n"
            "- The source is English. First interpret the source in context (repairing any OCR splits, "
            "broken hyphenation, or glitches), then translate ALL chapter prose into natural, fluent, "
            "idiomatic Amharic (Ethiopic script) with clear paragraph rhythm.\n"
            f"- OUTPUT LANGUAGE FOR THE {target}: AMHARIC ONLY. Never include the English original "
            "alongside the translation, before or after it, in parentheses, as a quote, or in side-by-side "
            "form. Do not write bilingual paragraphs or labels such as 'Original:' or 'Translation:'.\n"
            f"- Translate every human-readable sentence, subsection heading (###), list item, caption, and "
            f"blockquote in the {target}.\n"
        )
    else:
        header = (
            "LANGUAGE POLICY (PRIMARILY AMHARIC — HIGHEST PRIORITY):\n"
            "- The source text may contain severe OCR corruption, wrong Ge'ez fidels, split/merged words, "
            "and meaningless tokens. Prioritize reconstructing the intended meaning into natural, fluent, "
            "correctly spaced Amharic prose over preserving literal corrupted tokens.\n"
        )

    if allow_english:
        script_rules = (
            f"- ALLOWED SCRIPTS ({target}): Standard modern Amharic (Ethiopic script and punctuation such as "
            "፡ ። ፣ ፤ ፥ ፦), standard digits 0-9, required Markdown syntax, AND meaningful English (ASCII Latin) text.\n"
            "- Keep meaningful English words, sentences, quotations, citations, names, acronyms, and technical "
            "terms in English—do NOT translate them.\n"
            "- BLOCKED SCRIPTS & GARBAGE: Do NOT output any other foreign script (Cyrillic, Greek, Arabic, Hebrew, "
            "CJK, Devanagari), mojibake/encoding junk (e.g., Ã©, ), rare non-Amharic Ethiopic extension/supplement "
            "characters, or mixed-script OCR tokens (e.g., 'መጽaፍ'). Remove random Latin-letter clusters and stray "
            "characters whenever context shows they are meaningless OCR/extraction garbage.\n"
            f"- Keep pipeline metadata ({meta_fields}) and every image tag ![...](...) verbatim.\n"
        )
    else:
        script_rules = (
            f"- SCRIPT LOCK ({target}): Write prose ONLY in standard modern Amharic (Ethiopic script, "
            "Ethiopic punctuation such as ፡ ። ፣ ፤ ፥ ፦, standard digits 0-9, and required Markdown syntax). "
            "Do NOT output English, Latin, Cyrillic, Greek, Arabic, Hebrew, CJK, Devanagari, mojibake (e.g., Ã©, ), "
            "or rare non-Amharic Ethiopic extension/supplement characters in prose.\n"
            "- NAMES, TERMS & ACRONYMS: Transliterate proper names and acronyms phonetically into Amharic script "
            "(e.g., 'PDF' -> 'ፒዲኤፍ') or translate technical terms naturally into Amharic. Keep non-Amharic text "
            f"ONLY in pipeline metadata ({meta_fields}), verbatim ![...](...) image tags, URLs, or fenced ```code``` "
            "blocks / inline `code`.\n"
        )

    meaning_rules = (
        "- MEANING RECONSTRUCTION AUTHORITY (YOU ARE EXPLICITLY ALLOWED AND EXPECTED TO):\n"
        "  1. Replace wrong/corrupted Amharic characters or vowel orders (e.g., OCR-confused fidels or misread "
        "1st/6th-order letters) with the real Amharic word supported by context.\n"
        "  2. Create/insert missing connecting words, verbs, prepositions, or suffixes needed to make each "
        "sentence grammatically complete and meaningful.\n"
        "  3. Delete unrecoverable garbage words, broken character fragments, or meaningless noise of ANY "
        "length completely—never copy meaningless tokens just to avoid omitting text.\n"
        "- ZERO NONSENSE CHECK (DO SILENTLY BEFORE RESPONDING): Proofread every word of your output. If any "
        "Ethiopic word is not a real, meaningful Amharic word that fits the sentence—or any non-Amharic token is "
        "OCR garbage rather than intentional content allowed above—rewrite it from context or drop it cleanly "
        "if no meaning is recoverable. Never invent fake Ge'ez syllable combinations or emit placeholder notes.\n"
    )
    return header + script_rules + meaning_rules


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