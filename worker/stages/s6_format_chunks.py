"""Stage 6: AI chunk formatting with guided retry, adaptive bisection, and raw-source fallback."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

from app.services.pdf_jobs import ProcessingMode
from worker.chapters.chapter_accumulator import ChapterContinuationAccumulator, ClosedChapter
from worker.chapters.chapter_errors import ChunkValidationError
from worker.chapters.chapter_page_mapping import map_segments_to_pages
from worker.chapters.chapter_response_validation import (
    has_meaningful_content,
    structured_segment_indices,
    validate_chunk_response,
)
from worker.chapters.chapter_builder import ChapterBuilder
from worker.formatters.formatter_errors import (
    FormatterMalformedResponseError,
    FormatterRecoverableRequestError,
    FormatterRequestTooLargeError,
    FormatterTruncatedResponseError,
)
from worker.formatters.formatter_settings import DEFAULT_LOOKAHEAD
from worker.stages.events import emit_event
from worker.toc_detector import TocEntry


logger = logging.getLogger(__name__)
MAX_BISECT_DEPTH = 2
MIN_VALIDATION_BISECT_CHARS = 1500
VALIDATION_RETRY_TEMPERATURE = 0.0


def validation_kind(exc: Exception) -> str:
    if isinstance(exc, FormatterTruncatedResponseError):
        return "max_tokens"
    if isinstance(exc, FormatterRecoverableRequestError):
        if exc.provider_code.lower() == "json_validate_failed" or exc.structured_output:
            return "structured_output_validation"
        return "recoverable_http_400"
    if isinstance(exc, FormatterMalformedResponseError):
        return "malformed_response"
    return "validation"


def validate_segment_alignment(
    actual: list[int], expected: list[int | None] | None
) -> None:
    if expected is not None and actual != expected:
        raise ChunkValidationError(
            f"Translated segment identities {actual} do not match the English segment identities {expected}."
        )


def apply_structured_chunk_result(
    accumulator: ChapterContinuationAccumulator,
    structured: dict[str, Any],
    *,
    chunk_md: str,
    window_entries: Sequence[TocEntry],
    is_scanned: bool,
    text_only_scanned_pdf: bool,
    is_final_chunk: bool,
    translate_to_amharic: bool = False,
    processing_mode: str = ProcessingMode.STANDARD,
    expected_segment_indices: list[int | None] | None = None,
) -> tuple[list[ClosedChapter], list[int]]:
    """Validate, page-map, and apply one provider response to the chapter state."""
    segments = validate_chunk_response(
        result=structured,
        chunk_md=chunk_md,
        open_index=accumulator.open_index,
        window_entries=window_entries,
        all_toc_entries=accumulator.toc_entries,
        seen_indices=accumulator.seen_indices,
        is_scanned=is_scanned,
        text_only_scanned_pdf=text_only_scanned_pdf,
        translate_to_amharic=translate_to_amharic,
        processing_mode=processing_mode,
    )
    segment_indices = structured_segment_indices(segments)
    validate_segment_alignment(segment_indices, expected_segment_indices)
    mapped_segments = map_segments_to_pages(
        segments,
        chunk_md=chunk_md,
        seen_indices=accumulator.seen_indices,
        window_entries=window_entries,
    )
    closed_chapters = accumulator.apply_validated_segments(
        mapped_segments,
        is_final_chunk=is_final_chunk,
    )
    return closed_chapters, segment_indices


def process_chunk_with_recovery(
    processor: Any,
    job_id: str,
    accumulator: ChapterContinuationAccumulator,
    chunk_md: str,
    chunk_index: int,
    total_chunks: int,
    is_scanned: bool,
    text_only_scanned_pdf: bool,
    is_final_chunk: bool,
    previous_tail: str,
    depth: int = 0,
    translate_to_amharic: bool = False,
    processing_mode: str = ProcessingMode.STANDARD,
    formatter: Any = None,
    expected_segment_indices: list[int | None] | None = None,
) -> tuple[list[ClosedChapter], str, list[int]]:
    """
    Structure one chunk with:
      1. Skip empty/blank-only chunks without calling the formatter
      2. Page-aware dynamic TOC window + previous_tail continuity
      3. Immediate adaptive bisection on MAX_TOKENS truncation
      4. Guided semantic retry on malformed/validation errors
      5. Bisection fallback -> raw source fallback with review note (never loses the book)
    """
    active_formatter = formatter if formatter is not None else processor._formatter
    if not has_meaningful_content(chunk_md):
        closed = accumulator.finalize() if is_final_chunk else []
        return closed, previous_tail, []

    chunk_pages = ChapterBuilder.extract_page_range(chunk_md)
    window_entries = accumulator.get_prompt_window(
        lookahead=DEFAULT_LOOKAHEAD,
        chunk_pages=chunk_pages,
    )
    prev_open_index = accumulator.open_index

    def _run_bisected(
        reason: str,
    ) -> tuple[list[ClosedChapter], str, list[int]] | None:
        if depth >= MAX_BISECT_DEPTH:
            return None
        halves = ChapterBuilder.bisect_chunk(chunk_md)
        if halves is None:
            return None
        left_md, right_md = halves
        logger.warning(
            "Bisecting chunk %d/%d (depth=%d -> %d) due to %s: left=%d chars, right=%d chars",
            chunk_index + 1,
            total_chunks,
            depth,
            depth + 1,
            reason,
            len(left_md),
            len(right_md),
        )
        emit_event(
            processor,
            job_id,
            "chunk_bisected",
            "structure",
            "Splitting a dense section into two smaller parts for higher accuracy",
            {"chunk_index": chunk_index + 1, "chunk_count": total_chunks, "depth": depth + 1, "reason": reason},
        )
        closed_left, tail_after_left, indices_left = process_chunk_with_recovery(
            processor=processor,
            job_id=job_id,
            accumulator=accumulator,
            chunk_md=left_md,
            chunk_index=chunk_index,
            total_chunks=total_chunks,
            is_scanned=is_scanned,
            text_only_scanned_pdf=text_only_scanned_pdf,
            is_final_chunk=False,
            previous_tail=previous_tail,
            depth=depth + 1,
            translate_to_amharic=translate_to_amharic,
            processing_mode=processing_mode,
            formatter=active_formatter,
        )
        closed_right, tail_after_right, indices_right = process_chunk_with_recovery(
            processor=processor,
            job_id=job_id,
            accumulator=accumulator,
            chunk_md=right_md,
            chunk_index=chunk_index,
            total_chunks=total_chunks,
            is_scanned=is_scanned,
            text_only_scanned_pdf=text_only_scanned_pdf,
            is_final_chunk=is_final_chunk,
            previous_tail=tail_after_left,
            depth=depth + 1,
            translate_to_amharic=translate_to_amharic,
            processing_mode=processing_mode,
            formatter=active_formatter,
        )
        return closed_left + closed_right, tail_after_right, indices_left + indices_right

    try:
        structured = active_formatter.process_structured_chunk(
            chunk_md=chunk_md,
            open_index=prev_open_index,
            window_entries=window_entries,
            chunk_index=chunk_index,
            total_chunks=total_chunks,
            request_attempt=1,
            text_only_scanned_pdf=text_only_scanned_pdf,
            previous_tail=previous_tail,
        )
        newly_closed, structured_indices = apply_structured_chunk_result(
            accumulator,
            structured,
            chunk_md=chunk_md,
            window_entries=window_entries,
            is_scanned=is_scanned,
            text_only_scanned_pdf=text_only_scanned_pdf,
            is_final_chunk=is_final_chunk,
            translate_to_amharic=translate_to_amharic,
            processing_mode=processing_mode,
            expected_segment_indices=expected_segment_indices,
        )
        return newly_closed, ChapterBuilder.extract_trailing_context(chunk_md), structured_indices

    except FormatterRequestTooLargeError as size_exc:
        bisected = _run_bisected("provider_token_budget")
        if bisected is not None:
            return bisected
        logger.warning(
            "PDF chunk %d/%d still exceeds the provider request budget after bisection; "
            "retaining source text for review.",
            chunk_index + 1,
            total_chunks,
        )
        emit_event(
            processor,
            job_id,
            "chunk_fallback_retained",
            "structure",
            "The provider token budget was too small for this section; source text was kept for review",
            {
                "chunk_index": chunk_index + 1,
                "chunk_count": total_chunks,
                "fallback": "raw_source_retained",
                "failure_kind": "provider_token_budget",
            },
        )
        closed = accumulator.apply_raw_chunk_fallback(
            chunk_md=chunk_md,
            is_final_chunk=is_final_chunk,
            reason=str(size_exc),
        )
        return closed, ChapterBuilder.extract_trailing_context(chunk_md), []

    except FormatterTruncatedResponseError as trunc_exc:
        bisected = _run_bisected("max_tokens")
        if bisected is not None:
            return bisected
        if expected_segment_indices is not None:
            raise
        logger.warning(
            "Chunk %d/%d truncated at max bisect depth; retaining raw text with review note.",
            chunk_index + 1,
            total_chunks,
        )
        closed = accumulator.apply_raw_chunk_fallback(
            chunk_md=chunk_md,
            is_final_chunk=is_final_chunk,
            reason=str(trunc_exc),
        )
        return closed, ChapterBuilder.extract_trailing_context(chunk_md), []

    except (FormatterMalformedResponseError, ChunkValidationError) as first_exc:
        emit_event(
            processor,
            job_id,
            "chunk_retry_started",
            "structure",
            "Retrying this section with validation guidance",
            {
                "chunk_index": chunk_index + 1,
                "chunk_count": total_chunks,
                "attempt": 2,
                "max_attempts": 2,
                "failure_kind": validation_kind(first_exc),
            },
        )
        logger.warning(
            "PDF chunk %d/%d failed validation (%s); retrying once at temp=%.1f.",
            chunk_index + 1,
            total_chunks,
            type(first_exc).__name__,
            VALIDATION_RETRY_TEMPERATURE,
        )
        try:
            retry_structured = active_formatter.process_structured_chunk(
                chunk_md=chunk_md,
                open_index=prev_open_index,
                window_entries=window_entries,
                chunk_index=chunk_index,
                total_chunks=total_chunks,
                retry_reason=str(first_exc),
                temperature=VALIDATION_RETRY_TEMPERATURE,
                request_attempt=2,
                text_only_scanned_pdf=text_only_scanned_pdf,
                previous_tail=previous_tail,
            )
            newly_closed, retry_indices = apply_structured_chunk_result(
                accumulator,
                retry_structured,
                chunk_md=chunk_md,
                window_entries=window_entries,
                is_scanned=is_scanned,
                text_only_scanned_pdf=text_only_scanned_pdf,
                is_final_chunk=is_final_chunk,
                translate_to_amharic=translate_to_amharic,
                processing_mode=processing_mode,
                expected_segment_indices=expected_segment_indices,
            )
            emit_event(
                processor,
                job_id,
                "chunk_retry_passed",
                "structure",
                "The retry passed structural checks; processing continues",
                {"chunk_index": chunk_index + 1, "chunk_count": total_chunks, "attempt": 2},
            )
            return newly_closed, ChapterBuilder.extract_trailing_context(chunk_md), retry_indices

        except (FormatterMalformedResponseError, ChunkValidationError) as retry_exc:
            if expected_segment_indices is not None:
                raise
            bisected = None
            chunk_len = len(chunk_md.strip())
            if chunk_len >= MIN_VALIDATION_BISECT_CHARS:
                bisected = _run_bisected(validation_kind(retry_exc))
            else:
                logger.warning(
                    "Skipping validation bisection for small chunk %d/%d (%d chars < %d) "
                    "to avoid multiplying prompt overhead.",
                    chunk_index + 1,
                    total_chunks,
                    chunk_len,
                    MIN_VALIDATION_BISECT_CHARS,
                )
            if bisected is not None:
                return bisected
            logger.warning(
                "PDF chunk %d/%d failed after retry%s (%s); retaining raw text for review.",
                chunk_index + 1,
                total_chunks,
                " and bisection" if chunk_len >= MIN_VALIDATION_BISECT_CHARS else "",
                retry_exc,
            )
            emit_event(
                processor,
                job_id,
                "chunk_fallback_retained",
                "structure",
                "The AI provider could not cleanly structure this section; source text was kept for review",
                {
                    "chunk_index": chunk_index + 1,
                    "chunk_count": total_chunks,
                    "fallback": "raw_source_retained",
                    "failure_kind": validation_kind(retry_exc),
                },
            )
            closed = accumulator.apply_raw_chunk_fallback(
                chunk_md=chunk_md,
                is_final_chunk=is_final_chunk,
                reason=str(retry_exc),
            )
            return closed, ChapterBuilder.extract_trailing_context(chunk_md), []
