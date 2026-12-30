"""Focused prompt policies for per-chapter book summarization and rewriting."""

from __future__ import annotations

from app.services.pdf_jobs import ProcessingMode


def rich_formatting_policy() -> str:
    """Return the on-demand rich Markdown and GitHub callout formatting policy."""
    return (
        "RICH MARKDOWN & CALLOUT FORMATTING:\n"
        "- When providing key takeaways, tips, warnings, or cautions, use GitHub "
        "Markdown Callout blockquotes: > [!NOTE], > [!TIP], > [!IMPORTANT], "
        "> [!WARNING], > [!CAUTION]. Use [!WARNING]/[!CAUTION] for real risks or "
        "critical misconceptions, [!IMPORTANT] for requirements that shouldn't be "
        "overlooked, [!TIP] for practical improvements and study techniques, [!NOTE] "
        "for context.\n"
        "- Formatting Directive: You have access to a rich formatting toolkit "
        "(code blocks, GitHub callouts, <details> quiz spoilers, tables, and task lists). "
        "CRITICAL: Do NOT force all formatting elements into every response. "
        "Use them strictly on-demand when the subject matter naturally calls for them.\n"
    )


def summarization_policy() -> str:
    """Return the per-chapter summarization and rewriting instructions."""
    return (
        "CHAPTER SUMMARIZATION & REWRITING POLICY (CRITICAL):\n"
        "- Rewrite and condense the chapter prose in this chunk to focus strictly on the "
        "main ideas, core concepts, key arguments, actionable steps, and essential examples.\n"
        "- Cut fluff, filler, repetition, tangential anecdotes, and verbose transitions while "
        "preserving factual accuracy and technical precision.\n"
        "- NEVER summarize the whole book or multiple chapters into one chapter. Summarize "
        "each chapter strictly within its own listed chapter_index from the Allowed TOC "
        "Chapter Window so the output remains a complete book with separate chapters.\n"
        "- Do not invent facts, examples, or outside commentary that are not grounded in the source.\n"
        "- Keep the summary readable, structured, and crisp—prefer clear headings (###), "
        "short focused paragraphs, and concise lists where they improve comprehension.\n"
    )


def summarization_chunk_policy() -> str:
    """Compose the full policy block injected into structured_chunk_messages for summarize mode."""
    return f"{summarization_policy()}\n{rich_formatting_policy()}"


def amharic_summarization_chunk_policy() -> str:
    """Pure Amharic per-chapter summarization and formatting policy with zero English words."""
    return (
        "የምዕራፍ ማጠቃለያ እና እንደገና አጻጻፍ መመሪያ (አስፈላጊ)፡\n"
        "- በዚህ ቁራጭ ውስጥ ያለውን የምዕራፍ ጽሑፍ ወደ ዋና ዋና ሐሳቦች፣ ቁልፍ ጽንሰ-ሐሳቦች፣ ተግባራዊ እርምጃዎች እና "
        "አስፈላጊ ምሳሌዎች አጠር አድርገህ እንደገና ጻፈው።\n"
        "- ትክክለኛ መረጃን እና የቴክኒክ ጥራትን ሳታበላሽ ድግግሞሾችን፣ ረዣዥም መግለጫዎችን እና አላስፈላጊ ታሪኮችን አስወግድ።\n"
        "- ብዙ ምዕራፎችን ወደ አንድ ምዕራፍ ፈጽሞ አትቀላቅል፤ እያንዳንዱን ምዕራፍ በራሱ የተመደበ የምዕራፍ ቁጥር ውስጥ ብቻ አጠቃልል።\n"
        "- በምንጩ ውስጥ የሌለ አዲስ መረጃ፣ ምሳሌ ወይም አስተያየት አትፍጠር።\n"
        "- ማጠቃለያውን በግልጽ ንዑስ ርዕሶች (###)፣ አጭር አንቀጾች እና ዝርዝሮች (- ወይም 1.) አደራጅ።\n"
        "- አስፈላጊ ሲሆን ብቻ ቁልፍ ነጥቦችን ለማጉላት የGitHub ማስታወሻ ሳጥኖችን ተጠቀም፦ "
        "> [!NOTE]፣ > [!TIP]፣ > [!IMPORTANT]፣ > [!WARNING]፣ > [!CAUTION] "
        "(የውስጥ ይዘታቸውን ግን በአማርኛ ጻፍ)። ሁሉንም ቅርጾች በግድ በየቦታው አትጨምር፤ ርዕሰ ጉዳዩ ሲጠይቅ ብቻ ተጠቀም።\n"
    )


def validate_processing_mode(mode: str) -> str:
    """Validate and normalize a processing mode string using the shared ProcessingMode contract."""
    return ProcessingMode.validate(mode)