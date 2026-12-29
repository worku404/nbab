"""Prompt message builders for PDF metadata, TOC, structuring, and translation."""

from __future__ import annotations

import json
from typing import Any, Optional, Sequence

from app.services.pdf_jobs import ProcessingMode
from worker.chapters.chapter_contract import ChapterPart
from worker.language_detection import LANGUAGE_AMHARIC
from worker.prompts.policies import (
    _amharic_output_contract,
    _chunk_boundary_policy,
    _language_name,
    _markdown_policy,
    _metadata_language_policy,
    _noise_removal_policy,
    _prose_language_policy,
    _source_policy,
    _toc_language_policy,
)
from worker.prompts.summarization import (
    summarization_chunk_policy,
    validate_processing_mode,
)

MAX_METADATA_EXCERPT_CHARS = 12_000


def metadata_messages(
    opening_markdown: str,
    pdf_meta: dict[str, Any],
    language_mode: str,
    source_mode: str,
) -> tuple[str, str]:
    """Return `(system_instruction, user_prompt)` for book metadata extraction."""
    system_instruction = (
        "Prepare accurate display metadata for an uploaded book in a bilingual Amharic/English reading app.\n"
        f"Detected primary language: {_language_name(language_mode)}. Source type: {source_mode}.\n"
        + _metadata_language_policy(language_mode)
        + _source_policy(source_mode)
        + "Use the printed title and author when present. Ignore OCR garbage, running headers, page numbers, "
        "and publisher stamps. Repair broken OCR using context; do not output nonsense Amharic words, stray "
        "foreign scripts, or invent unsupported facts.\n"
        "Return ONLY valid JSON matching the supplied schema:\n"
        "- title_en: English title (translate or transliterate if Amharic-only)\n"
        "- title_am: Amharic title (keep original if Amharic, or translate naturally into Ethiopic script)\n"
        "- author_en: Author name in English, or empty string if absent\n"
        "- author_am: Author name transliterated into Amharic (Ethiopic script only), or empty string if absent\n"
        "- description_en: 2-sentence description in English grounded in the opening text\n"
        "- description_am: 2-sentence description in clean, meaningful Amharic (Ethiopic script; no garbage tokens) grounded in the opening text\n"
        '- languages: ["am"], ["en"], or ["am", "en"] reflecting the book\'s actual language(s)\n'
        '- chapter_label_en: "Chapter" or "Topic"\n'
        '- chapter_label_am: "ምዕራፍ" or "ርዕስ"'
    )
    user_prompt = (
        f"PDF Metadata: {json.dumps(pdf_meta, ensure_ascii=False)}\n\n"
        f"Opening Text:\n{opening_markdown[:MAX_METADATA_EXCERPT_CHARS]}"
    )
    return system_instruction, user_prompt


def toc_messages(
    toc_pages_md: str,
    language_mode: str,
    source_mode: str,
    retry_reason: Optional[str] = None,
) -> tuple[str, str]:
    """Return `(system_instruction, user_prompt)` for printed TOC extraction."""
    system_instruction = (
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
        "9. Return entries in printed reading order. If no printed TOC appears in these pages, return []."
    )
    retry_note = (
        f"PREVIOUS ATTEMPT ISSUE:\n{retry_reason}\n"
        "Fix this issue and return strictly valid JSON matching the schema.\n\n"
        if retry_reason
        else ""
    )
    user_prompt = f"{retry_note}Preview Pages:\n{toc_pages_md[:24000]}"
    return system_instruction, user_prompt


def toc_prompt(
    toc_pages_md: str,
    language_mode: str,
    source_mode: str,
    retry_reason: Optional[str] = None,
) -> str:
    sys_msg, user_msg = toc_messages(toc_pages_md, language_mode, source_mode, retry_reason=retry_reason)
    return f"{sys_msg}\n\n{user_msg}"


def heading_selection_messages(
    candidates: Sequence[dict[str, Any]],
    total_pages: int,
    language_mode: str,
    source_mode: str,
) -> tuple[str, str]:
    """Return `(system_instruction, user_prompt)` for heading-based TOC inference."""
    lines = [
        f"page {candidate['page']} ({candidate.get('kind', 'heading')}): {candidate['text']}"
        for candidate in candidates[:140]
    ]
    system_instruction = (
        f"This {total_pages}-page book has no printed Table of Contents.\n"
        f"Detected primary language: {_language_name(language_mode)}. Source type: {source_mode}.\n"
        + _toc_language_policy(language_mode)
        + "Select ONLY true top-level chapters or major sections that form clean reading divisions from the supplied list.\n"
        "Rules:\n"
        "1. Return ONLY a JSON array of objects with 'label', 'title', and 'page' (exact PDF page integer from the list).\n"
        "2. Keep each selected heading in its original language; repair only clear OCR damage without translating.\n"
        "3. Exclude running headers, repeated book titles, author names, minor subsections, exercises, figure "
        "captions, and front matter (Cover, Copyright, Preface, Foreword, Dedication).\n"
        "4. Keep entries in strictly ascending page order.\n"
        "5. If no clear top-level chapters appear in the list, return []."
    )
    user_prompt = "Candidate Headings:\n" + "\n".join(lines)
    return system_instruction, user_prompt


def heading_selection_prompt(
    candidates: Sequence[dict[str, Any]],
    total_pages: int,
    language_mode: str,
    source_mode: str,
) -> str:
    sys_msg, user_msg = heading_selection_messages(candidates, total_pages, language_mode, source_mode)
    return f"{sys_msg}\n\n{user_msg}"


def amharic_translation_part_messages(
    part: ChapterPart,
    *,
    retry_reason: Optional[str] = None,
) -> tuple[str, str]:
    system_instruction = (
        "Translate finalized English source text into fluent, meaningful, faithful Amharic.\n"
        + _amharic_output_contract(
            is_translation=True,
            allow_english=False,  # Ethiopic-only prose in English -> Amharic translation mode
            marker_delimited=False,
        )
        + "\nPIPELINE CONTRACT:\n"
        "- The supplied part identity and boundaries are authoritative: do not classify, merge, "
        "or split chapters or parts.\n"
        "- Translate title_en into a concise, faithful, Ethiopic-only Amharic chapter title (title_am).\n"
        "- Do not summarize or drop recoverable ideas; you may delete unrecoverable OCR noise in the "
        "source and insert missing Amharic words required for natural grammar and meaning.\n"
        "- Preserve Markdown structure, fenced/inline code, URLs, and image tags ![...](...) verbatim.\n"
        "- Return only the requested JSON object, copy part_id and source_hash exactly, and put only "
        "the Amharic body translation in translation."
    )
    retry_issue = " ".join(str(retry_reason or "").split())[:500]
    retry_block = (
        f"\nThe previous response failed validation: {retry_issue}\n"
        "Replace every invalid character/word with inferred, meaningful Amharic (or delete "
        "unrecoverable noise), preserve all recoverable ideas, and keep the same part_id and source_hash.\n"
        if retry_issue
        else ""
    )
    payload = json.dumps(
        {
            "part_id": part.part_id,
            "source_hash": part.source_hash,
            "title_en": part.title_en,
            "part_index": part.part_index,
            "part_count": part.part_count,
            "source_text": part.source_markdown,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )
    user_prompt = (
        "Translate title_en and source_text in this finalized chapter part. Return title_am and translation.\n"
        + retry_block
        + "\nSOURCE PART JSON:\n"
        + payload
    )
    return system_instruction, user_prompt


def structured_chunk_messages(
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
    translate_to_amharic: bool = False,
    processing_mode: str = ProcessingMode.STANDARD,
    marker_delimited: bool = False,
) -> tuple[str, str]:
    """Return `(system_instruction, user_prompt)` separating policy rules from chunk text."""
    mode = validate_processing_mode(processing_mode)
    is_summarize = mode == ProcessingMode.SUMMARIZE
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
    retry_issue = " ".join(str(retry_reason or "").split())[:500]
    if retry_issue:
        if translate_to_amharic:
            retry_guidance = (
                "Correct it by replacing invalid/non-Amharic or nonsense tokens with inferred, "
                "meaningful Amharic (Ethiopic script only) and deleting unrecoverable noise—keep all "
                "recoverable ideas."
            )
        elif language_mode == LANGUAGE_AMHARIC:
            retry_guidance = (
                "Correct it by replacing corrupted/nonsense tokens with inferred, meaningful Amharic, "
                "preserving intentional English words/names/citations/terms, and deleting unrecoverable "
                "noise—keep all recoverable ideas."
            )
        else:
            retry_guidance = (
                "Correct it by fixing corrupted tokens and deleting unrecoverable noise—keep all "
                "recoverable ideas."
            )
        retry_block = f"\nPREVIOUS RESPONSE ISSUE: {retry_issue}. {retry_guidance}\n"
    else:
        retry_block = ""

    tail_block = (
        f'\nREAD-ONLY CONTEXT FROM END OF PREVIOUS CHUNK (for continuity only—DO NOT repeat in output):\n'
        f'"""\n{previous_tail}\n"""\n'
        if previous_tail
        else ""
    )

    if is_summarize and translate_to_amharic:
        task_intro = (
            "You are summarizing and rewriting one sequential English chunk from a book onto the "
            "Table of Contents window, focusing on the main ideas per chapter and translating the "
            "summarized body content into fluent Amharic.\n\n"
        )
    elif is_summarize:
        task_intro = (
            "You are summarizing and rewriting one sequential chunk from a book onto the Table of "
            "Contents window, focusing on the main ideas within each chapter without collapsing chapters.\n\n"
        )
    elif translate_to_amharic:
        task_intro = (
            "You are cleaning one sequential English chunk from a book, mapping it onto the Table of Contents window, "
            "and translating its cleaned body content into fluent Amharic.\n\n"
        )
    else:
        task_intro = (
            "You are cleaning one sequential chunk from a book and mapping its body content onto the Table of Contents window.\n\n"
        )
    body_policy = (
        summarization_chunk_policy()
        if is_summarize
        else _markdown_policy()
    )
    continuation_rule = (
        "2. Text continuing the currently open chapter uses a segment for open_index and omits the SOURCE_START marker.\n"
        if marker_delimited
        else '2. Text continuing the currently open chapter uses chapter_index = open_index, title = "", source_start = "".\n'
    )
    chapter_start_rule = (
        "4. When a listed chapter begins, emit a segment for its listed chapter_index and a short verbatim source quote in the SOURCE_START marker. The stored title comes from the TOC; do not repeat it in the body.\n"
        if marker_delimited
        else "4. When a listed chapter begins, emit a new segment with its listed chapter_index, its listed title, and a short verbatim source_start quote from the chunk. Do NOT repeat the chapter title or a 'Chapter N' / 'ምዕራፍ N' label at the top of markdown (the app displays the stored title).\n"
    )
    output_format_rule = (
        "8. Return ONLY plain Markdown segment envelopes, with no JSON, code fences, or commentary. For each segment use exactly:\n"
        '<<<SEGMENT chapter_index="1">>>\n<<<SOURCE_START>>>short exact source quote<<<END_SOURCE_START>>>\n'
        "Markdown body\n<<<END_SEGMENT>>>. Omit the SOURCE_START line for a continuation of the open chapter and for chapter_index=null. Use chapter_index=null for droppable matter. Emit one complete envelope per segment, including an empty null segment when the chunk is entirely droppable."
        if marker_delimited
        else '8. Return ONLY valid JSON matching: {"segments": [{"chapter_index": integer|null, "title": string, "source_start": string, "markdown": string}]}.'
    )
    system_instruction = (
        task_intro
        + _prose_language_policy(
            language_mode,
            translate_to_amharic=translate_to_amharic,
            marker_delimited=marker_delimited,
        )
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
        + body_policy
        + "\nCHAPTER MAPPING & OUTPUT FORMAT:\n"
        "1. Use the Allowed TOC Chapter Window below to assign segments. OCR may distort, wrap, or omit printed "
        "chapter headings—use wording, topic shift, and TOC order together.\n"
        + continuation_rule
        + "3. A repeated running header, author line, or cross-reference is NOT a new chapter. When uncertain mid-book, "
        + "continue the open chapter instead of inventing a split.\n"
        + chapter_start_rule
        + "5. Keep chapter_index values strictly non-decreasing and within the Allowed TOC Chapter Window.\n"
        + "6. Front matter BEFORE Chapter 1 (cover, title page, copyright, dedication, preface, foreword, TOC) and back "
        + "matter AFTER the final chapter (index, ads, colophon) MUST use chapter_index = null. Mid-book text between "
        + "chapters belongs to the open chapter, never null.\n"
        + '7. If the entire chunk contains only droppable front/back matter, page chrome, or unreadable noise, return '
        + ('one empty null segment envelope.\n' if marker_delimited else 'one segment with chapter_index = null and markdown = "".\n')
        + output_format_rule
    )

    user_prompt = (
        f"Chunk {chunk_index + 1} of {total_chunks}\n"
        f"Open chapter index: {open_desc}\n"
        "Allowed TOC Chapter Window:\n"
        + "\n".join(window_lines)
        + tail_block
        + retry_block
        + f"\nSource Chunk:\n{chunk_md}"
    )
    return system_instruction, user_prompt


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
    translate_to_amharic: bool = False,
    processing_mode: str = ProcessingMode.STANDARD,
    marker_delimited: bool = False,
) -> str:
    sys_msg, user_msg = structured_chunk_messages(
        chunk_md=chunk_md,
        open_index=open_index,
        window_entries=window_entries,
        chunk_index=chunk_index,
        total_chunks=total_chunks,
        language_mode=language_mode,
        source_mode=source_mode,
        retry_reason=retry_reason,
        text_only_scanned_pdf=text_only_scanned_pdf,
        previous_tail=previous_tail,
        page_hint_slack_pages=page_hint_slack_pages,
        translate_to_amharic=translate_to_amharic,
        processing_mode=processing_mode,
        marker_delimited=marker_delimited,
    )
    return f"{sys_msg}\n\n{user_msg}"


def translate_toc_titles_messages(entries: Sequence[Any]) -> tuple[str, str]:
    """Return `(system_instruction, user_prompt)` to translate TOC sidebar titles to Amharic."""
    lines = [f"{entry.index}: {entry.title}" for entry in entries]
    system_instruction = (
        "Translate each English book chapter title into concise, natural, meaningful Amharic "
        "(Ethiopic script ONLY) for a chapter navigation sidebar.\n"
        "Rules:\n"
        "1. Return ONLY a JSON array of objects with 'index' (integer) and 'title_am' (non-empty string).\n"
        "2. Preserve every index from the input list without adding, omitting, or reordering entries.\n"
        "3. Use standard Amharic Ethiopic script only—zero Latin/English or foreign letters in 'title_am'. "
        "Transliterate proper names and acronyms phonetically into Amharic script.\n"
        "4. Infer the true meaning of any OCR-damaged source title; never emit nonsense words or fake fidels."
    )
    user_prompt = "Chapter Titles:\n" + "\n".join(lines)
    return system_instruction, user_prompt