"""Execution orchestrator for resumable PDF jobs across stages `s1`..`s8`."""

from __future__ import annotations

import logging
from pathlib import Path
import re
import tempfile
from typing import Any, cast

from app.services.pdf_jobs import JobStatus, PdfJobError
from worker.chapters.chapter_accumulator import ChapterContinuationAccumulator
from worker.chapters.chapter_builder import ChapterBuilder
from worker.language_detection import (
    LANGUAGE_AMHARIC,
    LANGUAGE_ENGLISH,
    UNSUPPORTED_LANGUAGE_ERROR,
    detect_primary_language,
)
from worker.pdf_job_artifacts import read_archive
from worker.stages.events import (
    delete_raw_extraction as _delete_raw_extraction,
    emit_event as _emit_event,
)
from worker.stages.s1_validate_download import (
    download_source_pdf,
    load_cached_raw_extraction,
    restore_cached_extraction_state,
)
from worker.stages.s2_job_mode import (
    bind_formatter_hooks,
    ensure_not_cancelled_at_startup,
    resolve_job_mode,
)
from worker.stages.s3_extract_pdf import extract_full_document
from worker.stages.s4_detect_toc import (
    bind_prompt_context_for_resume,
    detect_initial_toc,
    finalize_toc_map,
    resolve_language_and_prompt_context,
)
from worker.stages.s5_prepare_chunks import (
    build_chunks_and_metadata,
    trim_and_report_back_matter as _trim_and_report_back_matter,
)
from worker.stages.s6_format_chunks import (
    process_chunk_with_recovery as _process_chunk_with_recovery,
    structured_segment_indices as _structured_segment_indices,
    validate_segment_alignment as _validate_segment_alignment,
)
from worker.stages.s7_translate_chapters import (
    mark_translation_source_for_review as _mark_translation_source_for_review,
    process_bilingual_chunk,
    translate_chapter_part_with_retry as _translate_chapter_part_with_retry,
)
from worker.stages.s8_persist_book import (
    ensure_draft_book_and_upload_assets,
    finalize_completed_job,
    record_job_failure_or_cancel,
)
from worker.toc_detector import PdfExtractionError, TocDetectionResult


logger = logging.getLogger(__name__)


def process_resumable_job(processor: Any, job_id: str) -> str:
    """Run or resume a PDF job across stages `s1`..`s8` using durable artifacts and checkpoints."""
    job = processor._job_repo.get_job(job_id)
    if not job:
        raise PdfJobError(f"PDF job '{job_id}' not found.", code="JOB_NOT_FOUND")

    mode = resolve_job_mode(processor, job_id, job)
    ensure_not_cancelled_at_startup(processor, job_id, job)
    bind_formatter_hooks(processor, job_id, bilingual=mode.bilingual)

    artifact_key, checkpoint_key = processor._artifact_keys(job_id)
    try:
        with tempfile.TemporaryDirectory(prefix="nebab_pdf_") as tmp_str:
            work_dir = Path(tmp_str)
            checkpoint_exists = processor._storage.object_exists(checkpoint_key)
            cached_extraction = (
                None if checkpoint_exists else load_cached_raw_extraction(processor, job_id, job)
            )
            pending_source_chunk: dict[str, Any] | None = None
            toc_result: TocDetectionResult = cast(TocDetectionResult, None)
            extracted: Any = None

            if checkpoint_exists:
                checkpoint = processor._load_checkpoint(
                    checkpoint_key, job_id, job.get("pdf_sha256"), bilingual=mode.bilingual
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
                if language_mode is None:
                    raise PdfExtractionError(UNSUPPORTED_LANGUAGE_ERROR)
                if language_mode == LANGUAGE_AMHARIC:
                    mode.native_amharic = True
                    mode.bilingual = False
                elif (
                    language_mode == LANGUAGE_ENGLISH
                    and processor._translation_formatter is None
                    and processor._route_auto_english_to_amharic
                ):
                    processor.activate_english_bilingual_route()
                    mode.bilingual = True
                    bind_formatter_hooks(
                        processor, job_id, bilingual=True, emit_worker_started=False
                    )
                source_mode = "ocr" if artifacts.is_scanned else "native"
                bind_prompt_context_for_resume(
                    processor,
                    language_mode=language_mode,
                    source_mode=source_mode,
                    mode=mode,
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
                if mode.bilingual:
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
                    local_pdf, source_sha256 = download_source_pdf(processor, job_id, job, work_dir)
                else:
                    source_sha256, toc_result, extracted = restore_cached_extraction_state(
                        processor, job_id, cached_extraction
                    )

                toc_result, report_detected_language = detect_initial_toc(
                    processor,
                    job_id,
                    local_pdf,
                    work_dir,
                    mode,
                    cached_extraction=cached_extraction,
                    cached_toc=toc_result,
                )
                extracted = extract_full_document(
                    processor,
                    job_id,
                    local_pdf,
                    work_dir,
                    toc_result,
                    cached_extraction=cached_extraction,
                    extracted=extracted,
                    source_sha256=source_sha256,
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

                language_mode, _ = resolve_language_and_prompt_context(
                    processor,
                    job_id,
                    cleaned_raw,
                    extracted.is_scanned,
                    mode,
                    report_detected_language,
                )
                toc_result = finalize_toc_map(processor, job_id, toc_result, cleaned_raw)
                (
                    chunks,
                    meta,
                    translated_toc_titles,
                    accumulator,
                    next_chunk_index,
                    next_chapter_id,
                    previous_tail,
                ) = build_chunks_and_metadata(
                    processor,
                    job_id,
                    cleaned_raw=cleaned_raw,
                    extracted=extracted,
                    toc_result=toc_result,
                    source_sha256=source_sha256,
                    language_mode=language_mode,
                    mode=mode,
                    cached_extraction=cached_extraction,
                    artifact_key=artifact_key,
                    checkpoint_key=checkpoint_key,
                )

            if extracted is not None:
                processor.validate_page_count(extracted.page_count)

            slug, _, primary_lang = ensure_draft_book_and_upload_assets(
                processor,
                job_id=job_id,
                job=job,
                meta=meta,
                extracted=extracted,
                mode=mode,
                checkpoint_exists=checkpoint_exists,
            )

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
                if mode.bilingual:
                    newly_closed, previous_tail, next_chapter_id, chunk_rec = process_bilingual_chunk(
                        processor,
                        job_id=job_id,
                        slug=slug,
                        idx=idx,
                        total_chunks=total_chunks,
                        chunk_md=chunk_md,
                        extracted=extracted,
                        is_final_chunk=is_final_chunk,
                        accumulator=accumulator,
                        previous_tail=previous_tail,
                        next_chapter_id=next_chapter_id,
                        source_sha256=source_sha256,
                        artifact_key=artifact_key,
                        checkpoint_key=checkpoint_key,
                        pending_source_chunk=pending_source_chunk,
                    )
                    translation_recovery_count += chunk_rec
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
                        translate_to_amharic=mode.translate_to_amharic,
                        processing_mode=mode.processing_mode,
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

            return finalize_completed_job(
                processor,
                job_id=job_id,
                job=job,
                slug=slug,
                next_chapter_id=next_chapter_id,
                accumulator=accumulator,
                translation_recovery_count=translation_recovery_count,
                artifact_key=artifact_key,
                checkpoint_key=checkpoint_key,
            )

    except Exception as exc:
        record_job_failure_or_cancel(processor, job_id, exc)
        raise
