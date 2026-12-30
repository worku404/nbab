"""Prompt message builders for PDF metadata, TOC, structuring, and translation."""

from __future__ import annotations

import json
from typing import Any, Optional, Sequence

from app.services.pdf_jobs import ProcessingMode
from worker.chapters.chapter_contract import ChapterPart
from worker.formatters.segment_markers import (
    format_segment_open_marker,
    segment_format_instruction,
)
from worker.language_detection import LANGUAGE_AMHARIC
from worker.prompts.policies import (
    _amharic_chunk_boundary_policy,
    _amharic_markdown_policy,
    _amharic_noise_removal_policy,
    _amharic_output_contract,
    _amharic_source_policy,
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
    amharic_summarization_chunk_policy,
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
    """Return pure Amharic `(system_instruction, user_prompt)` for chapter part translation."""
    system_instruction = (
        "አንተ የመጽሐፍ ክፍሎችን ከእንግሊዝኛ ወደ አማርኛ የምትተረጉም ባለሙያ ተርጓሚ ነህ።\n"
        "የተሰጠውን የመጽሐፍ ክፍል ወደ ተፈጥሯዊ፣ ግልጽ እና ታማኝ አማርኛ ተርጉም።\n\n"
        + _amharic_output_contract(
            is_translation=True,
            allow_english=True,
            marker_delimited=False,
        )
        + "\nየአሰራር ሕጎች፡\n"
        "- የክፍሉን ወሰን እና ቅደም ተከተል ሳትቀይር ጠብቅ።\n"
        "- የእንግሊዝኛውን ርዕስ ወደ አጭር እና ተፈጥሯዊ የአማርኛ ምዕራፍ ርዕስ ተርጉም።\n"
        "- የጽሑፉን አቀራረብ ምልክቶች (ንዑስ ርዕሶች ###፣ ዝርዝሮች -፣ ሰንጠረዦች |፣ ጥቅሶች >፣ "
        "የኮድ ክፍሎች ```፣ የድረ-ገጽ አድራሻዎች እና የምስል መለያዎች ![...](...)) ሳታበላሽ እንዳሉ ጠብቅ።\n"
        "- ግልጽ ያልሆኑ ቆሻሻ ጽሑፎችን አስወግድ፤ የተዘበራረቁ ዓረፍተ ነገሮችንም በአማርኛ አቀላጥፈህ ጻፍ።\n"
        "- በተሰጠው የተዋቀረ የመልስ ቅርጽ ብቻ መልስ፤ የክፍል መለያውን እና የምንጭ ማረጋገጫውን ሳትቀይር እንዳሉ ገልብጥ፤ "
        "በትርጉም ቦታው ላይ የአማርኛውን ትርጉም ብቻ አስቀምጥ።"
    )
    retry_issue = " ".join(str(retry_reason or "").split())[:500]
    retry_block = (
        f"\nየቀደመው መልስ ስህተት ነበረበት፡ {retry_issue}\n"
        "የተሳሳቱ ወይም የሌላ ቋንቋ ፊደላትንና ያልተተረጎሙ ዓረፍተ ነገሮችን በትክክለኛ አማርኛ አስተካክል፤ "
        "የክፍል መለያውን እና የምንጭ ማረጋገጫውን ሳትቀይር ጠብቅ።\n"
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
        "የሚከተለውን JSON (title_en እና source_text) ወደ ተፈጥሯዊ አማርኛ ተርጉም። "
        "part_id እና source_hashን ሳትቀይር እንዳሉ ገልብጥ፤ title_am እና translationን መልስ።\n"
        + retry_block
        + f"\nየክፍል ቅደም ተከተል፡ {part.part_index} / {part.part_count}\n"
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
    use_amharic_prompt = translate_to_amharic or language_mode == LANGUAGE_AMHARIC

    if use_amharic_prompt:
        return _amharic_structured_chunk_messages(
            chunk_md=chunk_md,
            open_index=open_index,
            window_entries=window_entries,
            chunk_index=chunk_index,
            total_chunks=total_chunks,
            source_mode=source_mode,
            retry_reason=retry_reason,
            text_only_scanned_pdf=text_only_scanned_pdf,
            previous_tail=previous_tail,
            page_hint_slack_pages=page_hint_slack_pages,
            translate_to_amharic=translate_to_amharic,
            is_summarize=is_summarize,
            marker_delimited=marker_delimited,
        )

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
    retry_block = (
        f"\nPREVIOUS RESPONSE ISSUE: {retry_issue}. "
        "Correct it by fixing corrupted tokens and deleting unrecoverable noise—keep all recoverable ideas.\n"
        if retry_issue
        else ""
    )
    tail_block = (
        f'\nREAD-ONLY CONTEXT FROM END OF PREVIOUS CHUNK (for continuity only—DO NOT repeat in output):\n'
        f'"""\n{previous_tail}\n"""\n'
        if previous_tail
        else ""
    )

    if is_summarize:
        task_intro = (
            "You are summarizing and rewriting one sequential chunk from a book onto the Table of "
            "Contents window, focusing on the main ideas within each chapter without collapsing chapters.\n\n"
        )
    else:
        task_intro = (
            "You are cleaning one sequential chunk from a book and mapping its body content onto the Table of Contents window.\n\n"
        )
    body_policy = summarization_chunk_policy() if is_summarize else _markdown_policy()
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
        segment_format_instruction()
        if marker_delimited
        else '8. Return ONLY valid JSON matching: {"segments": [{"chapter_index": integer|null, "title": string, "source_start": string, "markdown": string}]}.'
    )
    system_instruction = (
        task_intro
        + _prose_language_policy(
            language_mode,
            translate_to_amharic=False,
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
        + "7. If the entire chunk contains only droppable front/back matter, page chrome, or unreadable noise, return "
        + (
            f"one empty {format_segment_open_marker(None)} segment envelope.\n"
            if marker_delimited
            else 'one segment with chapter_index = null and markdown = "".\n'
        )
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


def _amharic_structured_chunk_messages(
    *,
    chunk_md: str,
    open_index: Optional[int],
    window_entries: Sequence[Any],
    chunk_index: int,
    total_chunks: int,
    source_mode: str,
    retry_reason: Optional[str],
    text_only_scanned_pdf: bool,
    previous_tail: str,
    page_hint_slack_pages: int,
    translate_to_amharic: bool,
    is_summarize: bool,
    marker_delimited: bool,
) -> tuple[str, str]:
    """Pure Amharic structured chunk builder with zero English words in instructions."""
    window_lines: list[str] = []
    for entry in window_entries:
        if entry.page_hint is not None:
            lo = max(1, entry.page_hint - page_hint_slack_pages)
            hi = entry.page_hint + page_hint_slack_pages
            window_lines.append(f"{entry.index}: {entry.title} (በገጽ {lo}-{hi} አካባቢ የሚጠበቅ)")
        else:
            window_lines.append(f"{entry.index}: {entry.title}")

    open_desc = (
        f"{open_index}"
        if open_index is not None
        else "ምንም (ከምዕራፍ 1 በፊት፤ ከምዕራፍ 1 በፊት ያሉ የመግቢያ ገጾች ባዶ የምዕራፍ ቁጥር ይጠቀማሉ)"
    )
    retry_issue = " ".join(str(retry_reason or "").split())[:500]
    retry_block = (
        f"\nየቀደመው መልስ ስህተት ነበረበት፡ {retry_issue}\n"
        "ያልተተረጎሙ ዓረፍተ ነገሮችን እና የተሳሳቱ የውጭ ቋንቋ ፊደላትን በትክክለኛ አማርኛ አስተካክል፤ "
        "ትርጉም የለሽ ቆሻሻዎችን አስወግድ፤ ሁሉንም ዋና ሐሳቦች ጠብቅ።\n"
        if retry_issue
        else ""
    )
    tail_block = (
        f'\nከቀደመው ቁራጭ መጨረሻ የተወሰደ የቀጣይነት አውድ (ለማንበብ ብቻ — በመልስህ ውስጥ አትድገመው)፡\n'
        f'"""\n{previous_tail}\n"""\n'
        if previous_tail
        else ""
    )

    if is_summarize and translate_to_amharic:
        task_intro = (
            "ከመጽሐፍ የተወሰደውን አንድ ተከታታይ ቁራጭ በተሰጠው የምዕራፍ ዝርዝር ላይ መድበህ፣ "
            "ዋና ዋና ሐሳቦቹን በማጠቃለል ወደ ተፈጥሯዊ አማርኛ ተርጉም።\n\n"
        )
    elif is_summarize:
        task_intro = (
            "ከአማርኛ መጽሐፍ የተወሰደውን አንድ ተከታታይ ቁራጭ በተሰጠው የምዕራፍ ዝርዝር ላይ መድበህ "
            "ዋና ዋና ሐሳቦቹን በንጹሕ አማርኛ አጠቃልለህ ጻፍ።\n\n"
        )
    elif translate_to_amharic:
        task_intro = (
            "ከመጽሐፍ የተወሰደውን አንድ ተከታታይ ቁራጭ አጽድተህ፣ በተሰጠው የምዕራፍ ዝርዝር ላይ መድበህ "
            "ዋናውን ጽሑፍ ወደ ተፈጥሯዊ አማርኛ ተርጉም።\n\n"
        )
    else:
        task_intro = (
            "ከአማርኛ መጽሐፍ የተወሰደውን አንድ ተከታታይ ቁራጭ አጽድተህ በተሰጠው የምዕራፍ ዝርዝር ላይ መድብ።\n\n"
        )

    body_policy = (
        amharic_summarization_chunk_policy()
        if is_summarize
        else _amharic_markdown_policy()
    )
    continuation_rule = (
        "2. አሁን የተከፈተውን ምዕራፍ የሚቀጥል ጽሑፍ የተከፈተውን የምዕራፍ ቁጥር ይጠቀማል፤ "
        "የSOURCE_START መስመሩን አትጨምር።\n"
        if marker_delimited
        else '2. አሁን የተከፈተውን ምዕራፍ የሚቀጥል ጽሑፍ chapter_index = open_index፣ title = ""፣ source_start = "" ይጠቀማል።\n'
    )
    chapter_start_rule = (
        "4. በዝርዝሩ ውስጥ ያለ አዲስ ምዕራፍ ሲጀምር የምዕራፍ ቁጥሩን እና ከምንጩ የተወሰደ አጭር ጥቅስ በSOURCE_START መስመር ውስጥ አስቀምጥ። "
        "የምዕራፉን ርዕስ በዋናው ጽሑፍ አናት ላይ አትድገም።\n"
        if marker_delimited
        else "4. በዝርዝሩ ውስጥ ያለ አዲስ ምዕራፍ ሲጀምር chapter_index፣ የተሰጠውን title እና ከምንጩ የተወሰደ አጭር source_start ጥቅስ አስቀምጥ። "
        "የምዕራፉን ርዕስ ወይም የምዕራፍ መለያ በዋናው ጽሑፍ አናት ላይ አትድገም።\n"
    )
    output_format_rule = (
        segment_format_instruction()
        if marker_delimited
        else "8. በተሰጠው የተዋቀረ የመልስ ቅርጽ ብቻ መልስ።"
    )
    empty_rule = (
        f"7. ሙሉው ቁራጭ መወገድ ያለበት የገጽ ቆሻሻ ወይም የመግቢያ/መደምደሚያ ገጽ ብቻ ከሆነ አንድ ባዶ {format_segment_open_marker(None)} ክፍል መልስ።\n"
        if marker_delimited
        else '7. ሙሉው ቁራጭ መወገድ ያለበት የገጽ ቆሻሻ ወይም የመግቢያ/መደምደሚያ ገጽ ብቻ ከሆነ chapter_index = null እና markdown = "" ያለው አንድ ክፍል መልስ።\n'
    )

    system_instruction = (
        task_intro
        + _amharic_output_contract(
            is_translation=translate_to_amharic,
            allow_english=True,
            marker_delimited=marker_delimited,
        )
        + "\n"
        + _amharic_source_policy(
            source_mode,
            text_only_scanned_pdf=text_only_scanned_pdf,
            preserve_image_tags=not text_only_scanned_pdf,
        )
        + "\n"
        + _amharic_noise_removal_policy(is_translation=translate_to_amharic)
        + "\n"
        + _amharic_chunk_boundary_policy()
        + "\n"
        + body_policy
        + "\nየምዕራፍ ምደባ እና የመልስ ቅርጽ፡\n"
        "1. ከታች በተሰጠው የተፈቀደ የምዕራፍ ዝርዝር መሠረት ክፍሎችን መድብ። የምዕራፍ ርዕሶች ቢቆራረጡም ወይም ቢጠፉም "
        "የሐሳብ ለውጥን እና የምዕራፍ ቅደም ተከተልን አብረህ ተጠቀም።\n"
        + continuation_rule
        + "3. በየገጹ የሚደገም ራስጌ፣ የደራሲ ስም ወይም ማጣቀሻ አዲስ ምዕራፍ አይደለም። በመጽሐፉ መካከል ጥርጣሬ ካለ "
        "አዲስ ክፍል ከመፍጠር ይልቅ የተከፈተውን ምዕራፍ ቀጥል።\n"
        + chapter_start_rule
        + "5. የምዕራፍ ቁጥሮች ሁልጊዜ በቅደም ተከተል የሚጨምሩ ወይም ተመሳሳይ እና በተፈቀደው ዝርዝር ውስጥ ያሉ መሆን አለባቸው።\n"
        "6. ከምዕራፍ 1 በፊት ያሉ የመግቢያ ገጾች (ሽፋን፣ የቅጂ መብት፣ መታሰቢያ፣ መቅድም፣ ማውጫ) እና ከመጨረሻው ምዕራፍ "
        "በኋላ ያሉ ተጨማሪ ገጾች chapter_index = null ይሆናሉ። በምዕራፎች መካከል ያለ ጽሑፍ ግን ሁልጊዜ የተከፈተው ምዕራፍ አካል ነው።\n"
        + empty_rule
        + output_format_rule
    )

    user_prompt = (
        f"ቁራጭ {chunk_index + 1} ከ {total_chunks}\n"
        f"አሁን የተከፈተው ምዕራፍ ቁጥር፡ {open_desc}\n"
        "የተፈቀደ የምዕራፍ ዝርዝር፡\n"
        + "\n".join(window_lines)
        + tail_block
        + retry_block
        + f"\nዋናው የምንጭ ጽሑፍ፡\n{chunk_md}"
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


def translate_toc_titles_messages(
    entries: Sequence[Any],
    *,
    retry_reason: Optional[str] = None,
) -> tuple[str, str]:
    """Return pure Amharic `(system_instruction, user_prompt)` for sidebar TOC titles."""
    lines = [f"{entry.index}: {entry.title}" for entry in entries]
    system_instruction = (
        "አንተ የመጽሐፍ ምዕራፍ ርዕሶችን ወደ አማርኛ የምትተረጉም ባለሙያ ተርጓሚ ነህ።\n"
        "የተሰጡህን የመጽሐፍ ምዕራፍ ርዕሶች ለመጽሐፍ ማውጫ ዝርዝር የሚሆን አጭር፣ ግልጽ እና ተፈጥሯዊ አማርኛ አድርገህ ተርጉም።\n\n"
        "መመሪያዎች፡\n"
        "1. በተሰጠው የተዋቀረ የመልስ ቅርጽ መሠረት የእያንዳንዱን ምዕራፍ ተራ ቁጥር እና የተተረጎመውን የአማርኛ ርዕስ ብቻ መልስ።\n"
        "2. በግብዓቱ ውስጥ ያሉትን ሁሉንም ተራ ቁጥሮች ሳትዘልል እና ቅደም ተከተላቸውን ሳትቀይር አስቀምጥ።\n"
        "3. ርዕሶቹን በንጹሕ እና ተፈጥሯዊ የአማርኛ ፊደላት ጻፍ። ለምሳሌ፦ «መግቢያ»፣ «ዲዛይን፣ አስተማማኝነት እና ደህንነት»፣ "
        "«የመሳሪያ ምሳሌዎች እና መገናኛዎች»።\n"
        "4. በርዕሱ ውስጥ የተለመዱ ዓለም አቀፍ የቴክኒክ ምሕጻረ ቃላት ወይም የምርት ስሞች ካሉ በግድ ፊደላቸውን ለመቀየር አትጨነቅ፤ "
        "እንዳሉ ማቆየት ትችላለህ። ቀሪውን ርዕስ ግን ሙሉ በሙሉ ወደ አማርኛ ተርጉም።\n"
        "5. ለቁጥሮች መደበኛ አሃዞችን (0-9) ብቻ ተጠቀም።\n"
        "6. ሁሉንም የአማርኛ ቃላት ከመጀመሪያው ፊደል እስከ መጨረሻው በንጹሕ የኢትዮጵያ ፊደላት ብቻ ጻፍ።\n"
        "7. የተበላሸ ወይም ግልጽ ያልሆነ ርዕስ ካጋጠመህ የተበላሸውን ጽሑፍ ሳትገለብጥ ከአውዱ በመነሳት ትክክለኛና ተፈጥሯዊ የአማርኛ ርዕስ ጻፍ።"
    )
    retry_issue = " ".join(str(retry_reason or "").split())[:500]
    retry_block = (
        f"የቀደመው መልስ ስህተት ነበረበት፡ {retry_issue}\n"
        "ሁሉንም ርዕሶች በንጹሕ አማርኛ አስተካክለህ መልስ።\n\n"
        if retry_issue
        else ""
    )
    user_prompt = retry_block + "የሚተረጎሙ የምዕራፍ ርዕሶች፡\n" + "\n".join(lines)
    return system_instruction, user_prompt