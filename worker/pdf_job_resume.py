"""Execution path for resumable PDF jobs."""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
import tempfile
from typing import Any

from app.services.book_repository import BookStatus
from app.services.pdf_jobs import JobStatus, PdfJobError
from worker.chapter_accumulator import (
    VALIDATION_RETRY_TEMPERATURE,
    ChapterAssemblyError,
    ChapterContinuationAccumulator,
    ChunkValidationError,
    InvalidNullChapterSegmentError,
    UnmatchedTocTitleError,
)
from worker.chapter_builder import ChapterBuilder
from worker.gemini_client import DEFAULT_LOOKAHEAD, GeminiMalformedResponseError
from worker.pdf_job_artifacts import PersistedPdfArtifacts, build_archive, read_archive
from worker.toc_detector import (
    TOC_SCAN_MAX_PAGES,
    PdfExtractionError,
    TocDetectionResult,
    calibrate_page_hints,
)


logger = logging.getLogger(__name__)


def process_resumable_job(processor: Any, job_id: str) -> str:
    """Run or resume a PDF job using durable extraction and chunk checkpoints."""
    job = processor._job_repo.get_job(job_id)
    if not job:
        raise PdfJobError(f"PDF job '{job_id}' not found.", code="JOB_NOT_FOUND")
    if job["status"] == JobStatus.FAILED:
        raise PdfJobError(job.get("error_message") or "Job was cancelled.", code="JOB_CANCELLED")

    artifact_key, checkpoint_key = processor._artifact_keys(job_id)
    try:
        with tempfile.TemporaryDirectory(prefix="nebab_pdf_") as tmp_str:
            work_dir = Path(tmp_str)
            checkpoint_exists = processor._storage.object_exists(checkpoint_key)

            if checkpoint_exists:
                checkpoint = processor._load_checkpoint(
                    checkpoint_key, job_id, job.get("pdf_sha256")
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
                    processor._job_repo.update_job(
                        job_id,
                        status=JobStatus.COMPLETED,
                        progress_percent=100,
                        stage_message="Ready for draft review",
                    )
                    processor._storage.delete_object(artifact_key)
                    processor._storage.delete_object(checkpoint_key)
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
                source_sha256 = checkpoint["source_sha256"]
                accumulator = ChapterContinuationAccumulator.from_checkpoint(
                    toc_result.entries, checkpoint["accumulator"]
                )
                next_chapter_id = checkpoint["next_chapter_id"]
                logger.info(
                    "PDF resume loaded durable extraction: job_id=%s next_chunk=%d/%d pages=%d",
                    job_id,
                    next_chunk_index + 1,
                    total_chunks,
                    artifacts.page_count,
                )
            else:
                local_pdf = work_dir / "source.pdf"
                pdf_bytes = processor._storage.download_bytes(job["pdf_b2_key"])
                if not pdf_bytes.startswith(b"%PDF-"):
                    raise PdfExtractionError("Downloaded object is not a valid PDF (%PDF- missing).")
                source_sha256 = hashlib.sha256(pdf_bytes).hexdigest()
                if job.get("pdf_sha256") and source_sha256 != job["pdf_sha256"]:
                    raise PdfJobError(f"PDF job {job_id} source SHA-256 does not match its upload record.")
                local_pdf.write_bytes(pdf_bytes)

                processor._job_repo.update_job(
                    job_id,
                    status=JobStatus.EXTRACTING,
                    progress_percent=10,
                    stage_message=f"Checking for a table of contents in the first {TOC_SCAN_MAX_PAGES} pages...",
                )
                toc_result = processor._extractor.detect_toc(local_pdf, work_dir, processor._formatter)
                logger.info(
                    "PDF TOC preflight accepted: job_id=%s source=%s active_entries=%d skipped_entries=%d page_offset=%s",
                    job_id,
                    toc_result.source,
                    len(toc_result.entries),
                    len(toc_result.all_entries) - len(toc_result.entries),
                    toc_result.page_offset,
                )

                processor._job_repo.update_job(
                    job_id,
                    status=JobStatus.EXTRACTING,
                    progress_percent=15,
                    stage_message="TOC found; preparing full-document text and OCR extraction...",
                )
                last_reported_page = 0

                def report_extraction_progress(completed_pages: int, total_pages: int) -> None:
                    nonlocal last_reported_page
                    if total_pages <= 0 or completed_pages < 1 or completed_pages > total_pages:
                        raise PdfJobError(
                            f"Extractor reported invalid page progress {completed_pages}/{total_pages}."
                        )
                    logger.info(
                        "PDF extraction progress: job_id=%s pages_completed=%d/%d",
                        job_id,
                        completed_pages,
                        total_pages,
                    )
                    if completed_pages % 5 != 0 and completed_pages != total_pages:
                        return

                    progress_percent = 15 + int((completed_pages / total_pages) * 28)
                    processor._ensure_not_cancelled(job_id)
                    processor._job_repo.update_job(
                        job_id,
                        status=JobStatus.EXTRACTING,
                        progress_percent=progress_percent,
                        page_count=total_pages,
                        stage_message=(
                            f"Extracting PDF text and OCR: page {completed_pages} of {total_pages}..."
                        ),
                    )
                    last_reported_page = completed_pages
                    logger.info(
                        "PDF extraction status updated: job_id=%s progress=%d pages_completed=%d/%d",
                        job_id,
                        progress_percent,
                        completed_pages,
                        total_pages,
                    )

                extracted = processor._extractor.extract(
                    local_pdf,
                    work_dir,
                    progress_callback=report_extraction_progress,
                )
                if last_reported_page != extracted.page_count:
                    raise PdfJobError(
                        "Extractor completed without reporting progress for every PDF page."
                    )
                logger.info(
                    "PDF Stage 4 extraction complete: job_id=%s pages=%d scanned=%s raw_markdown_chars=%d images=%d pdf_toc_entries=%d",
                    job_id,
                    extracted.page_count,
                    extracted.is_scanned,
                    len(extracted.raw_markdown),
                    len(extracted.images),
                    len(extracted.pdf_toc),
                )
                if toc_result.source != "bookmarks":
                    calibrated_entries, page_offset = calibrate_page_hints(
                        toc_result.entries, extracted.raw_markdown
                    )
                    calibrated_all_entries, _ = calibrate_page_hints(
                        toc_result.all_entries, extracted.raw_markdown
                    )
                    toc_result = TocDetectionResult(
                        entries=tuple(calibrated_entries),
                        all_entries=tuple(calibrated_all_entries),
                        source=toc_result.source,
                        page_offset=page_offset,
                    )

                cleaned_raw = ChapterBuilder.strip_recurring_margin_lines(extracted.raw_markdown)
                logger.info(
                    "PDF Stage 4 margin cleanup: job_id=%s markdown_chars_before=%d after=%d",
                    job_id,
                    len(extracted.raw_markdown),
                    len(cleaned_raw),
                )
                chunks = ChapterBuilder.chunk_markdown(cleaned_raw)
                if not chunks:
                    raise PdfExtractionError("No readable text could be extracted from this PDF.")
                processor._job_repo.update_job(
                    job_id,
                    status=JobStatus.FORMATTING,
                    progress_percent=45,
                    page_count=extracted.page_count,
                    is_scanned=extracted.is_scanned,
                    stage_message=f"Detected {len(toc_result.entries)} chapters; analyzing book metadata...",
                )
                meta = processor._formatter.extract_metadata(cleaned_raw, extracted.pdf_meta)
                logger.info(
                    "PDF chunking complete: job_id=%s max_chunk_chars=%d chunks=%d chunk_sizes=%s",
                    job_id,
                    ChapterBuilder.MAX_CHUNK_CHARS,
                    len(chunks),
                    [len(chunk) for chunk in chunks],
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
                )
                total_chunks = len(chunks)
                accumulator = ChapterContinuationAccumulator(toc_result.entries)
                next_chunk_index = 0
                next_chapter_id = 1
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
                )
                processor._save_checkpoint(checkpoint_key, checkpoint)

            slug = job.get("book_slug")
            existing_book = processor._book_repo.get_book(slug) if slug else None
            if existing_book:
                if existing_book["owner_username"] != job["owner_username"]:
                    raise PdfJobError(f"PDF job {job_id} points to a draft owned by another user.")
                if not checkpoint_exists:
                    processor._book_repo.clear_chapters(slug)
            else:
                if not slug:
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
                cover_key = f"books/{slug}/cover.webp" if extracted.cover_webp else None
                languages = [str(lang).strip().lower() for lang in meta["languages"] if str(lang).strip()]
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
                    chapter_label_am=str(meta.get("chapter_label_am") or "áˆá‹•áˆ«á").strip(),
                    status=BookStatus.DRAFT,
                )

            if extracted.cover_webp:
                processor._storage.upload_bytes(
                    f"books/{slug}/cover.webp", extracted.cover_webp, "image/webp"
                )
            for image in extracted.images:
                processor._storage.upload_bytes(
                    f"books/{slug}/images/{image.filename}", image.data, image.content_type
                )

            languages = [str(lang).strip().lower() for lang in meta["languages"] if str(lang).strip()]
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

            for idx in range(next_chunk_index, total_chunks):
                chunk_md = chunks[idx]
                processor._ensure_not_cancelled(job_id)
                window_entries = accumulator.get_prompt_window(lookahead=DEFAULT_LOOKAHEAD)
                prev_open_index = accumulator.open_index
                is_final_chunk = idx + 1 >= total_chunks
                try:
                    structured = processor._formatter.process_structured_chunk(
                        chunk_md=chunk_md,
                        open_index=prev_open_index,
                        window_entries=window_entries,
                        chunk_index=idx,
                        total_chunks=total_chunks,
                    )
                    newly_closed = accumulator.apply_chunk_result(
                        structured,
                        chunk_md=chunk_md,
                        is_scanned=extracted.is_scanned,
                        is_final_chunk=is_final_chunk,
                    )
                except (GeminiMalformedResponseError, ChunkValidationError) as first_exc:
                    logger.warning(
                        "PDF chunk %d/%d failed validation (%s); retrying once at lower temperature.",
                        idx + 1,
                        total_chunks,
                        type(first_exc).__name__,
                    )
                    try:
                        retry_structured = processor._formatter.process_structured_chunk(
                            chunk_md=chunk_md,
                            open_index=prev_open_index,
                            window_entries=window_entries,
                            chunk_index=idx,
                            total_chunks=total_chunks,
                            retry_reason=str(first_exc),
                            temperature=VALIDATION_RETRY_TEMPERATURE,
                        )
                        newly_closed = accumulator.apply_chunk_result(
                            retry_structured,
                            chunk_md=chunk_md,
                            is_scanned=extracted.is_scanned,
                            is_final_chunk=is_final_chunk,
                        )
                    except (GeminiMalformedResponseError, ChunkValidationError) as retry_exc:
                        boundary_error = (
                            first_exc
                            if isinstance(first_exc, UnmatchedTocTitleError)
                            else retry_exc
                            if isinstance(retry_exc, UnmatchedTocTitleError)
                            else None
                        )
                        null_segment_error = (
                            first_exc
                            if isinstance(first_exc, InvalidNullChapterSegmentError)
                            else retry_exc
                            if isinstance(retry_exc, InvalidNullChapterSegmentError)
                            else None
                        )
                        if boundary_error is None and null_segment_error is None:
                            raise ChapterAssemblyError(
                                f"Chunk {idx + 1}/{total_chunks} failed validation after retry: {retry_exc}"
                            ) from retry_exc

                        if boundary_error is not None:
                            targeted_retry_reason = (
                                f"{boundary_error}\n"
                                "This retry is specifically for an ungrounded chapter boundary. Re-check the raw chunk, "
                                "the allowed TOC titles, and the open chapter. Start a new chapter only when its "
                                "listed title is present as a standalone heading in this raw chunk and is followed by "
                                "that chapter's body text. Do not infer a boundary from page hints or chapter order. "
                                "If the listed title is not present, keep the chunk text with the currently open "
                                "chapter (or use null for front matter when no chapter is open); do not invent a title, "
                                "chapter index, or replacement text. Preserve all source text and image tags."
                            )
                            logger.warning(
                                "PDF chunk %d/%d still has an ungrounded TOC boundary; making one targeted Gemini recovery attempt for chapter %d.",
                                idx + 1,
                                total_chunks,
                                boundary_error.chapter_index,
                            )
                        else:
                            targeted_retry_reason = (
                                f"{null_segment_error}\n"
                                "This retry is specifically for an unassigned segment between chapters. Re-read the raw "
                                "chunk, the allowed chapter titles, and the open chapter. A null chapter_index is "
                                "allowed only before any listed chapter has begun or after the final listed chapter "
                                "has appeared. Once a chapter is open, assign ordinary text to that open chapter; "
                                "start another chapter only when its listed title is present as a standalone heading "
                                "followed by its body text. Do not invent or omit text, titles, or chapter indices. "
                                "Preserve all source text and image tags in their original order."
                            )
                            logger.warning(
                                "PDF chunk %d/%d still has an unassigned segment between chapters; making one targeted Gemini recovery attempt.",
                                idx + 1,
                                total_chunks,
                            )
                        try:
                            targeted_structured = processor._formatter.process_structured_chunk(
                                chunk_md=chunk_md,
                                open_index=prev_open_index,
                                window_entries=window_entries,
                                chunk_index=idx,
                                total_chunks=total_chunks,
                                retry_reason=targeted_retry_reason,
                                temperature=VALIDATION_RETRY_TEMPERATURE,
                            )
                            newly_closed = accumulator.apply_chunk_result(
                                targeted_structured,
                                chunk_md=chunk_md,
                                is_scanned=extracted.is_scanned,
                                is_final_chunk=is_final_chunk,
                            )
                            if boundary_error is not None:
                                logger.info(
                                    "PDF chunk targeted boundary recovery accepted: chunk=%d/%d recovered_chapter=%d next_open_index=%s pending_chars=%d",
                                    idx + 1,
                                    total_chunks,
                                    boundary_error.chapter_index,
                                    accumulator.open_index,
                                    accumulator.pending_chars,
                                )
                            else:
                                logger.info(
                                    "PDF chunk unassigned-segment recovery accepted: chunk=%d/%d next_open_index=%s pending_chars=%d",
                                    idx + 1,
                                    total_chunks,
                                    accumulator.open_index,
                                    accumulator.pending_chars,
                                )
                        except (GeminiMalformedResponseError, ChunkValidationError) as recovery_exc:
                            raise ChapterAssemblyError(
                                f"Chunk {idx + 1}/{total_chunks} failed validation after targeted Gemini recovery: {recovery_exc}"
                            ) from recovery_exc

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
                next_chapter_id = processor._persist_closed_chapters(
                    slug=slug,
                    closed_chapters=newly_closed,
                    primary_lang=primary_lang,
                    filename_map=extracted.filename_map,
                    start_chapter_id=next_chapter_id,
                )
                if is_final_chunk:
                    missing = accumulator.missing_entries()
                    if missing:
                        missing_titles = ", ".join(entry.title for entry in missing)
                        raise ChapterAssemblyError(
                            f"Missing TOC chapters after final chunk: {missing_titles}"
                        )
                    if next_chapter_id <= 1:
                        raise PdfExtractionError("Failed to organize extracted text into chapters.")
                checkpoint = processor._checkpoint(
                    job_id,
                    source_sha256,
                    artifact_key,
                    idx + 1,
                    total_chunks,
                    next_chapter_id,
                    accumulator,
                )
                processor._save_checkpoint(checkpoint_key, checkpoint)
                pct = 50 + int(((idx + 1) / total_chunks) * 42)
                processor._job_repo.update_job(
                    job_id,
                    status=JobStatus.FORMATTING,
                    progress_percent=pct,
                    stage_message=f"Structured {next_chapter_id - 1} chapters ({idx + 1}/{total_chunks} chunks)...",
                )
                logger.info(
                    "PDF frontend status updated: job_id=%s progress=%d ready_chapters=%d chunk=%d/%d",
                    job_id,
                    pct,
                    next_chapter_id - 1,
                    idx + 1,
                    total_chunks,
                )

            processor._ensure_not_cancelled(job_id)
            missing = accumulator.missing_entries()
            if missing:
                missing_titles = ", ".join(entry.title for entry in missing)
                raise ChapterAssemblyError(f"Missing TOC chapters after final chunk: {missing_titles}")
            if next_chapter_id <= 1:
                raise PdfExtractionError("Failed to organize extracted text into chapters.")

            processor._job_repo.update_job(
                job_id,
                status=JobStatus.COMPLETED,
                progress_percent=100,
                book_slug=slug,
                stage_message="Ready for draft review",
            )
            processor._storage.delete_object(artifact_key)
            processor._storage.delete_object(checkpoint_key)
            processor._storage.delete_object(job["pdf_b2_key"])
            return slug
    except Exception as exc:
        latest_job = processor._job_repo.get_job(job_id)
        if latest_job and latest_job["status"] != JobStatus.COMPLETED:
            processor._job_repo.update_job(
                job_id,
                status=JobStatus.FAILED,
                error_message=str(exc)[:1000],
            )
        raise
