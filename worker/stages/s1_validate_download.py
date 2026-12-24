"""Stage 1: Download source PDF from storage, verify integrity, or load cached extraction."""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import Any

from app.services.pdf_jobs import PdfJobError
from worker.pdf_job_artifacts import PersistedPdfExtraction, read_extraction_archive
from worker.stages.events import emit_event
from worker.toc_detector import PdfExtractionError


logger = logging.getLogger(__name__)


def load_cached_raw_extraction(
    processor: Any,
    job_id: str,
    job: dict[str, Any],
) -> PersistedPdfExtraction | None:
    """Return validated cached raw extraction archive if present, otherwise None."""
    raw_extraction_key = processor._raw_extraction_key(job_id)
    if not processor._storage.object_exists(raw_extraction_key):
        return None
    try:
        cached = read_extraction_archive(
            processor._storage.download_bytes(raw_extraction_key),
            expected_job_id=job_id,
            expected_source_sha256=job.get("pdf_sha256"),
        )
        if not job.get("pdf_sha256"):
            source_bytes = processor._storage.download_bytes(job["pdf_b2_key"])
            actual_sha256 = hashlib.sha256(source_bytes).hexdigest()
            if actual_sha256 != cached.source_sha256:
                raise ValueError(
                    "Stored raw PDF extraction does not match the source object."
                )
        return cached
    except Exception as exc:
        logger.warning(
            "Ignoring invalid raw PDF extraction cache for job %s: %s",
            job_id,
            exc,
        )
        try:
            processor._storage.delete_object(raw_extraction_key)
        except Exception:
            logger.exception(
                "Could not remove invalid raw PDF extraction cache for job %s",
                job_id,
            )
        return None


def download_source_pdf(
    processor: Any,
    job_id: str,
    job: dict[str, Any],
    work_dir: Path,
) -> tuple[Path, str]:
    """Download the PDF from storage, verify %PDF- header and SHA-256, and write to `work_dir`."""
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
    return local_pdf, source_sha256


def restore_cached_extraction_state(
    processor: Any,
    job_id: str,
    cached_extraction: PersistedPdfExtraction,
) -> tuple[str, Any, Any]:
    """Restore `(source_sha256, toc_result, extracted)` from a cached raw extraction archive."""
    source_sha256 = cached_extraction.source_sha256
    toc_result = processor._toc_from_dict(cached_extraction.toc_result)
    extracted = processor._extracted_from_extraction_artifact(cached_extraction)
    emit_event(
        processor,
        job_id,
        "extraction_resumed",
        "prepare",
        "Loaded the saved PDF text and contents list; skipping TOC scan and OCR",
        {"pages": extracted.page_count},
    )
    return source_sha256, toc_result, extracted
