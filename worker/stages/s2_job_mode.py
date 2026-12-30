"""Stage 2: Resolve job language/processing mode, startup cancellation, and formatter hooks."""

from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Any

from app.services.pdf_jobs import JobStatus, PdfJobError, ProcessingMode
from worker.stages.events import emit_event, make_retry_observer


logger = logging.getLogger(__name__)


@dataclass
class JobModeConfig:
    processing_mode: str
    bilingual: bool
    translate_to_amharic: bool
    native_amharic: bool = False


def resolve_job_mode(processor: Any, job_id: str, job: dict[str, Any]) -> JobModeConfig:
    processing_mode = ProcessingMode.validate(job.get("processing_mode", ProcessingMode.STANDARD))
    requested_translation = bool(job.get("translate_to_amharic", False))
    bilingual = processor._translation_formatter is not None
    translate_to_amharic = requested_translation and not bilingual
    return JobModeConfig(
        processing_mode=processing_mode,
        bilingual=bilingual,
        translate_to_amharic=translate_to_amharic,
    )


def ensure_not_cancelled_at_startup(processor: Any, job_id: str, job: dict[str, Any]) -> None:
    if job["status"] == JobStatus.CANCELLING:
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
            emit_event(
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


def bind_formatter_hooks(
    processor: Any,
    job_id: str,
    *,
    bilingual: bool,
    emit_worker_started: bool = True,
) -> None:
    observe_provider_retry = make_retry_observer(processor, job_id)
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

    if emit_worker_started:
        emit_event(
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
