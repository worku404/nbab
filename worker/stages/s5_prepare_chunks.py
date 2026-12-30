"""Stage 5: Margin cleanup, back-matter trimming, script-aware chunking, metadata, and checkpoints."""

from __future__ import annotations

import logging
from typing import Any

from app.services.pdf_jobs import JobStatus
from worker.chapters.back_matter import trim_back_matter_markdown
from worker.chapters.chapter_accumulator import ChapterContinuationAccumulator
from worker.chapters.chapter_builder import ChapterBuilder
from worker.pdf_job_artifacts import PersistedPdfArtifacts, build_archive
from worker.stages.events import emit_event, save_raw_extraction
from worker.stages.s2_job_mode import JobModeConfig
from worker.toc_detector import PdfExtractionError, TocDetectionResult


logger = logging.getLogger(__name__)


def trim_and_report_back_matter(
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
        logger.warning(
            "Back-matter boundary unresolved for job %s (%s); continuing to AI without local trimming.",
            job_id,
            ", ".join(titles),
        )
        emit_event(
            processor,
            job_id,
            "back_matter_boundary_unresolved",
            "prepare",
            "Detected back matter but could not safely locate its start; continuing to AI without local trimming",
            {"titles": titles, "action": "continued_to_ai"},
        )
        return result.markdown
    if result.removed_chars:
        emit_event(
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


def build_chunks_and_metadata(
    processor: Any,
    job_id: str,
    *,
    cleaned_raw: str,
    extracted: Any,
    toc_result: TocDetectionResult,
    source_sha256: str,
    language_mode: str,
    mode: JobModeConfig,
    cached_extraction: Any,
    artifact_key: str,
    checkpoint_key: str,
) -> tuple[list[str], dict[str, Any], dict[int, str] | None, ChapterContinuationAccumulator, int, int, str]:
    """Chunk cleaned markdown, infer metadata/TOC titles, and persist extraction artifacts + checkpoint."""
    save_raw_extraction(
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
    cleaned_raw = trim_and_report_back_matter(
        processor,
        job_id,
        cleaned_raw,
        chapter_entries=toc_result.entries,
        all_toc_entries=toc_result.all_entries,
    )

    if mode.translate_to_amharic or mode.bilingual:
        chunks = ChapterBuilder.chunk_markdown(
            cleaned_raw, max_chars=ChapterBuilder.MAX_ETHIOPIC_CHUNK_CHARS
        )
        effective_chunk_ceiling = ChapterBuilder.MAX_ETHIOPIC_CHUNK_CHARS
    else:
        chunks = ChapterBuilder.chunk_markdown(cleaned_raw)
        effective_chunk_ceiling = ChapterBuilder.effective_max_chars(cleaned_raw)
    if not chunks:
        raise PdfExtractionError("No readable text could be extracted from this PDF.")

    emit_event(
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
    emit_event(
        processor,
        job_id,
        "metadata_started",
        "prepare",
        "Preparing the book title and display details",
    )
    meta = cached_extraction.metadata if cached_extraction else None
    if meta is None:
        metadata_formatter = processor._metadata_formatter
        if metadata_formatter is None:
            raise TypeError("A metadata formatter is required to extract book metadata.")
        meta = metadata_formatter.extract_metadata(cleaned_raw, extracted.pdf_meta)
        save_raw_extraction(
            processor,
            job_id,
            source_sha256,
            extracted,
            toc_result,
            metadata=meta,
        )
    else:
        emit_event(
            processor,
            job_id,
            "metadata_resumed",
            "prepare",
            "Loaded saved book details; skipping metadata extraction",
        )
    emit_event(processor, job_id, "metadata_completed", "prepare", "Book details prepared")

    translated_toc_titles: dict[int, str] | None = None
    if mode.bilingual:
        translated_toc_titles = {}
    elif mode.translate_to_amharic and hasattr(processor._formatter, "translate_toc_titles"):
        translated_toc_titles = (
            cached_extraction.translated_toc_titles
            if cached_extraction
            and cached_extraction.translated_toc_titles is not None
            else processor._formatter.translate_toc_titles(toc_result.entries)
        )
    save_raw_extraction(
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
        bilingual=mode.bilingual,
    )
    processor._save_checkpoint(checkpoint_key, checkpoint)
    emit_event(
        processor,
        job_id,
        "stage_completed",
        "prepare",
        "Text preparation and book details finished",
        {"chunk_count": total_chunks},
    )
    return chunks, meta, translated_toc_titles, accumulator, next_chunk_index, next_chapter_id, previous_tail
