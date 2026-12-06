"""Gemini prompt builders and structured response schemas for PDF Stage 5.

Prompt policy is composed from the document's detected language and extraction
source type. API transport and response parsing stay in gemini_client.
"""

from __future__ import annotations

import json
from typing import Any, Optional, Sequence

from worker.language_detection import (
    LANGUAGE_AMHARIC,
    LANGUAGE_ENGLISH,
    LANGUAGE_MIXED,
)


METADATA_SCHEMA: dict = {
    "type": "OBJECT",
    "properties": {
        "title_en": {"type": "STRING"},
        "title_am": {"type": "STRING"},
        "author_en": {"type": "STRING"},
        "author_am": {"type": "STRING"},
        "description_en": {"type": "STRING"},
        "description_am": {"type": "STRING"},
        "languages": {"type": "ARRAY", "items": {"type": "STRING"}},
        "chapter_label_en": {"type": "STRING"},
        "chapter_label_am": {"type": "STRING"},
    },
    "required": [
        "title_en",
        "title_am",
        "author_en",
        "author_am",
        "description_en",
        "description_am",
        "languages",
        "chapter_label_en",
        "chapter_label_am",
    ],
}

TOC_EXTRACTION_SCHEMA: dict = {
    "type": "ARRAY",
    "items": {
        "type": "OBJECT",
        "properties": {
            "label": {"type": "STRING"},
            "title": {"type": "STRING"},
            "page": {"type": "INTEGER", "nullable": True},
        },
        "required": ["label", "title", "page"],
    },
}

STRUCTURED_CHUNK_SCHEMA: dict = {
    "type": "OBJECT",
    "properties": {
        "segments": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "chapter_index": {"type": "INTEGER", "nullable": True},
                    "title": {"type": "STRING"},
                    "source_start": {"type": "STRING"},
                    "markdown": {"type": "STRING"},
                },
                "required": ["chapter_index", "title", "source_start", "markdown"],
            },
        }
    },
    "required": ["segments"],
}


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


def _prose_language_policy(language_mode: str) -> str:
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


def metadata_prompt(
    front_matter_md: str,
    pdf_meta: dict[str, Any],
    language_mode: str,
    source_mode: str,
) -> str:
    return (
        "Prepare accurate display metadata for an uploaded book in a bilingual Amharic/English reading app.\n"
        f"Detected primary language: {_language_name(language_mode)}. Source type: {source_mode}.\n"
        + _metadata_language_policy(language_mode)
        + _source_policy(source_mode)
        + "Use the printed title and author when present. Ignore OCR garbage, running headers, page numbers, "
        "and publisher stamps. Do not confuse the book's topic with its title or invent unsupported facts.\n"
        "Return ONLY valid JSON matching the supplied schema:\n"
        "- title_en: English title (translate or transliterate if Amharic-only)\n"
        "- title_am: Amharic title (keep original if Amharic, or translate naturally)\n"
        "- author_en: Author name in English, or empty string if absent\n"
        "- author_am: Author name in Amharic, or same as author_en\n"
        "- description_en: 2-sentence description in English grounded in the opening text\n"
        "- description_am: 2-sentence description in Amharic grounded in the opening text\n"
        '- languages: ["am"], ["en"], or ["am", "en"] reflecting the book\'s actual language(s)\n'
        '- chapter_label_en: "Chapter" or "Topic"\n'
        '- chapter_label_am: "ምዕራፍ" or "ርዕስ"\n\n'
        f"PDF Metadata: {json.dumps(pdf_meta, ensure_ascii=False)}\n\n"
        f"Opening Text:\n{front_matter_md[:12000]}"
    )


def toc_prompt(
    toc_pages_md: str,
    language_mode: str,
    source_mode: str,
    retry_reason: Optional[str] = None,
) -> str:
    retry_note = (
        f"\nPREVIOUS ATTEMPT ISSUE:\n{retry_reason}\n"
        "Fix this issue and return strictly valid JSON matching the schema.\n"
        if retry_reason
        else ""
    )
    return (
        "You are inspecting extracted text from a PDF's opening pages (or closing pages for back-of-book TOCs).\n"
        "Locate the printed Table of Contents anywhere in these pages and extract ONLY its top-level chapter entries.\n"
        + _toc_language_policy(language_mode)
        + _source_policy(source_mode)
        + "Rules:\n"
        "1. Return ONLY a JSON array of objects with 'label', 'title', and 'page'.\n"
        "2. Inspect all supplied pages. Extract only contents rows; ignore running headers, page chrome, and body prose.\n"
        "3. Repair distorted OCR in a chapter title when the printed wording is clear from context. Never invent "
        "titles or return empty titles. If fewer than two genuine chapter rows exist, return [].\n"
        "4. Extract top-level chapters only—exclude indented or decimal-numbered subsections (e.g. 1.1, 1.2).\n"
        "5. Use chapter labels, numbering, grouping, and page progression together to separate chapters from subsections.\n"
        "6. Put structural labels (e.g. 'Chapter 1', 'ምዕራፍ 1') in 'label' and the descriptive heading in 'title'.\n"
        "7. 'page' is the printed starting page integer, or null if illegible.\n"
        "8. Exclude front-matter items (Cover, Copyright, Dedication, Preface, Foreword, Table of Contents).\n"
        "9. Return entries in printed reading order. If no printed TOC appears in these pages, return [].\n"
        f"{retry_note}\nPreview Pages:\n{toc_pages_md[:24000]}"
    )


def heading_selection_prompt(
    candidates: Sequence[dict[str, Any]],
    total_pages: int,
    language_mode: str,
    source_mode: str,
) -> str:
    lines = [
        f"page {candidate['page']} ({candidate.get('kind', 'heading')}): {candidate['text']}"
        for candidate in candidates[:140]
    ]
    return (
        f"This {total_pages}-page book has no printed Table of Contents.\n"
        f"Detected primary language: {_language_name(language_mode)}. Source type: {source_mode}.\n"
        + _toc_language_policy(language_mode)
        + "Below are candidate headings extracted in reading order with their physical PDF page numbers.\n"
        "Select ONLY true top-level chapters or major sections that form clean reading divisions.\n"
        "Rules:\n"
        "1. Return ONLY a JSON array of objects with 'label', 'title', and 'page' (exact PDF page integer from the list).\n"
        "2. Keep each selected heading in its original language; repair only clear OCR damage without translating.\n"
        "3. Exclude running headers, repeated book titles, author names, minor subsections, exercises, figure "
        "captions, and front matter (Cover, Copyright, Preface, Foreword, Dedication).\n"
        "4. Keep entries in strictly ascending page order.\n"
        "5. If no clear top-level chapters appear in the list, return [].\n\n"
        "Candidate Headings:\n" + "\n".join(lines)
    )


def structured_chunk_prompt(
    *,
    chunk_md: str,
    open_index: Optional[int],
    window_entries: Sequence[Any],
    chunk_index: int,
    total_chunks: int,
    language_mode: str,
    source_mode: str,
    retry_reason: Optional[str] = None,
    text_only_scanned_pdf: bool = False,
    previous_tail: str = "",
    page_hint_slack_pages: int = 3,
) -> str:
    window_lines: list[str] = []
    for entry in window_entries:
        if entry.page_hint is not None:
            lo = max(1, entry.page_hint - page_hint_slack_pages)
            hi = entry.page_hint + page_hint_slack_pages
            window_lines.append(
                f"{entry.index}: {entry.title} (expected near PDF pages {lo}-{hi}; soft hint only)"
            )
        else:
            window_lines.append(f"{entry.index}: {entry.title}")

    open_desc = (
        f"{open_index}"
        if open_index is not None
        else "None (before Chapter 1 starts; pre-Chapter-1 front matter must use chapter_index = null)"
    )
    retry_block = (
        f"\nPREVIOUS RESPONSE FAILED VALIDATION:\n{retry_reason}\n"
        "Fix this exact problem while obeying all rules.\n"
        if retry_reason
        else ""
    )
    tail_block = (
        f'\nREAD-ONLY CONTEXT FROM END OF PREVIOUS CHUNK (for continuity only—DO NOT repeat in output):\n'
        f'"""\n{previous_tail}\n"""\n'
        if previous_tail
        else ""
    )

    return (
        "You are cleaning one sequential chunk from a book and mapping its body content onto the Table of Contents window.\n\n"
        + _prose_language_policy(language_mode)
        + _source_policy(
            source_mode,
            text_only_scanned_pdf=text_only_scanned_pdf,
            preserve_image_tags=not text_only_scanned_pdf,
        )
        + "\n"
        + _noise_removal_policy()
        + "\n"
        + _chunk_boundary_policy()
        + "\n"
        + _markdown_policy()
        + "\nCHAPTER MAPPING & OUTPUT SCHEMA:\n"
        "1. Use the Allowed TOC Chapter Window below to assign segments. OCR may distort, wrap, or omit printed "
        "chapter headings—use wording, topic shift, and TOC order together.\n"
        '2. Text continuing the currently open chapter uses chapter_index = open_index, title = "", source_start = "".\n'
        "3. A repeated running header, author line, or cross-reference is NOT a new chapter. When uncertain mid-book, "
        "continue the open chapter instead of inventing a split.\n"
        "4. When a listed chapter begins, emit a new segment with its listed chapter_index, its listed title, and a "
        "short verbatim source_start quote from the chunk. Do NOT repeat the chapter title or a 'Chapter N' / 'ምዕራፍ N' "
        "label at the top of markdown (the app displays the stored title).\n"
        "5. Keep chapter_index values strictly non-decreasing and within the Allowed TOC Chapter Window.\n"
        "6. Front matter BEFORE Chapter 1 (cover, title page, copyright, dedication, preface, foreword, TOC) and back "
        "matter AFTER the final chapter (index, ads, colophon) MUST use chapter_index = null. Mid-book text between "
        "chapters belongs to the open chapter, never null.\n"
        '7. If the entire chunk contains only droppable front/back matter, page chrome, or unreadable noise, return '
        'one segment with chapter_index = null and markdown = "".\n'
        '8. Return ONLY valid JSON matching: {"segments": [{"chapter_index": integer|null, "title": string, '
        '"source_start": string, "markdown": string}]}.\n\n'
        f"Chunk {chunk_index + 1} of {total_chunks}\n"
        f"Open chapter index: {open_desc}\n"
        "Allowed TOC Chapter Window:\n"
        + "\n".join(window_lines)
        + tail_block
        + retry_block
        + f"\nSource Chunk:\n{chunk_md}"
    )