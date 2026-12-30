"""Stage 8: Draft creation, asset upload, final job completion, and failure/cancel cleanup."""

from __future__ import annotations

import logging
import time
from typing import Any, cast

from app.services.book_access import BookStatus
from app.services.book_repository import SLUG_RE
from app.services.image_optimizer import optimize_cover_variants
from app.services.pdf_jobs import JobStatus, PdfJobError
from worker.chapters.chapter_accumulator import ChapterContinuationAccumulator
from worker.chapters.chapter_builder import ChapterBuilder
from worker.stages.events import delete_raw_extraction, emit_event
from worker.stages.s2_job_mode import JobModeConfig
from worker.toc_detector import PdfExtractionError


logger = logging.getLogger(__name__)


def resolve_book_languages(meta: dict[str, Any], mode: JobModeConfig) -> tuple[list[str], str]:
    languages = (
        ["en", "am"]
        if mode.bilingual
        else (
            ["am"]
            if mode.translate_to_amharic or mode.native_amharic
            else [str(lang).strip().lower() for lang in meta["languages"] if str(lang).strip()]
        )
    )
    primary_lang = languages[0] if languages else "am"
    return languages, primary_lang


def ensure_draft_book_and_upload_assets(
    processor: Any,
    *,
    job_id: str,
    job: dict[str, Any],
    meta: dict[str, Any],
    extracted: Any,
    mode: JobModeConfig,
    checkpoint_exists: bool,
) -> tuple[str, list[str], str]:
    """Create/reuse the draft book, upload cover variants & inline images, and return `(slug, languages, primary_lang)`."""
    languages, primary_lang = resolve_book_languages(meta, mode)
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
        emit_event(
            processor,
            job_id,
            "draft_created",
            "prepare",
            "Draft book created for review as chapters are processed",
            {"book_slug": slug},
        )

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
    return slug, languages, primary_lang


def finalize_completed_job(
    processor: Any,
    *,
    job_id: str,
    job: dict[str, Any],
    slug: str,
    next_chapter_id: int,
    accumulator: ChapterContinuationAccumulator,
    translation_recovery_count: int,
    artifact_key: str,
    checkpoint_key: str,
) -> str:
    processor._ensure_not_cancelled(job_id)
    emit_event(processor, job_id, "stage_started", "finalize", "Checking the finished draft")

    if next_chapter_id <= 1:
        raise PdfExtractionError("Failed to organize extracted text into any chapters.")

    missing = accumulator.missing_entries()
    if missing:
        logger.warning(
            "PDF draft completed with %d unmatched TOC chapter(s) flagged for review: %s",
            len(missing),
            ", ".join(e.title for e in missing),
        )
        emit_event(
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
    emit_event(
        processor,
        job_id,
        "stage_completed",
        "finalize",
        "Draft is ready",
        {"ready_chapters": next_chapter_id - 1, "book_slug": slug},
    )
    emit_event(processor, job_id, "job_completed", "finalize", "Your book draft is ready to review")
    processor._storage.delete_object(artifact_key)
    processor._storage.delete_object(checkpoint_key)
    delete_raw_extraction(processor, job_id)
    processor._storage.delete_object(job["pdf_b2_key"])
    return slug


def record_job_failure_or_cancel(processor: Any, job_id: str, exc: Exception) -> None:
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
                emit_event(
                    processor,
                    job_id,
                    "job_cancelled",
                    cancelled_stage or "startup",
                    "The worker reached a safe stopping point and exited",
                )
        except Exception:
            logger.warning(
                "Could not record worker cancellation confirmation for job %s",
                job_id,
                exc_info=True,
            )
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
        emit_event(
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
