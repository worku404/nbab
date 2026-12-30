"""Stage 4: TOC detection, language classification, prompt context binding, and page calibration."""

from __future__ import annotations

import logging
from pathlib import Path
import time
from typing import Any, Callable

from app.services.pdf_jobs import JobStatus, PdfJobError
from worker.language_detection import (
    LANGUAGE_AMHARIC,
    LANGUAGE_ENGLISH,
    detect_primary_language,
)
from worker.stages.events import emit_event
from worker.stages.s2_job_mode import JobModeConfig, bind_formatter_hooks
from worker.stages.s3_extract_pdf import (
    ENGLISH_ONLY_TRANSLATION_ERROR,
    LANGUAGE_SELECTION_ERROR,
)
from worker.toc_detector import (
    TOC_SCAN_MAX_PAGES,
    PdfExtractionError,
    TocDetectionResult,
    calibrate_page_hints,
    infer_toc_from_headings,
)


logger = logging.getLogger(__name__)


def detect_initial_toc(
    processor: Any,
    job_id: str,
    local_pdf: Path | None,
    work_dir: Path,
    mode: JobModeConfig,
    *,
    cached_extraction: Any,
    cached_toc: Any,
) -> tuple[TocDetectionResult, Callable[[str, str], None]]:
    """Run Stage 4a preview TOC detection and return `(toc_result, report_detected_language)`."""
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
        emit_event(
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
        emit_event(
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
        emit_event(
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
        toc_formatter = processor._toc_formatter or processor._formatter
        toc_result = processor._extractor.detect_toc(
            local_pdf,
            work_dir,
            toc_formatter,
            language_callback=report_detected_language,
            preview_progress_callback=report_toc_preview_progress,
            require_english_only=mode.require_english_source,
            allow_amharic_native=mode.native_amharic or mode.auto_language_route,
        )
    else:
        toc_result = cached_toc

    if toc_result is None:
        raise PdfJobError("TOC detection did not produce a result.")
    processor._ensure_not_cancelled(job_id)

    if cached_extraction is not None:
        stage_msg = "Saved TOC and PDF extraction loaded; preparing chapters..."
    elif toc_result.entries:
        emit_event(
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
        emit_event(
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
        emit_event(
            processor,
            job_id,
            "stage_started",
            "extract",
            "Reading the full PDF and running OCR on scanned pages",
            {"chapter_count": len(toc_result.entries)},
        )
    return toc_result, report_detected_language


def resolve_language_and_prompt_context(
    processor: Any,
    job_id: str,
    cleaned_raw: str,
    is_scanned: bool,
    mode: JobModeConfig,
    report_detected_language: Callable[[str, str], None],
) -> tuple[str, str]:
    """Detect full-document language, validate language rules, and bind formatter prompt context."""
    language_detection = detect_primary_language(cleaned_raw)
    language_mode = language_detection.mode
    if mode.native_amharic:
        language_mode = LANGUAGE_AMHARIC
        mode.bilingual = False
    elif mode.auto_language_route:
        if language_mode == LANGUAGE_AMHARIC:
            mode.native_amharic = True
            mode.bilingual = False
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
            if processor._route_auto_english_to_amharic:
                processor.activate_english_bilingual_route()
                mode.bilingual = True
                bind_formatter_hooks(
                    processor,
                    job_id,
                    bilingual=True,
                    emit_worker_started=False,
                )
                emit_event(
                    processor,
                    job_id,
                    "provider_route_selected",
                    "prepare",
                    "English source detected; routing source formatting to Groq and translation to Gemini",
                    {
                        "provider": getattr(processor._formatter, "provider", "unknown"),
                        "translation_provider": getattr(
                            processor._translation_formatter, "provider", "unknown"
                        ),
                    },
                )
        else:
            raise PdfExtractionError(LANGUAGE_SELECTION_ERROR)
    elif mode.require_english_source and language_mode != LANGUAGE_ENGLISH:
        raise PdfExtractionError(ENGLISH_ONLY_TRANSLATION_ERROR)

    report_detected_language(language_mode, "full_document")
    source_mode = "ocr" if is_scanned else "native"
    bind_prompt_context_for_resume(
        processor,
        language_mode=language_mode,
        source_mode=source_mode,
        mode=mode,
    )
    logger.info(
        "PDF Stage 5 prompt context selected: language=%s source=%s scanned=%s",
        language_mode,
        source_mode,
        is_scanned,
    )
    return language_mode, source_mode


def bind_prompt_context_for_resume(
    processor: Any,
    *,
    language_mode: str,
    source_mode: str,
    mode: JobModeConfig,
) -> None:
    if hasattr(processor._formatter, "set_prompt_context"):
        if mode.translate_to_amharic:
            processor._formatter.set_prompt_context(
                language_mode,
                source_mode,
                translate_to_amharic=True,
                processing_mode=mode.processing_mode,
            )
        else:
            processor._formatter.set_prompt_context(
                language_mode,
                source_mode,
                processing_mode=mode.processing_mode,
            )
    if (
        mode.bilingual
        and processor._translation_formatter is not None
        and hasattr(processor._translation_formatter, "set_prompt_context")
    ):
        processor._translation_formatter.set_prompt_context(
            language_mode, source_mode, translate_to_amharic=True
        )


def finalize_toc_map(
    processor: Any,
    job_id: str,
    toc_result: TocDetectionResult,
    cleaned_raw: str,
) -> TocDetectionResult:
    """Resolve missing TOC via headings or calibrate printed TOC page offsets."""
    if not toc_result.entries:
        toc_formatter = processor._toc_formatter or processor._formatter
        resolved = infer_toc_from_headings(cleaned_raw, formatter=toc_formatter)
        emit_event(
            processor,
            job_id,
            "stage_completed",
            "toc",
            "Chapters auto-detected from document headings",
            {
                "source": resolved.source,
                "chapter_count": len(resolved.entries),
                "entries": [
                    {"index": e.index, "title": e.title, "page_hint": e.page_hint}
                    for e in resolved.entries
                ],
            },
        )
        return resolved

    if toc_result.source not in ("bookmarks", "inferred_headings", "inferred_headings_ai", "inferred_sections"):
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
        return TocDetectionResult(
            entries=tuple(calibrated_entries),
            all_entries=tuple(calibrated_all_entries),
            source=toc_result.source,
            page_offset=page_offset,
            toc_pdf_pages=toc_result.toc_pdf_pages,
        )

    return toc_result
