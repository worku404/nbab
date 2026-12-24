"""Shared event emission, raw-extraction artifact helpers, and retry observers."""

from __future__ import annotations

import logging
from typing import Any, Callable

from worker.pdf_job_artifacts import PersistedPdfExtraction, build_extraction_archive
from worker.toc_detector import TocDetectionResult


logger = logging.getLogger(__name__)


def emit_event(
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


def save_raw_extraction(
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


def delete_raw_extraction(processor: Any, job_id: str) -> None:
    try:
        processor._storage.delete_object(processor._raw_extraction_key(job_id))
    except Exception:
        logger.debug("Raw PDF extraction artifact was already absent for job %s", job_id)


def make_retry_observer(processor: Any, job_id: str) -> Callable[[dict[str, object]], None]:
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
        emit_event(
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

    return observe_provider_retry
