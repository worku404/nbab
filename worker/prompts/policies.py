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
    allow_english: bool = True,
    marker_delimited: bool = False,
) -> str:
    """Pure Amharic output contract with zero English leakage or negative script priming."""
    target = "segment body" if marker_delimited else "ዋናው ጽሑፍ"
    if is_translation:
        script_rule = (
            "- ሆኖም ዓለም አቀፍ የቴክኒክ ምሕጻረ ቃላትን፣ የኮምፒውተር መለኪያዎችን፣ የምርት ስሞችን፣ የፕሮግራም ኮዶችን እና "
            "የድረ-ገጽ አድራሻዎችን በግድ ወደ አማርኛ ፊደል ለመቀየር አትጨነቅ፤ እንዳሉ ማቆየት ትችላለህ።\n"
            if allow_english
            else "- የምርት ስሞችን፣ ቃላትን እና ምሕጻረ ቃላትን በተፈጥሯዊ አማርኛ ወይም በኢትዮጵያ ፊደላት ጻፍ።\n"
        )
        return (
            "የቋንቋ እና የትርጉም ዓላማ፡\n"
            f"የተሰጠውን {target} ሙሉ በሙሉ ወደ ተፈጥሯዊ፣ ግልጽ እና ለአንባቢ የሚመች አማርኛ (የኢትዮጵያ ፊደላት) ተርጉም።\n"
            "አንድ የአማርኛ ደራሲ ተመሳሳዩን ሐሳብ ለአማርኛ አንባቢዎች በግልጽ እንደሚያስረዳው አድርገህ ጻፍ።\n"
            "የፊደል እና የቴክኒክ ቃላት አጠቃቀም፡\n"
            "- ሁሉንም ዓረፍተ ነገሮች፣ ማብራሪያዎች፣ ንዑስ ርዕሶች፣ ዝርዝሮች እና የሰንጠረዥ ጽሑፎች በተፈጥሯዊ አማርኛ ተርጉመህ ጻፍ።\n"
            "- ሙሉ የእንግሊዝኛ ዓረፍተ ነገሮችን ወይም የተለመዱ የእንግሊዝኛ ቃላትን ሳትተረጉም አታስቀር።\n"
            + script_rule
            + "- ለቁጥሮች፣ ለምዕራፍ ቁጥሮች እና ለሰንጠረዥ ቁጥሮች መደበኛ አሃዞችን (0-9) እንዲሁም የአማርኛ ሥርዓተ ነጥቦችን (። ፣ ፤ ፥ ፦) ተጠቀም።\n"
            "- ሁሉንም የጽሑፍ ቃላት፣ ርዕሶች እና የሰንጠረዥ ሕዋሶች ከመጀመሪያው ፊደል እስከ መጨረሻው በንጹሕ የኢትዮጵያ ፊደላት ብቻ ጻፍ።\n"
            "የአርትዖት ነፃነት፡\n"
            "- የተበላሸ፣ ግልጽ ያልሆነ ወይም ለመተርጎም አስቸጋሪ ቃል ወይም ሐረግ ካጋጠመህ የተበላሸውን ጽሑፍ አትገልብጥ፤ "
            "ከአካባቢው ሐሳብ በመነሳት ዓረፍተ ነገሩን በንጹሕ እና በትክክለኛ አማርኛ እንደገና ጻፈው።\n"
            "- መልስህን ከመላክህ በፊት ጽሑፉን መርምረህ ያልተተረጎሙ ዓረፍተ ነገሮች ወይም የተሳሳቱ ፊደላት "
            "አለመኖራቸውን አረጋግጥ።\n"
        )

    keep_english_rule = (
        "- በመጽሐፉ ውስጥ ሆን ተብለው የገቡ ትርጉም ያላቸው የእንግሊዝኛ ቃላትን፣ ስሞችን፣ ጥቅሶችን እና የቴክኒክ ምሕጻረ ቃላትን እንዳሉ አቆይ።\n"
        if allow_english
        else "- ሁሉንም ቃላት በንጹሕ የኢትዮጵያ ፊደላት ብቻ ጻፍ።\n"
    )
    return (
        "የቋንቋ ዓላማ፡\n"
        f"{target}ን በተፈጥሯዊ፣ ግልጽ እና ትክክለኛ ክፍተት ባለው አማርኛ (የኢትዮጵያ ፊደላት) አስተካክለህ ጻፍ።\n"
        + keep_english_rule
        + "- ለቁጥሮች መደበኛ አሃዞችን (0-9) እንዲሁም የአማርኛ ሥርዓተ ነጥቦችን (። ፣ ፤ ፥ ፦) ተጠቀም።\n"
        "- ሁሉንም የአማርኛ ቃላት ከመጀመሪያው ፊደል እስከ መጨረሻው በንጹሕ የኢትዮጵያ ፊደላት ብቻ ጻፍ።\n"
        "- የተበላሹ ወይም ትርጉም የለሽ የቃላት ስብርባሪዎችን አስወግድ፤ ከአውዱ የሚታወቁ ስህተቶችን ደግሞ በትክክለኛ አማርኛ አስተካክል።\n"
    )


def _prose_language_policy(
    language_mode: str,
    *,
    translate_to_amharic: bool = False,
    marker_delimited: bool = False,
) -> str:
    if translate_to_amharic:
        return _amharic_output_contract(
            is_translation=True,
            allow_english=True,
            marker_delimited=marker_delimited,
        )
    if language_mode == LANGUAGE_AMHARIC:
        return _amharic_output_contract(
            is_translation=False,
            allow_english=True,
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


def _amharic_source_policy(
    source_mode: str,
    *,
    text_only_scanned_pdf: bool = False,
    preserve_image_tags: bool = False,
) -> str:
    if source_mode == "ocr":
        policy = (
            "የምንጭ ጥራት (የተቃኘ መጽሐፍ)፡ የተቆራረጡ መስመሮችን፣ የተከፈሉ ቃላትን፣ የጎደሉ ክፍተቶችን እና "
            "የተበላሹ ፊደላትን ከዓረፍተ ነገሩ ሰዋስው እና ከአካባቢው ሐሳብ በመነሳት አስተካክል። "
            "የማይነበቡ ትርጉም የለሽ ስብርባሪዎችን ሙሉ በሙሉ አስወግድ።\n"
        )
    elif source_mode == "native":
        policy = (
            "የምንጭ ጥራት (ዋና ዲጂታል መጽሐፍ)፡ የደራሲውን ግልጽ ሐሳብ ጠብቅ፤ የተቆራረጡ መስመሮችን እና የክፍተት ስህተቶችን ብቻ አስተካክል።\n"
        )
    else:
        policy = (
            "የምንጭ ጥራት (ቅይጥ መጽሐፍ)፡ ንጹሕ የሆኑትን ሐሳቦች ጠብቅ፤ የተቆራረጡ ወይም በቅኝት የተበላሹ ክፍሎችን ደግሞ "
            "ከአካባቢው ሐሳብ በመነሳት አስተካክለህ እና ትርጉም የለሽ ቆሻሻዎችን አስወግደህ ጻፍ።\n"
        )

    if text_only_scanned_pdf:
        policy += (
            "ምስሎች፡ የምስል ፋይሎች የሉም። የሚነበቡ የምስል መግለጫዎችን እንደ መደበኛ ጽሑፍ አስቀምጥ፤ የምስል መለያ አትፍጠር።\n"
        )
    elif preserve_image_tags:
        policy += (
            "ምስሎች፡ በምንጩ ውስጥ ያሉትን ትክክለኛ የምስል መለያዎች ![...](...) በቅደም ተከተላቸው ሳትቀይር አቆይ፤ አዲስ አትፍጠር።\n"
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


def _amharic_noise_removal_policy(*, is_translation: bool = False) -> str:
    terms_rule = (
        "- ትርጉም ያላቸውን ቁጥሮች፣ ቀናትን፣ መለኪያዎችን፣ ማጣቀሻዎችን፣ የዝርዝር ቁጥሮችን እና አስፈላጊ የቴክኒክ ምሕጻረ ቃላትን ጠብቅ፤ "
        "ቀሪውን ማብራሪያና ሐሳብ ግን ሙሉ በሙሉ ወደ አማርኛ ተርጉም።\n"
        if is_translation
        else "- ትርጉም ያላቸውን ቁጥሮች፣ ቀናትን፣ መለኪያዎችን፣ ማጣቀሻዎችን፣ የዝርዝር ቁጥሮችን፣ ስሞችን እና የቴክኒክ ቃላትን ጠብቅ።\n"
    )
    return (
        "ቆሻሻ እና የገጽ ተረፈ-ጽሑፎችን ማስወገድ (አስፈላጊ)፡\n"
        "- የመጽሐፉን ንጹሕ እና ያልተቋረጠ ዋና ሐሳብ ብቻ አስቀር፤ የደራሲው ዋና ጽሑፍ አካል ያልሆኑ ማናቸውንም ነገሮች አስወግድ።\n"
        "- በየገጹ አናት፣ ግርጌ ወይም በአንቀጽ መካከል የሚገኙ ተደጋጋሚ ራስጌዎችን፣ ግርጌዎችን፣ የተደገሙ የመጽሐፍና የምዕራፍ ርዕሶችን፣ "
        "የደራሲ ስሞችን፣ ብቻቸውን የቆሙ የገጽ ቁጥሮችን እና የአሳታሚ ማኅተሞችን ሙሉ በሙሉ አስወግድ።\n"
        "- በጽሑፉ ውስጥ የሚገኙ `<!-- page N -->` የገጽ ቦታ ጠቋሚ ኮዶችን ሙሉ በሙሉ አስወግድ።\n"
        "- ዓረፍተ ነገርን የሚያቋርጡ ማናቸውንም የተበታተኑ ፊደላት፣ ትርጉም የለሽ ምልክቶች ወይም የተበላሹ ቅሪቶችን አስወግድ።\n"
        + terms_rule
        + "- ትርጉሙ የማይታወቅ የተበላሸ ቃል ወይም መስመር ካለ በንጽሕና አጥፋው፤ የአዘጋጅ ማስታወሻ ወይም ባዶ ምልክት በጽሑፉ ውስጥ አትጨምር።\n"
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


def _amharic_chunk_boundary_policy() -> str:
    return (
        "የቁራጭ ወሰን እና ቀጣይነት (አስፈላጊ)፡\n"
        "- የምታየው ከትልቅ መጽሐፍ የተወሰደ አንድ ተከታታይ ቁራጭ ብቻ ነው። ከዚህ በፊት እና በኋላ ሌላ ጽሑፍ ሊኖር ይችላል።\n"
        "- ቁራጩ በዓረፍተ ነገር ወይም በአንቀጽ መካከል ከጀመረ ቀጥታ ከቀጣዩ ሐሳብ ጀምር። የቀደመውን ቁራጭ መጨረሻ አትድገም፤ "
        "አዲስ መግቢያም አትፍጠር።\n"
        "- ቁራጩ በዓረፍተ ነገር መካከል ካለቀ ምንጩ ባቆመበት ቦታ ልክ አቁም። ዓረፍተ ነገሩን አትጨርስ፣ ቀጣዩን አትገምት፣ "
        "መደምደሚያ አትጻፍ፣ ላልተጠናቀቀ ሐሳብም አራት ነጥብ (።) አትጨምር።\n"
        "- በምንጩ ውስጥ ያለውን እያንዳንዱን ሐሳብ፣ መረጃ፣ ምሳሌ እና ቅደም ተከተል ሳታሳጥር እና አዲስ ያልተባለ ነገር ሳትጨምር ጠብቅ።\n"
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


def _amharic_markdown_policy() -> str:
    return (
        "የጽሑፍ አቀራረብ፡\n"
        "- ተዛማጅ ዓረፍተ ነገሮችን በተገቢው ሥርዓተ ነጥብ በንጹሕ አንቀጾች አደራጅ።\n"
        "- በምንጩ ውስጥ በግልጽ ሲደገፉ ብቻ የአቀራረብ ምልክቶችን ተጠቀም፦ ### ለንዑስ ርዕሶች፣ - ወይም 1. ለዝርዝሮች፣ "
        "> ለጥቅሶች፣ ``` ለኮድ ክፍሎች፣ | ለሰንጠረዦች እና **...** ለአጽንዖት።\n"
        "- አቀራረቡ ግልጽ ካልሆነ የተወሳሰበ ቅርጽ ከመገመት ይልቅ ንጹሕ እና ቀላል አንቀጾችን ምረጥ።\n"
    )