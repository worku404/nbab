"""Execution path for resumable PDF jobs with adaptive bisection and non-fatal review completion."""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
import re
import tempfile
import time
from typing import Any, cast

from app.services.book_repository import BookStatus, SLUG_RE
from app.services.image_optimizer import optimize_cover_variants
from app.services.pdf_jobs import JobStatus, PdfJobError, ProcessingMode
from worker.chapter_accumulator import (
    VALIDATION_RETRY_TEMPERATURE,
    ChapterContinuationAccumulator,
    ChunkValidationError,
    ClosedChapter,
    has_meaningful_content,
)
from worker.chapter_builder import ChapterBuilder
from worker.chapter_contract import ChapterPart
from worker.chapter_validation import validate_translation_response
from worker.back_matter import trim_back_matter_markdown
from worker.formatter_errors import (
    FormatterMalformedResponseError,
    FormatterRecoverableRequestError,
    FormatterRequestTooLargeError,
    FormatterTruncatedResponseError,
)
from worker.formatter_settings import DEFAULT_LOOKAHEAD
from worker.language_detection import (
    LANGUAGE_AMHARIC,
    LANGUAGE_ENGLISH,
    LANGUAGE_MIXED,
    detect_primary_language,
)
from worker.pdf_job_artifacts import (
    PersistedPdfArtifacts,
    PersistedPdfExtraction,
    build_archive,
    build_extraction_archive,
    read_archive,
    read_extraction_archive,
)
from worker.pdf_pipeline import ENGLISH_ONLY_TRANSLATION_ERROR, LANGUAGE_SELECTION_ERROR
from worker.toc_detector import (
    TOC_SCAN_MAX_PAGES,
    PdfExtractionError,
    TocDetectionResult,
    calibrate_page_hints,
    infer_toc_from_headings,
)


logger = logging.getLogger(__name__)
MAX_BISECT_DEPTH = 2


def _emit_event(
    processor: Any,
    job_id: str,
    event_type: str,
    stage: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> None:
    """Persist safe, user-facing pipeline events without making telemetry fatal to a job."""
    try:
        processor._job_repo.add_event(job_id, event_type, stage, message, details or {})
    except Exception:
        logger.exception(
            "Could not persist PDF job event: job_id=%s event_type=%s stage=%s",
            job_id,
            event_type,
            stage,
        )


def _save_raw_extraction(
    processor: Any,
    job_id: str,
    source_sha256: str,
    extracted: Any,
    toc_result: TocDetectionResult,
    *,
    metadata: dict[str, Any] | None = None,
    translated_toc_titles: dict[int, str] | None = None,
) -> None:
    artifact = PersistedPdfExtraction(
        job_id=job_id,
        source_sha256=source_sha256,
        raw_markdown=extracted.raw_markdown,
        toc_result=processor._toc_to_dict(toc_result),
        page_count=extracted.page_count,
        is_scanned=extracted.is_scanned,
        pdf_meta=extracted.pdf_meta,
        cover_webp=extracted.cover_webp,
        images=tuple(
            (image.filename, image.data, image.content_type)
            for image in extracted.images
        ),
        filename_map=extracted.filename_map,
        pdf_toc=extracted.pdf_toc,
        text_only_scanned_pdf=extracted.text_only_scanned_pdf,
        metadata=metadata,
        translated_toc_titles=translated_toc_titles,
    )
    processor._storage.upload_bytes(
        processor._raw_extraction_key(job_id),
        build_extraction_archive(artifact),
        "application/zip",
    )


def _delete_raw_extraction(processor: Any, job_id: str) -> None:
    try:
        processor._storage.delete_object(processor._raw_extraction_key(job_id))
    except Exception:
        logger.debug("Raw PDF extraction artifact was already absent for job %s", job_id)


def _trim_and_report_back_matter(
    processor: Any,
    job_id: str,
    markdown: str,
    chapter_entries: Any = (),
    all_toc_entries: Any = (),
) -> str:
    result = trim_back_matter_markdown(
        markdown,
        chapter_entries=chapter_entries,
        all_toc_entries=all_toc_entries,
    )
    if result.unresolved_titles:
        titles = list(result.unresolved_titles)
        _emit_event(
            processor,
            job_id,
            "back_matter_boundary_unresolved",
            "prepare",
            "Detected back matter but could not safely locate its start; stopped before sending document text to AI",
            {"titles": titles, "action": "stopped_before_ai"},
        )
        raise PdfExtractionError(
            "Could not safely locate the start of back matter "
            f"({', '.join(titles)}); AI processing was stopped to avoid including it."
        )
    if result.removed_chars:
        _emit_event(
            processor,
            job_id,
            "back_matter_excluded",
            "prepare",
            "Excluded back matter locally before AI processing",
            {
                "cutoff_page": result.cutoff_page,
                "cutoff_heading": result.cutoff_heading,
                "cutoff_method": result.cutoff_method,
                "removed_chars": result.removed_chars,
            },
        )
    return result.markdown


def _closed_chapters_to_checkpoint(chapters: list[ClosedChapter]) -> list[dict[str, Any]]:
    return [
        {
            "title": chapter.title,
            "start_page": chapter.start_page,
            "end_page": chapter.end_page,
            "markdown": chapter.markdown,
            "review_note": chapter.review_note,
            "chapter_index": chapter.chapter_index,
        }
        for chapter in chapters
    ]


def _closed_chapters_from_checkpoint(value: Any) -> list[ClosedChapter]:
    if not isinstance(value, list):
        raise PdfJobError("Bilingual checkpoint closed_chapters must be a list.")
    chapters: list[ClosedChapter] = []
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise PdfJobError(f"Bilingual checkpoint closed_chapters[{index}] must be an object.")
        start_page = item.get("start_page")
        end_page = item.get("end_page")
        chapter_index = item.get("chapter_index")
        if (
            not isinstance(item.get("title"), str)
            or not isinstance(item.get("markdown"), str)
            or not isinstance(item.get("review_note"), str)
            or isinstance(start_page, bool)
            or not isinstance(start_page, int)
            or start_page < 1
            or isinstance(end_page, bool)
            or not isinstance(end_page, int)
            or end_page < start_page
            or isinstance(chapter_index, bool)
            or not isinstance(chapter_index, int)
            or chapter_index < 1
        ):
            raise PdfJobError(f"Bilingual checkpoint closed_chapters[{index}] has invalid fields.")
        chapters.append(
            ClosedChapter(
                title=item["title"],
                start_page=start_page,
                end_page=end_page,
                markdown=item["markdown"],
                review_note=item["review_note"],
                chapter_index=chapter_index,
            )
        )
    return chapters


def _translate_chapter_part_with_retry(
    processor: Any,
    job_id: str,
    part: ChapterPart,
) -> tuple[str, str]:
    formatter = processor._translation_formatter
    retry_reason: str | None = None
    for attempt in (1, 2):
        processor._ensure_not_cancelled(job_id)
        try:
            response = formatter.translate_chapter_part(
                part,
                request_attempt=attempt,
                retry_reason=retry_reason,
            )
            return validate_translation_response(part, response)
        except (FormatterMalformedResponseError, ChunkValidationError) as exc:
            if attempt == 2:
                raise
            retry_reason = str(exc)
            _emit_event(
                processor,
                job_id,
                "translation_retry_started",
                "translation",
                "Retrying this Amharic chapter part after a response validation issue",
                {
                    "chapter_id": part.chapter_id,
                    "source_chapter_index": part.source_chapter_index,
                    "part_index": part.part_index,
                    "part_count": part.part_count,
                    "attempt": 2,
                    "failure_kind": _validation_kind(exc),
                },
            )
    raise AssertionError("Translation retry loop exited without a result.")


def _mark_translation_source_for_review(
    processor: Any,
    slug: str,
    part: ChapterPart,
) -> None:
    """Keep the saved English source visibly reviewable when its translation cannot be generated."""
    source = processor._book_repo.get_chapter(slug, part.chapter_id, language="en")
    if not source:
        raise PdfJobError(
            f"English source for translation part {part.part_id} is not saved.",
            code="BILINGUAL_SOURCE_MISSING",
        )
    note = (
        "Amharic translation could not be generated after a recoverable provider request error. "
        "English source was retained; review and translate this chapter manually."
    )
    existing_note = str(source.get("review_note") or "").strip()
    if note in existing_note:
        return
    combined_note = " ".join(filter(None, (existing_note, note)))
    processor._book_repo.upsert_appended_chapters(
        slug,
        [
            {
                "id": part.chapter_id,
                "language": "en",
                "title": source["title"],
                "body_markdown": source["body"],
                "review_note": combined_note,
            }
        ],
    )


def _validation_kind(exc: Exception) -> str:
    if isinstance(exc, FormatterTruncatedResponseError):
        return "max_tokens"
    if isinstance(exc, FormatterRecoverableRequestError):
        if exc.provider_code.lower() == "json_validate_failed" or exc.structured_output:
            return "structured_output_validation"
        return "recoverable_http_400"
    if isinstance(exc, FormatterMalformedResponseError):
        return "malformed_response"
    return "validation"


def _process_chunk_with_recovery(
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
) -> tuple[list[ClosedChapter], str, list[int | None]]:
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
    ) -> tuple[list[ClosedChapter], str, list[int | None]] | None:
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
        _emit_event(
            processor,
            job_id,
            "chunk_bisected",
            "structure",
            "Splitting a dense section into two smaller parts for higher accuracy",
            {"chunk_index": chunk_index + 1, "chunk_count": total_chunks, "depth": depth + 1, "reason": reason},
        )
        closed_left, tail_after_left, indices_left = _process_chunk_with_recovery(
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
        closed_right, tail_after_right, indices_right = _process_chunk_with_recovery(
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
        structured_indices = _structured_segment_indices(structured)
        _validate_segment_alignment(structured_indices, expected_segment_indices)
        newly_closed = accumulator.apply_chunk_result(
            structured,
            chunk_md=chunk_md,
            is_scanned=is_scanned,
            is_final_chunk=is_final_chunk,
            window_entries=window_entries,
            text_only_scanned_pdf=text_only_scanned_pdf,
            translate_to_amharic=translate_to_amharic,
            processing_mode=processing_mode,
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
        _emit_event(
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
            is_scanned=is_scanned,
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
            is_scanned=is_scanned,
            is_final_chunk=is_final_chunk,
            reason=str(trunc_exc),
        )
        return closed, ChapterBuilder.extract_trailing_context(chunk_md), []

    except (FormatterMalformedResponseError, ChunkValidationError) as first_exc:
        _emit_event(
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
                "failure_kind": _validation_kind(first_exc),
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
            retry_indices = _structured_segment_indices(retry_structured)
            _validate_segment_alignment(retry_indices, expected_segment_indices)
            newly_closed = accumulator.apply_chunk_result(
                retry_structured,
                chunk_md=chunk_md,
                is_scanned=is_scanned,
                is_final_chunk=is_final_chunk,
                window_entries=window_entries,
                text_only_scanned_pdf=text_only_scanned_pdf,
                translate_to_amharic=translate_to_amharic,
                processing_mode=processing_mode,
            )
            _emit_event(
                processor,
                job_id,
                "chunk_retry_passed",
                "structure",
                "The retry passed structural checks; processing continues",
                {"chunk_index": chunk_index + 1, "chunk_count": total_chunks, "attempt": 2},
            )
            return newly_closed, ChapterBuilder.extract_trailing_context(chunk_md), retry_indices

        except (FormatterMalformedResponseError, ChunkValidationError) as retry_exc:
            # Before giving up on the chunk, try splitting it into two smaller pieces
            if expected_segment_indices is not None:
                raise
            bisected = _run_bisected(_validation_kind(retry_exc))
            if bisected is not None:
                return bisected
            logger.warning(
                "PDF chunk %d/%d failed after retry and bisection (%s); retaining raw text for review.",
                chunk_index + 1,
                total_chunks,
                retry_exc,
            )
            _emit_event(
                processor,
                job_id,
                "chunk_fallback_retained",
                "structure",
                "The AI provider could not cleanly structure this section; source text was kept for review",
                {
                    "chunk_index": chunk_index + 1,
                    "chunk_count": total_chunks,
                    "fallback": "raw_source_retained",
                    "failure_kind": _validation_kind(retry_exc),
                },
            )
            closed = accumulator.apply_raw_chunk_fallback(
                chunk_md=chunk_md,
                is_scanned=is_scanned,
                is_final_chunk=is_final_chunk,
                reason=str(retry_exc),
            )
            return closed, ChapterBuilder.extract_trailing_context(chunk_md), []


def _structured_segment_indices(structured: dict[str, Any]) -> list[int | None]:
    segments = structured.get("segments") if isinstance(structured, dict) else None
    if not isinstance(segments, list):
        return []
    indices: list[int | None] = []
    for segment in segments:
        if not isinstance(segment, dict):
            return []
        chapter_index = segment.get("chapter_index")
        if chapter_index is not None and (
            isinstance(chapter_index, bool) or not isinstance(chapter_index, int)
        ):
            return []
        markdown = segment.get("markdown")
        if chapter_index is not None and isinstance(markdown, str) and markdown.strip():
            if not indices or indices[-1] != chapter_index:
                indices.append(chapter_index)
    return indices



def _validate_segment_alignment(
    actual: list[int | None], expected: list[int | None] | None
) -> None:
    if expected is not None and actual != expected:
        raise ChunkValidationError(
            f"Translated segment identities {actual} do not match the English segment identities {expected}."
        )



def process_resumable_job(processor: Any, job_id: str) -> str:
    """Run or resume a PDF job using durable extraction artifacts and chunk checkpoints."""
    job = processor._job_repo.get_job(job_id)
    if not job:
        raise PdfJobError(f"PDF job '{job_id}' not found.", code="JOB_NOT_FOUND")
    requested_source_language = str(job.get("source_language") or "auto").strip().lower()
    if requested_source_language not in {"auto", "en", "am"}:
        raise PdfJobError(
            f"PDF job {job_id} has an unsupported source language '{requested_source_language}'."
        )
    processing_mode = ProcessingMode.validate(job.get("processing_mode", ProcessingMode.STANDARD))
    requested_translation = bool(job.get("translate_to_amharic", False))
    native_amharic = requested_source_language == "am"
    if native_amharic and requested_translation:
        raise PdfJobError(
            "An Amharic source cannot also request English-to-Amharic translation."
        )
    bilingual = processor._translation_formatter is not None and not native_amharic
    translate_to_amharic = requested_translation and not bilingual
    auto_language_route = requested_source_language == "auto" and not requested_translation
    require_english_source = requested_source_language == "en" or requested_translation
    if job["status"] == JobStatus.CANCELLING:
        # A remote workflow may start after the user already requested cancel.
        # Confirm that state here so it cannot remain "Cancelling" forever.
        cancelled_stage = "startup"
        try:
            if hasattr(processor._job_repo, "get_latest_stage"):
                cancelled_stage = processor._job_repo.get_latest_stage(job_id) or "startup"
        except Exception:
            logger.warning("Could not load latest stage for startup cancellation of job %s", job_id)
        try:
            processor._job_repo.update_job(
                job_id,
                status=JobStatus.CANCELLED,
                stage_message="Processing cancelled by the user",
                error_message="Cancelled by user",
                allow_from_cancelling=True,
            )
            _emit_event(
                processor,
                job_id,
                "job_cancelled",
                cancelled_stage or "startup",
                "The worker confirmed the cancellation before starting extraction",
            )
        except Exception:
            logger.warning("Could not confirm startup cancellation for job %s", job_id)
        raise PdfJobError(job.get("error_message") or "Job was cancelled.", code="JOB_CANCELLED")
    if job["status"] in {JobStatus.FAILED, JobStatus.CANCELLED}:
        raise PdfJobError(job.get("error_message") or "Job was cancelled.", code="JOB_CANCELLED")

    if hasattr(processor._formatter, "set_prompt_context"):
        processor._formatter.set_prompt_context(LANGUAGE_MIXED, "mixed")

    def observe_provider_retry(retry: dict[str, object]) -> None:
        request_label = str(retry.get("request_label") or "")
        provider = str(retry.get("provider") or getattr(processor._formatter, "provider", "AI"))
        provider_name = {"google": "Google", "groq": "Groq"}.get(provider, provider.title())
        event_type = str(retry.get("event_type") or "ai_api_retry")
        if request_label == "metadata":
            stage = "prepare"
        elif request_label.startswith("toc"):
            stage = "toc"
        else:
            stage = "structure"
        _emit_event(
            processor,
            job_id,
            event_type,
            stage,
            (
                f"{provider_name} request had a temporary issue; retrying"
                if event_type in {"gemini_api_retry", "ai_api_retry"}
                else (
                    f"{provider_name} keys are cooling down; waiting before next cycle"
                    if event_type == "gemini_cooldown_wait"
                    else f"{provider_name} request attempts were exhausted"
                )
            ),
            {
                "provider": provider,
                "model": retry.get("model"),
                "request": request_label,
                "semantic_attempt": retry.get("semantic_attempt"),
                "api_attempt": retry.get("api_attempt"),
                "max_api_attempts": retry.get("max_api_attempts"),
                "failure_kind": retry.get("failure_kind"),
                "key_slot": retry.get("key_slot"),
                "retry_round": retry.get("retry_round"),
                "total_rounds": retry.get("total_rounds"),
                "http_status": retry.get("http_status"),
                "provider_status": retry.get("provider_status"),
                "provider_code": retry.get("provider_code"),
                "provider_cause": str(retry.get("provider_cause") or "")[:320],
                "retry_after": retry.get("retry_after"),
                "rate_remaining_requests": retry.get("rate_remaining_requests"),
                "rate_remaining_tokens": retry.get("rate_remaining_tokens"),
            },
        )

    if hasattr(processor._formatter, "set_retry_observer"):
        processor._formatter.set_retry_observer(observe_provider_retry)
    if hasattr(processor._formatter, "set_cancel_check"):
        processor._formatter.set_cancel_check(lambda: processor._ensure_not_cancelled(job_id))
    if bilingual:
        translation_formatter = processor._translation_formatter
        if translation_formatter is None or not callable(
            getattr(translation_formatter, "translate_chapter_part", None)
        ):
            raise TypeError("The bilingual translation formatter must translate canonical chapter parts.")
        if hasattr(translation_formatter, "set_retry_observer"):
            translation_formatter.set_retry_observer(observe_provider_retry)
        if hasattr(translation_formatter, "set_cancel_check"):
            translation_formatter.set_cancel_check(lambda: processor._ensure_not_cancelled(job_id))
    _emit_event(
        processor,
        job_id,
        "worker_started",
        "startup",
        "Processing worker started",
        {
            "provider": getattr(processor._formatter, "provider", "unknown"),
            "model": getattr(processor._formatter, "model", "unknown"),
            "translation_provider": (
                getattr(processor._translation_formatter, "provider", "unknown")
                if bilingual else None
            ),
            "translation_model": (
                getattr(processor._translation_formatter, "model", "unknown")
                if bilingual else None
            ),
        },
    )

    artifact_key, checkpoint_key = processor._artifact_keys(job_id)
    try:
        with tempfile.TemporaryDirectory(prefix="nebab_pdf_") as tmp_str:
            work_dir = Path(tmp_str)
            checkpoint_exists = processor._storage.object_exists(checkpoint_key)
            raw_extraction_key = processor._raw_extraction_key(job_id)
            cached_extraction: PersistedPdfExtraction | None = None
            if not checkpoint_exists and processor._storage.object_exists(raw_extraction_key):
                try:
                    cached_extraction = read_extraction_archive(
                        processor._storage.download_bytes(raw_extraction_key),
                        expected_job_id=job_id,
                        expected_source_sha256=job.get("pdf_sha256"),
                    )
                    if not job.get("pdf_sha256"):
                        source_bytes = processor._storage.download_bytes(job["pdf_b2_key"])
                        actual_sha256 = hashlib.sha256(source_bytes).hexdigest()
                        if actual_sha256 != cached_extraction.source_sha256:
                            raise ValueError(
                                "Stored raw PDF extraction does not match the source object."
                            )
                except Exception as exc:
                    logger.warning(
                        "Ignoring invalid raw PDF extraction cache for job %s: %s",
                        job_id,
                        exc,
                    )
                    cached_extraction = None
                    try:
                        processor._storage.delete_object(raw_extraction_key)
                    except Exception:
                        logger.exception(
                            "Could not remove invalid raw PDF extraction cache for job %s",
                            job_id,
                        )
            pending_source_chunk: dict[str, Any] | None = None
            toc_result: TocDetectionResult = cast(TocDetectionResult, None)
            extracted: Any = None

            if checkpoint_exists:
                checkpoint = processor._load_checkpoint(
                    checkpoint_key, job_id, job.get("pdf_sha256"), bilingual=bilingual
                )
                if checkpoint["artifact_key"] != artifact_key:
                    raise PdfJobError(f"PDF job {job_id} checkpoint artifact key is invalid.")
                next_chunk_index = checkpoint["next_chunk_index"]
                total_chunks = checkpoint["total_chunks"]
                if next_chunk_index == total_chunks:
                    slug = job.get("book_slug")
                    if not slug or not processor._book_repo.get_book(slug):
                        raise PdfJobError(
                            f"PDF job {job_id} completed its chunks but its draft book is missing."
                        )
                    processor._storage.delete_object(job["pdf_b2_key"])
                    _emit_event(processor, job_id, "stage_started", "finalize", "Checking the finished draft")
                    processor._job_repo.update_job(
                        job_id,
                        status=JobStatus.COMPLETED,
                        progress_percent=100,
                        stage_message="Ready for draft review",
                    )
                    _emit_event(processor, job_id, "stage_completed", "finalize", "Draft is ready")
                    _emit_event(processor, job_id, "job_completed", "finalize", "Your book draft is ready to review")
                    processor._storage.delete_object(artifact_key)
                    processor._storage.delete_object(checkpoint_key)
                    _delete_raw_extraction(processor, job_id)
                    return slug

                artifacts = read_archive(
                    processor._storage.download_bytes(artifact_key),
                    checkpoint["source_sha256"],
                )
                if len(artifacts.chunks) != total_chunks:
                    raise PdfJobError(
                        f"PDF job {job_id} checkpoint chunk count does not match its artifact."
                    )
                toc_result = processor._toc_from_dict(artifacts.toc_result)
                extracted = processor._extracted_from_artifacts(artifacts)
                meta = artifacts.metadata
                chunks = list(artifacts.chunks)
                translated_toc_titles = artifacts.translated_toc_titles
                language_mode = artifacts.language_mode or detect_primary_language(
                    artifacts.cleaned_markdown
                ).mode
                if native_amharic:
                    language_mode = LANGUAGE_AMHARIC
                source_mode = "ocr" if artifacts.is_scanned else "native"
                if hasattr(processor._formatter, "set_prompt_context"):
                    if translate_to_amharic:
                        processor._formatter.set_prompt_context(
                            language_mode,
                            source_mode,
                            translate_to_amharic=True,
                            processing_mode=processing_mode,
                        )
                    else:
                        processor._formatter.set_prompt_context(
                            language_mode,
                            source_mode,
                            processing_mode=processing_mode,
                        )
                if (
                    bilingual
                    and processor._translation_formatter is not None
                    and hasattr(processor._translation_formatter, "set_prompt_context")
                ):
                    processor._translation_formatter.set_prompt_context(
                        language_mode, source_mode, translate_to_amharic=True
                    )
                _emit_event(
                    processor,
                    job_id,
                    "language_detected",
                    "structure",
                    "Using the saved document language for AI prompts",
                    {
                        "language_mode": language_mode,
                        "sample": "saved_progress" if artifacts.language_mode else "full_document",
                        "reused": bool(artifacts.language_mode),
                    },
                )
                source_sha256 = checkpoint["source_sha256"]
                accumulator = ChapterContinuationAccumulator.from_checkpoint(
                    toc_result.entries, checkpoint["accumulator"]
                )
                if bilingual:
                    pending_source_chunk = checkpoint.get("pending_source_chunk")
                next_chapter_id = checkpoint["next_chapter_id"]
                previous_tail = str(checkpoint.get("previous_tail") or "")
                logger.info(
                    "PDF resume loaded durable extraction: job_id=%s next_chunk=%d/%d pages=%d",
                    job_id,
                    next_chunk_index + 1,
                    total_chunks,
                    artifacts.page_count,
                )
            else:
                local_pdf: Path | None = None
                if cached_extraction is None:
                    local_pdf = work_dir / "source.pdf"
                    pdf_bytes = processor._storage.download_bytes(job["pdf_b2_key"])
                    if not pdf_bytes.startswith(b"%PDF-"):
                        raise PdfExtractionError("Downloaded object is not a valid PDF (%PDF- missing).")
                    source_sha256 = hashlib.sha256(pdf_bytes).hexdigest()
                    if job.get("pdf_sha256") and source_sha256 != job["pdf_sha256"]:
                        raise PdfJobError(
                            f"PDF job {job_id} source SHA-256 does not match its upload record."
                        )
                    local_pdf.write_bytes(pdf_bytes)
                else:
                    source_sha256 = cached_extraction.source_sha256
                    toc_result = processor._toc_from_dict(cached_extraction.toc_result)
                    extracted = processor._extracted_from_extraction_artifact(cached_extraction)
                    _emit_event(
                        processor,
                        job_id,
                        "extraction_resumed",
                        "prepare",
                        "Loaded the saved PDF text and contents list; skipping TOC scan and OCR",
                        {"pages": extracted.page_count},
                    )

                processor._job_repo.update_job(
                    job_id,
                    status=JobStatus.EXTRACTING,
                    progress_percent=43 if cached_extraction is not None else 10,
                    stage_message=(
                        "Resuming from saved PDF text and contents list..."
                        if cached_extraction is not None
                        else f"Checking for a table of contents in the opening {TOC_SCAN_MAX_PAGES} pages..."
                    ),
                )
                if cached_extraction is None:
                    _emit_event(
                        processor,
                        job_id,
                        "stage_started",
                        "toc",
                        "Checking bookmarks and preview pages for a table of contents",
                        {"pages_to_check": TOC_SCAN_MAX_PAGES},
                    )
                processor._ensure_not_cancelled(job_id)
                toc_started_at = time.monotonic()

                def report_toc_preview_progress(completed_pages: int, total_pages: int) -> None:
                    _emit_event(
                        processor,
                        job_id,
                        "toc_preview_progress",
                        "toc",
                        "Preview pages processed",
                        {
                            "pages_completed": completed_pages,
                            "total_pages": total_pages,
                            "elapsed_seconds": round(time.monotonic() - toc_started_at, 1),
                        },
                    )

                detected_language_mode: str | None = None

                def report_detected_language(language_mode: str, sample: str) -> None:
                    nonlocal detected_language_mode
                    if language_mode == detected_language_mode:
                        return
                    detected_language_mode = language_mode
                    _emit_event(
                        processor,
                        job_id,
                        "language_detected",
                        "toc" if sample != "full_document" else "prepare",
                        "Document language selected for AI prompts",
                        {"language_mode": language_mode, "sample": sample},
                    )

                if cached_extraction is None:
                    if local_pdf is None:
                        raise PdfJobError("PDF source path was not prepared for TOC detection.")
                    toc_result = processor._extractor.detect_toc(
                        local_pdf,
                        work_dir,
                        processor._formatter,
                        language_callback=report_detected_language,
                        preview_progress_callback=report_toc_preview_progress,
                        require_english_only=require_english_source,
                        allow_amharic_native=native_amharic or auto_language_route,
                    )
                if toc_result is None:
                    raise PdfJobError("TOC detection did not produce a result.")
                processor._ensure_not_cancelled(job_id)

                if cached_extraction is not None:
                    stage_msg = "Saved TOC and PDF extraction loaded; preparing chapters..."
                elif toc_result.entries:
                    _emit_event(
                        processor,
                        job_id,
                        "stage_completed",
                        "toc",
                        "Contents list detected",
                        {
                            "source": toc_result.source,
                            "chapter_count": len(toc_result.entries),
                            "entries": [
                                {"index": e.index, "title": e.title, "page_hint": e.page_hint}
                                for e in toc_result.entries
                            ],
                        },
                    )
                    stage_msg = "TOC found; running full-document text and OCR extraction..."
                else:
                    _emit_event(
                        processor,
                        job_id,
                        "toc_fallback_deferred",
                        "toc",
                        "No printed contents list found; chapters will be auto-detected from headings after extraction",
                        {"source": "none"},
                    )
                    stage_msg = "Extracting full PDF text and OCR (will auto-detect chapters from headings)..."

                processor._job_repo.update_job(
                    job_id,
                    status=JobStatus.EXTRACTING,
                    progress_percent=43 if cached_extraction is not None else 15,
                    stage_message=stage_msg,
                )
                if cached_extraction is None:
                    _emit_event(
                        processor,
                        job_id,
                        "stage_started",
                        "extract",
                        "Reading the full PDF and running OCR on scanned pages",
                        {"chapter_count": len(toc_result.entries)},
                    )
                last_reported_page = 0
                if cached_extraction is not None:
                    if extracted is None:
                        raise PdfJobError("Saved PDF extraction did not load correctly.")
                    last_reported_page = extracted.page_count

                def report_extraction_progress(completed_pages: int, total_pages: int) -> None:
                    nonlocal last_reported_page
                    if total_pages <= 0 or completed_pages < 1 or completed_pages > total_pages:
                        raise PdfJobError(
                            f"Extractor reported invalid page progress {completed_pages}/{total_pages}."
                        )
                    progress_percent = 15 + int((completed_pages / total_pages) * 28)
                    processor._ensure_not_cancelled(job_id)
                    processor._job_repo.update_job(
                        job_id,
                        status=JobStatus.EXTRACTING,
                        progress_percent=progress_percent,
                        page_count=total_pages,
                        stage_message=f"Extracting PDF text and OCR: page {completed_pages} of {total_pages}...",
                    )
                    _emit_event(
                        processor,
                        job_id,
                        "page_progress",
                        "extract",
                        "PDF pages processed",
                        {"pages_completed": completed_pages, "total_pages": total_pages},
                    )
                    last_reported_page = completed_pages

                if cached_extraction is None:
                    if local_pdf is None:
                        raise PdfJobError("PDF source path was not prepared for extraction.")
                    extracted = processor._extractor.extract(
                        local_pdf,
                        work_dir,
                        progress_callback=report_extraction_progress,
                    )
                if extracted is None:
                    raise PdfJobError("PDF extraction did not produce a result.")
                if last_reported_page != extracted.page_count:
                    raise PdfJobError("Extractor completed without reporting progress for every PDF page.")

                if cached_extraction is None:
                    _emit_event(
                        processor,
                        job_id,
                        "stage_completed",
                        "extract",
                        "Full-document extraction finished",
                        {
                            "pages_completed": extracted.page_count,
                            "total_pages": extracted.page_count,
                            "is_scanned": extracted.is_scanned,
                            "image_count": len(extracted.images),
                        },
                    )
                    _save_raw_extraction(
                        processor,
                        job_id,
                        source_sha256,
                        extracted,
                        toc_result,
                    )

                _emit_event(
                    processor,
                    job_id,
                    "stage_started",
                    "prepare",
                    "Cleaning extracted text, finalizing chapter map, and preparing chunks",
                )
                cleaned_raw = ChapterBuilder.strip_recurring_margin_lines(extracted.raw_markdown)
                if not cleaned_raw.strip():
                    raise PdfExtractionError("No readable text could be extracted from this PDF.")
                if not toc_result.entries:
                    cleaned_raw = _trim_and_report_back_matter(
                        processor,
                        job_id,
                        cleaned_raw,
                        all_toc_entries=toc_result.all_entries,
                    )

                language_detection = detect_primary_language(cleaned_raw)
                language_mode = language_detection.mode
                if native_amharic:
                    language_mode = LANGUAGE_AMHARIC
                    bilingual = False
                elif auto_language_route:
                    if language_mode == LANGUAGE_AMHARIC:
                        native_amharic = True
                        bilingual = False
                        language_mode = LANGUAGE_AMHARIC
                        processor._job_repo.update_job(
                            job_id,
                            status=JobStatus.EXTRACTING,
                            source_language="am",
                            return_updated=False,
                        )
                    elif language_mode == LANGUAGE_ENGLISH:
                        processor._job_repo.update_job(
                            job_id,
                            status=JobStatus.EXTRACTING,
                            source_language="en",
                            return_updated=False,
                        )
                    else:
                        raise PdfExtractionError(LANGUAGE_SELECTION_ERROR)
                elif require_english_source and language_mode != LANGUAGE_ENGLISH:
                    raise PdfExtractionError(ENGLISH_ONLY_TRANSLATION_ERROR)
                report_detected_language(language_mode, "full_document")
                source_mode = "ocr" if extracted.is_scanned else "native"
                if hasattr(processor._formatter, "set_prompt_context"):
                    if translate_to_amharic:
                        processor._formatter.set_prompt_context(
                            language_mode,
                            source_mode,
                            translate_to_amharic=True,
                            processing_mode=processing_mode,
                        )
                    else:
                        processor._formatter.set_prompt_context(
                            language_mode,
                            source_mode,
                            processing_mode=processing_mode,
                        )
                if (
                    bilingual
                    and processor._translation_formatter is not None
                    and hasattr(processor._translation_formatter, "set_prompt_context")
                ):
                    processor._translation_formatter.set_prompt_context(
                        language_mode, source_mode, translate_to_amharic=True
                    )
                logger.info(
                    "PDF Stage 5 prompt context selected: language=%s source=%s scanned=%s",
                    language_mode,
                    source_mode,
                    extracted.is_scanned,
                )

                # Resolve TOC: calibrate printed TOC hints, or auto-detect chapters from full-book headings
                if not toc_result.entries:
                    toc_result = infer_toc_from_headings(cleaned_raw, formatter=processor._formatter)
                    _emit_event(
                        processor,
                        job_id,
                        "stage_completed",
                        "toc",
                        "Chapters auto-detected from document headings",
                        {
                            "source": toc_result.source,
                            "chapter_count": len(toc_result.entries),
                            "entries": [
                                {"index": e.index, "title": e.title, "page_hint": e.page_hint}
                                for e in toc_result.entries
                            ],
                        },
                    )
                elif toc_result.source not in ("bookmarks", "inferred_headings", "inferred_headings_ai", "inferred_sections"):
                    calibrated_entries, page_offset = calibrate_page_hints(
                        toc_result.entries,
                        cleaned_raw,
                        toc_pdf_pages=toc_result.toc_pdf_pages,
                    )
                    calibrated_all_entries, _ = calibrate_page_hints(
                        toc_result.all_entries,
                        cleaned_raw,
                        toc_pdf_pages=toc_result.toc_pdf_pages,
                    )
                    toc_result = TocDetectionResult(
                        entries=tuple(calibrated_entries),
                        all_entries=tuple(calibrated_all_entries),
                        source=toc_result.source,
                        page_offset=page_offset,
                        toc_pdf_pages=toc_result.toc_pdf_pages,
                    )

                # Persist the finalized TOC before metadata/translation calls so a
                # provider failure can resume without rescanning the PDF or TOC.
                _save_raw_extraction(
                    processor,
                    job_id,
                    source_sha256,
                    extracted,
                    toc_result,
                    metadata=cached_extraction.metadata if cached_extraction else None,
                    translated_toc_titles=(
                        cached_extraction.translated_toc_titles if cached_extraction else None
                    ),
                )
                cleaned_raw = _trim_and_report_back_matter(
                    processor,
                    job_id,
                    cleaned_raw,
                    chapter_entries=toc_result.entries,
                    all_toc_entries=toc_result.all_entries,
                )

                if translate_to_amharic or bilingual:
                    chunks = ChapterBuilder.chunk_markdown(
                        cleaned_raw, max_chars=ChapterBuilder.MAX_ETHIOPIC_CHUNK_CHARS
                    )
                    effective_chunk_ceiling = ChapterBuilder.MAX_ETHIOPIC_CHUNK_CHARS
                else:
                    chunks = ChapterBuilder.chunk_markdown(cleaned_raw)
                    effective_chunk_ceiling = ChapterBuilder.effective_max_chars(cleaned_raw)
                if not chunks:
                    raise PdfExtractionError("No readable text could be extracted from this PDF.")

                _emit_event(
                    processor,
                    job_id,
                    "chunking_complete",
                    "prepare",
                    "Extracted text divided into script-aware processing chunks",
                    {
                        "chunk_count": len(chunks),
                        "max_chunk_chars": effective_chunk_ceiling,
                    },
                )
                processor._job_repo.update_job(
                    job_id,
                    status=JobStatus.FORMATTING,
                    progress_percent=45,
                    page_count=extracted.page_count,
                    is_scanned=extracted.is_scanned,
                    stage_message=f"Detected {len(toc_result.entries)} chapters; analyzing book metadata...",
                )
                _emit_event(processor, job_id, "metadata_started", "prepare", "Preparing the book title and display details")
                meta = cached_extraction.metadata if cached_extraction else None
                if meta is None:
                    meta = processor._formatter.extract_metadata(cleaned_raw, extracted.pdf_meta)
                    _save_raw_extraction(
                        processor,
                        job_id,
                        source_sha256,
                        extracted,
                        toc_result,
                        metadata=meta,
                    )
                else:
                    _emit_event(
                        processor,
                        job_id,
                        "metadata_resumed",
                        "prepare",
                        "Loaded saved book details; skipping metadata extraction",
                    )
                _emit_event(processor, job_id, "metadata_completed", "prepare", "Book details prepared")

                translated_toc_titles: dict[int, str] | None = None
                if bilingual:
                    translated_toc_titles = {}
                elif translate_to_amharic and hasattr(processor._formatter, "translate_toc_titles"):
                    translated_toc_titles = (
                        cached_extraction.translated_toc_titles
                        if cached_extraction
                        and cached_extraction.translated_toc_titles is not None
                        else processor._formatter.translate_toc_titles(toc_result.entries)
                    )
                _save_raw_extraction(
                    processor,
                    job_id,
                    source_sha256,
                    extracted,
                    toc_result,
                    metadata=meta,
                    translated_toc_titles=translated_toc_titles,
                )

                artifacts = PersistedPdfArtifacts(
                    source_sha256=source_sha256,
                    cleaned_markdown=cleaned_raw,
                    chunks=tuple(chunks),
                    toc_result=processor._toc_to_dict(toc_result),
                    metadata=meta,
                    page_count=extracted.page_count,
                    is_scanned=extracted.is_scanned,
                    pdf_meta=extracted.pdf_meta,
                    cover_webp=extracted.cover_webp,
                    images=tuple(
                        (image.filename, image.data, image.content_type)
                        for image in extracted.images
                    ),
                    filename_map=extracted.filename_map,
                    pdf_toc=extracted.pdf_toc,
                    text_only_scanned_pdf=extracted.text_only_scanned_pdf,
                    language_mode=language_mode,
                    translated_toc_titles=translated_toc_titles,
                )
                total_chunks = len(chunks)
                accumulator = ChapterContinuationAccumulator(toc_result.entries)
                next_chunk_index = 0
                next_chapter_id = 1
                previous_tail = ""
                processor._storage.upload_bytes(
                    artifact_key, build_archive(artifacts), "application/zip"
                )
                checkpoint = processor._checkpoint(
                    job_id,
                    source_sha256,
                    artifact_key,
                    next_chunk_index,
                    total_chunks,
                    next_chapter_id,
                    accumulator,
                    previous_tail=previous_tail,
                    bilingual=bilingual,
                )
                processor._save_checkpoint(checkpoint_key, checkpoint)
                _emit_event(
                    processor,
                    job_id,
                    "stage_completed",
                    "prepare",
                    "Text preparation and book details finished",
                    {"chunk_count": total_chunks},
                )

            slug = job.get("book_slug")
            existing_book = processor._book_repo.get_book(slug) if slug else None
            if existing_book:
                if existing_book["owner_username"] != job["owner_username"]:
                    raise PdfJobError(f"PDF job {job_id} points to a draft owned by another user.")
                if not checkpoint_exists:
                    processor._book_repo.clear_chapters(slug)
            else:
                if (
                    not isinstance(slug, str)
                    or len(slug) > 120
                    or SLUG_RE.fullmatch(slug) is None
                ):
                    slug = ChapterBuilder.build_slug(
                        meta["title_en"],
                        lambda candidate: processor._book_repo.get_book(candidate) is not None,
                    )
                    processor._job_repo.update_job(
                        job_id,
                        status=JobStatus.FORMATTING,
                        progress_percent=50,
                        book_slug=slug,
                        stage_message="Creating draft book before chapter structuring...",
                    )
                cover_key = f"books/{slug}/cover-display.webp" if extracted.cover_webp else None
                languages = (
                    ["en", "am"]
                    if bilingual
                    else (
                        ["am"]
                        if translate_to_amharic or native_amharic
                        else [str(lang).strip().lower() for lang in meta["languages"] if str(lang).strip()]
                    )
                )
                processor._book_repo.create_book(
                    slug=slug,
                    owner_username=job["owner_username"],
                    title_en=str(meta["title_en"]).strip(),
                    title_am=str(meta["title_am"]).strip(),
                    author_en=str(meta.get("author_en") or "").strip(),
                    author_am=str(meta.get("author_am") or meta.get("author_en") or "").strip(),
                    description_en=str(meta.get("description_en") or "").strip(),
                    description_am=str(meta.get("description_am") or "").strip(),
                    cover_key=cover_key,
                    languages=languages or ["am"],
                    chapter_label_en=str(meta.get("chapter_label_en") or "Chapter").strip(),
                    chapter_label_am=str(meta.get("chapter_label_am") or "ምዕራፍ").strip(),
                    status=BookStatus.DRAFT,
                )
                _emit_event(
                    processor,
                    job_id,
                    "draft_created",
                    "prepare",
                    "Draft book created for review as chapters are processed",
                    {"book_slug": slug},
                )

            # The extraction checkpoint is durable before draft creation and asset
            # persistence. Reconcile missing objects on every attempt so a retry can
            # recover from an interruption between those steps. Drop the worker's
            # cached DB connection before potentially lengthy B2 writes; Neon may
            # close an idle connection while thousands of images are uploaded.
            processor._job_repo.db_service.close_db()
            asset_started_at = time.monotonic()
            existing_asset_keys: set[str] | None = None
            list_object_keys = getattr(processor._storage, "list_object_keys", None)
            if checkpoint_exists and callable(list_object_keys):
                existing_asset_keys = cast(
                    set[str] | None, list_object_keys(f"books/{slug}/")
                )
                if existing_asset_keys is not None:
                    logger.info(
                        "PDF existing assets listed: job_id=%s objects=%d",
                        job_id,
                        len(existing_asset_keys),
                    )

            def asset_exists(object_key: str) -> bool:
                if existing_asset_keys is not None:
                    return object_key in existing_asset_keys
                return processor._storage.object_exists(object_key)

            if extracted.cover_webp:
                cover_variants = optimize_cover_variants(extracted.cover_webp)
                for size, image_bytes in cover_variants.items():
                    object_key = f"books/{slug}/cover-{size}.webp"
                    if not checkpoint_exists or not asset_exists(object_key):
                        processor._storage.upload_bytes(
                            object_key, image_bytes, "image/webp"
                        )
            image_count = len(extracted.images)
            logger.info(
                "PDF image asset persistence started: job_id=%s images=%d",
                job_id,
                image_count,
            )
            for image_index, image in enumerate(extracted.images, start=1):
                object_key = f"books/{slug}/images/{image.filename}"
                if not checkpoint_exists or not asset_exists(object_key):
                    processor._storage.upload_bytes(
                        object_key, image.data, image.content_type
                    )
                if image_index % 250 == 0 or image_index == image_count:
                    logger.info(
                        "PDF image asset persistence progress: job_id=%s images=%d/%d elapsed_seconds=%.1f",
                        job_id,
                        image_index,
                        image_count,
                        time.monotonic() - asset_started_at,
                    )

            logger.info(
                "PDF asset persistence finished: job_id=%s images=%d elapsed_seconds=%.1f",
                job_id,
                image_count,
                time.monotonic() - asset_started_at,
            )
            languages = (
                ["en", "am"]
                if bilingual
                else (
                    ["am"]
                    if translate_to_amharic or native_amharic
                    else [str(lang).strip().lower() for lang in meta["languages"] if str(lang).strip()]
                )
            )
            primary_lang = languages[0] if languages else "am"
            total_chunks = len(chunks)
            if checkpoint_exists:
                processor._book_repo.delete_chapters_from(slug, next_chapter_id)

            processor._job_repo.update_job(
                job_id,
                status=JobStatus.FORMATTING,
                progress_percent=50 + int((next_chunk_index / total_chunks) * 42),
                page_count=extracted.page_count,
                is_scanned=extracted.is_scanned,
                stage_message=f"Structuring {len(toc_result.entries)} chapters ({next_chunk_index}/{total_chunks} chunks)...",
            )
            _emit_event(
                processor,
                job_id,
                "stage_started",
                "structure",
                "AI is cleaning the text and organizing it against the chapter map",
                {
                    "chunk_count": total_chunks,
                    "chapter_count": len(toc_result.entries),
                    "starting_chunk": next_chunk_index + 1 if next_chunk_index < total_chunks else total_chunks,
                },
            )

            translation_recovery_count = 0
            for idx in range(next_chunk_index, total_chunks):
                chunk_md = chunks[idx]
                processor._ensure_not_cancelled(job_id)
                is_final_chunk = idx + 1 >= total_chunks
                chunk_pages = [int(page) for page in re.findall(r"<!--\s*page\s+(\d+)\s*-->", chunk_md)]
                _emit_event(
                    processor,
                    job_id,
                    "chunk_started",
                    "structure",
                    "Structuring PDF text chunk",
                    {
                        "chunk_index": idx + 1,
                        "chunk_count": total_chunks,
                        "start_page": min(chunk_pages) if chunk_pages else None,
                        "end_page": max(chunk_pages) if chunk_pages else None,
                    },
                )

                prev_open_index = accumulator.open_index
                if bilingual:
                    context_tail = previous_tail
                    if pending_source_chunk is not None:
                        if pending_source_chunk["chunk_index"] != idx:
                            raise PdfJobError("Pending bilingual source chunk does not match the resume position.")
                        english_closed = _closed_chapters_from_checkpoint(
                            pending_source_chunk["closed_chapters"]
                        )
                        result_tail = pending_source_chunk["previous_tail"]
                        context_tail = pending_source_chunk["context_tail"]
                        raw_parts = pending_source_chunk.get("translation_parts")
                        if isinstance(raw_parts, list):
                            translation_parts = [ChapterPart.from_payload(item) for item in raw_parts]
                        else:
                            translation_parts, next_chapter_id = processor._build_bilingual_translation_parts(
                                job_id=job_id,
                                slug=slug,
                                chapters=english_closed,
                                filename_map=extracted.filename_map,
                                start_chapter_id=next_chapter_id,
                            )
                            pending_source_chunk = {
                                **pending_source_chunk,
                                "translation_parts": [part.to_payload() for part in translation_parts],
                            }
                            processor._save_checkpoint(
                                checkpoint_key,
                                processor._checkpoint(
                                    job_id,
                                    source_sha256,
                                    artifact_key,
                                    idx,
                                    total_chunks,
                                    next_chapter_id,
                                    accumulator,
                                    previous_tail=context_tail,
                                    bilingual=True,
                                    pending_source_chunk=pending_source_chunk,
                                ),
                            )
                    else:
                        english_closed, result_tail, source_segment_indices = _process_chunk_with_recovery(
                            processor=processor,
                            job_id=job_id,
                            accumulator=accumulator,
                            chunk_md=chunk_md,
                            chunk_index=idx,
                            total_chunks=total_chunks,
                            is_scanned=extracted.is_scanned,
                            text_only_scanned_pdf=extracted.text_only_scanned_pdf,
                            is_final_chunk=is_final_chunk,
                            previous_tail=context_tail,
                            formatter=processor._formatter,
                        )
                        translation_parts, next_chapter_id = processor._build_bilingual_translation_parts(
                            job_id=job_id,
                            slug=slug,
                            chapters=english_closed,
                            filename_map=extracted.filename_map,
                            start_chapter_id=next_chapter_id,
                        )
                        pending_source_chunk = {
                            "chunk_index": idx,
                            "closed_chapters": _closed_chapters_to_checkpoint(english_closed),
                            "segment_indices": source_segment_indices,
                            "context_tail": context_tail,
                            "previous_tail": result_tail,
                            "translation_parts": [part.to_payload() for part in translation_parts],
                        }
                        processor._save_checkpoint(
                            checkpoint_key,
                            processor._checkpoint(
                                job_id,
                                source_sha256,
                                artifact_key,
                                idx,
                                total_chunks,
                                next_chapter_id,
                                accumulator,
                                previous_tail=context_tail,
                                bilingual=True,
                                pending_source_chunk=pending_source_chunk,
                            ),
                        )

                    processor._persist_bilingual_english_parts(slug, translation_parts)
                    for part in translation_parts:
                        existing_translation = processor._book_repo.get_chapter(
                            slug, part.chapter_id, language="am"
                        )
                        if existing_translation:
                            continue
                        _emit_event(
                            processor,
                            job_id,
                            "translation_started",
                            "translation",
                            "Translating a saved English chapter part into Amharic",
                            {
                                "chapter_id": part.chapter_id,
                                "source_chapter_index": part.source_chapter_index,
                                "part_index": part.part_index,
                                "part_count": part.part_count,
                            },
                        )
                        try:
                            translated_title, translated_markdown = _translate_chapter_part_with_retry(
                                processor, job_id, part
                            )
                        except FormatterRecoverableRequestError as translation_exc:
                            _mark_translation_source_for_review(processor, slug, part)
                            translation_recovery_count += 1
                            _emit_event(
                                processor,
                                job_id,
                                "translation_fallback_retained",
                                "translation",
                                "English source was retained because Amharic translation failed; review is required",
                                {
                                    "chapter_id": part.chapter_id,
                                    "source_chapter_index": part.source_chapter_index,
                                    "part_index": part.part_index,
                                    "failure_kind": _validation_kind(translation_exc),
                                },
                            )
                            continue
                        processor._persist_bilingual_amharic_part(
                            slug, part, translated_title, translated_markdown
                        )
                        _emit_event(
                            processor,
                            job_id,
                            "translation_completed",
                            "translation",
                            "Amharic translation saved for this English chapter part",
                            {
                                "chapter_id": part.chapter_id,
                                "source_chapter_index": part.source_chapter_index,
                                "part_index": part.part_index,
                                "part_count": part.part_count,
                            },
                        )
                    newly_closed = english_closed
                    previous_tail = result_tail
                    pending_source_chunk = None
                    checkpoint = processor._checkpoint(
                        job_id,
                        source_sha256,
                        artifact_key,
                        idx + 1,
                        total_chunks,
                        next_chapter_id,
                        accumulator,
                        previous_tail=previous_tail,
                        bilingual=True,
                    )
                else:
                    newly_closed, previous_tail, _ = _process_chunk_with_recovery(
                        processor=processor,
                        job_id=job_id,
                        accumulator=accumulator,
                        chunk_md=chunk_md,
                        chunk_index=idx,
                        total_chunks=total_chunks,
                        is_scanned=extracted.is_scanned,
                        text_only_scanned_pdf=extracted.text_only_scanned_pdf,
                        is_final_chunk=is_final_chunk,
                        previous_tail=previous_tail,
                        translate_to_amharic=translate_to_amharic,
                        processing_mode=processing_mode,
                    )
                    next_chapter_id = processor._persist_closed_chapters(
                        slug=slug,
                        closed_chapters=newly_closed,
                        primary_lang=primary_lang,
                        filename_map=extracted.filename_map,
                        start_chapter_id=next_chapter_id,
                        translated_titles=translated_toc_titles,
                    )
                    checkpoint = processor._checkpoint(
                        job_id,
                        source_sha256,
                        artifact_key,
                        idx + 1,
                        total_chunks,
                        next_chapter_id,
                        accumulator,
                        previous_tail=previous_tail,
                    )
                logger.info(
                    "PDF chunk assembled: job_id=%s chunk=%d/%d prev_open_index=%s newly_closed_count=%d next_open_index=%s pending_chars=%d",
                    job_id,
                    idx + 1,
                    total_chunks,
                    prev_open_index,
                    len(newly_closed),
                    accumulator.open_index,
                    accumulator.pending_chars,
                )
                processor._save_checkpoint(checkpoint_key, checkpoint)

                _emit_event(
                    processor,
                    job_id,
                    "chunk_completed",
                    "structure",
                    "Section saved; the next section can continue from this checkpoint",
                    {
                        "chunk_index": idx + 1,
                        "chunk_count": total_chunks,
                        "ready_chapters": next_chapter_id - 1,
                        "new_chapters": len(newly_closed),
                        "closed_chapters": [
                            {"title": ch.title, "start_page": ch.start_page, "end_page": ch.end_page}
                            for ch in newly_closed
                        ],
                        "start_page": min(chunk_pages) if chunk_pages else None,
                        "end_page": max(chunk_pages) if chunk_pages else None,
                    },
                )
                pct = 50 + int(((idx + 1) / total_chunks) * 42)
                processor._job_repo.update_job(
                    job_id,
                    status=JobStatus.FORMATTING,
                    progress_percent=pct,
                    stage_message=f"Structured {next_chapter_id - 1} chapters ({idx + 1}/{total_chunks} chunks)...",
                )

            processor._ensure_not_cancelled(job_id)
            _emit_event(processor, job_id, "stage_started", "finalize", "Checking the finished draft")

            if next_chapter_id <= 1:
                raise PdfExtractionError("Failed to organize extracted text into any chapters.")

            # Non-fatal completion with review notice when some TOC entries could not be confidently placed
            missing = accumulator.missing_entries()
            if missing:
                logger.warning(
                    "PDF draft completed with %d unmatched TOC chapter(s) flagged for review: %s",
                    len(missing),
                    ", ".join(e.title for e in missing),
                )
                _emit_event(
                    processor,
                    job_id,
                    "toc_chapters_need_review",
                    "finalize",
                    "Draft completed; some contents-list chapters were not confidently placed and need review",
                    {
                        "missing_count": len(missing),
                        "titles": [entry.title for entry in missing],
                    },
                )
                final_stage_msg = f"Ready for draft review ({len(missing)} TOC entries need review)"
            else:
                final_stage_msg = "Ready for draft review"
            if translation_recovery_count:
                final_stage_msg += (
                    f" ({translation_recovery_count} Amharic translation(s) need review)"
                )

            processor._job_repo.update_job(
                job_id,
                status=JobStatus.COMPLETED,
                progress_percent=100,
                book_slug=slug,
                stage_message=final_stage_msg,
            )
            _emit_event(
                processor,
                job_id,
                "stage_completed",
                "finalize",
                "Draft is ready",
                {"ready_chapters": next_chapter_id - 1, "book_slug": slug},
            )
            _emit_event(processor, job_id, "job_completed", "finalize", "Your book draft is ready to review")
            processor._storage.delete_object(artifact_key)
            processor._storage.delete_object(checkpoint_key)
            _delete_raw_extraction(processor, job_id)
            processor._storage.delete_object(job["pdf_b2_key"])
            return slug

    except Exception as exc:
        latest_job = processor._job_repo.get_job(job_id)
        latest_status = latest_job.get("status") if latest_job else None
        was_cancelled = latest_status in {JobStatus.CANCELLING, JobStatus.CANCELLED} or bool(
            latest_status == JobStatus.FAILED
            and latest_job.get("error_message") == "Cancelled by user"
        )
        if was_cancelled:
            try:
                cancelled_stage = processor._job_repo.get_latest_stage(job_id) if hasattr(
                    processor._job_repo, "get_latest_stage"
                ) else "startup"
                if latest_status == JobStatus.CANCELLING:
                    processor._job_repo.update_job(
                        job_id,
                        status=JobStatus.CANCELLED,
                        stage_message="Processing cancelled by the user",
                        error_message="Cancelled by user",
                        allow_from_cancelling=True,
                    )
                if latest_status != JobStatus.CANCELLED:
                    _emit_event(
                        processor,
                        job_id,
                        "job_cancelled",
                        cancelled_stage or "startup",
                        "The worker reached a safe stopping point and exited",
                    )
            except Exception:
                logger.warning("Could not record worker cancellation confirmation for job %s", job_id)
        elif latest_job and latest_job["status"] != JobStatus.COMPLETED:
            if hasattr(processor._job_repo, "get_latest_stage"):
                current_stage = processor._job_repo.get_latest_stage(job_id)
            else:
                current_events = processor._job_repo.list_events(job_id, limit=500)
                current_stage = next(
                    (
                        event.get("stage")
                        for event in reversed(current_events)
                        if event.get("event_type") == "stage_started"
                    ),
                    "startup",
                )
            _emit_event(
                processor,
                job_id,
                "job_failed",
                current_stage,
                "Processing stopped before the draft was complete",
                {"failure_kind": type(exc).__name__},
            )
            processor._job_repo.update_job(
                job_id,
                status=JobStatus.FAILED,
                error_message=str(exc)[:1000],
            )
        raise
