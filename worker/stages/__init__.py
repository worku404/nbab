"""Modular stage modules (`s1`..`s8`) for resumable PDF processing."""

from worker.stages.events import (
    delete_raw_extraction,
    emit_event,
    make_retry_observer,
    save_raw_extraction,
)
from worker.stages.s1_validate_download import (
    download_source_pdf,
    load_cached_raw_extraction,
    restore_cached_extraction_state,
)
from worker.stages.s2_job_mode import (
    JobModeConfig,
    bind_formatter_hooks,
    ensure_not_cancelled_at_startup,
    resolve_job_mode,
)
from worker.stages.s3_extract_pdf import (
    ENGLISH_ONLY_TRANSLATION_ERROR,
    LANGUAGE_SELECTION_ERROR,
    PDF_EXTRACTION_MAX_WORKERS,
    ExtractedBook,
    ExtractedImage,
    PdfExtractor,
    PyMuPdfExtractor,
    extract_full_document,
)
from worker.stages.s4_detect_toc import (
    bind_prompt_context_for_resume,
    detect_initial_toc,
    finalize_toc_map,
    resolve_language_and_prompt_context,
)
from worker.stages.s5_prepare_chunks import (
    build_chunks_and_metadata,
    trim_and_report_back_matter,
)
from worker.stages.s6_format_chunks import (
    MAX_BISECT_DEPTH,
    process_chunk_with_recovery,
    structured_segment_indices,
    validate_segment_alignment,
    validation_kind,
)
from worker.stages.s7_translate_chapters import (
    closed_chapters_from_checkpoint,
    closed_chapters_to_checkpoint,
    mark_translation_source_for_review,
    process_bilingual_chunk,
    translate_chapter_part_with_retry,
)
from worker.stages.s8_persist_book import (
    ensure_draft_book_and_upload_assets,
    finalize_completed_job,
    record_job_failure_or_cancel,
    resolve_book_languages,
)

__all__ = [
    "ENGLISH_ONLY_TRANSLATION_ERROR",
    "ExtractedBook",
    "ExtractedImage",
    "JobModeConfig",
    "LANGUAGE_SELECTION_ERROR",
    "MAX_BISECT_DEPTH",
    "PDF_EXTRACTION_MAX_WORKERS",
    "PdfExtractor",
    "PyMuPdfExtractor",
    "bind_formatter_hooks",
    "bind_prompt_context_for_resume",
    "build_chunks_and_metadata",
    "closed_chapters_from_checkpoint",
    "closed_chapters_to_checkpoint",
    "delete_raw_extraction",
    "detect_initial_toc",
    "download_source_pdf",
    "emit_event",
    "ensure_draft_book_and_upload_assets",
    "ensure_not_cancelled_at_startup",
    "extract_full_document",
    "finalize_completed_job",
    "finalize_toc_map",
    "load_cached_raw_extraction",
    "make_retry_observer",
    "mark_translation_source_for_review",
    "process_bilingual_chunk",
    "process_chunk_with_recovery",
    "record_job_failure_or_cancel",
    "resolve_book_languages",
    "resolve_job_mode",
    "resolve_language_and_prompt_context",
    "restore_cached_extraction_state",
    "save_raw_extraction",
    "structured_segment_indices",
    "translate_chapter_part_with_retry",
    "trim_and_report_back_matter",
    "validate_segment_alignment",
    "validation_kind",
]
