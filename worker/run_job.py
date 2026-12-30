"""CLI entrypoint for remote and local PDF processing jobs."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from typing import Any, cast

from app import create_app
from app.services.pdf_jobs import JobStatus, PdfJobRepository
from worker.formatters.formatter_factory import create_formatter, create_gemini_formatter
from worker.formatters.formatter_protocol import (
    MetadataFormatter,
    TocFormatter,
    TranslationFormatter,
)
from worker.pdf_pipeline import PdfJobProcessor, PyMuPdfExtractor


def _env_flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _max_pages_for_job(app: Any, job: dict[str, Any]) -> int | None:
    """Resolve the PDF page cap from the job owner's current entitlements."""
    owner = job.get("owner_username")
    if not owner:
        return PdfJobRepository.MAX_PAGES

    user_service = getattr(app, "user_service", None)
    pro_service = getattr(app, "pro_service", None)
    is_admin = bool(user_service and user_service.is_admin(owner))
    has_unlimited_pages = bool(
        pro_service and pro_service.has_feature(owner, "unlimited_pdf_pages")
    )
    return None if is_admin or has_unlimited_pages else PdfJobRepository.MAX_PAGES


def _stop_before_worker_start(app: Any, job_id: str) -> bool:
    job = app.pdf_job_repository.get_job(job_id)
    if not job:
        raise RuntimeError(f"PDF job '{job_id}' was not found.")
    if job["status"] == JobStatus.CANCELLING:
        app.pdf_job_repository.update_job(
            job_id,
            status=JobStatus.CANCELLED,
            stage_message="Processing cancelled before the worker started",
            error_message="Cancelled by user",
            allow_from_cancelling=True,
        )
        app.pdf_job_repository.add_event(
            job_id,
            "job_cancelled",
            "startup",
            "The worker confirmed cancellation before provider setup",
        )
        return True
    return job["status"] in {
        JobStatus.CANCELLED,
        JobStatus.FAILED,
        JobStatus.COMPLETED,
    }


def _record_worker_startup_failure(app: Any, job_id: str, exc: Exception) -> None:
    job = app.pdf_job_repository.get_job(job_id)
    if not job or job["status"] not in JobStatus.ACTIVE:
        return

    if job["status"] == JobStatus.CANCELLING:
        app.pdf_job_repository.update_job(
            job_id,
            status=JobStatus.CANCELLED,
            stage_message="Processing cancelled before the worker started",
            error_message="Cancelled by user",
            allow_from_cancelling=True,
        )
        app.pdf_job_repository.add_event(
            job_id,
            "job_cancelled",
            "startup",
            "The worker stopped during startup after a cancellation request",
        )
        return

    error_message = str(exc).strip() or type(exc).__name__
    app.pdf_job_repository.update_job(
        job_id,
        status=JobStatus.FAILED,
        stage_message="Worker startup failed",
        error_message=error_message[:1000],
    )
    app.pdf_job_repository.add_event(
        job_id,
        "job_failed",
        "startup",
        error_message[:1000],
        {"failure_kind": type(exc).__name__},
    )


def main(argv: list[str] | None = None) -> int:
    if os.environ.get("PDF_RUNTIME", "").strip().lower() == "local":
        for stream in (sys.stdout, sys.stderr):
            reconfigure = getattr(stream, "reconfigure", None)
            if reconfigure is not None:
                reconfigure(encoding="utf-8", errors="backslashreplace")

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    parser = argparse.ArgumentParser(description="Process an uploaded PDF job.")
    parser.add_argument("--job-id", required=True, help="PDF job UUID to process.")
    args = parser.parse_args(argv)

    app: Any = create_app()
    with app.app_context():
        if _stop_before_worker_start(app, args.job_id):
            logging.getLogger(__name__).info(
                "Skipping PDF job %s because it is already terminal or cancelled",
                args.job_id,
            )
            return 0

        try:
            if app.config["PDF_RUNTIME"] == "remote":
                database_url = (os.getenv("NEON_DB") or os.getenv("DATABASE_URL") or "").strip()
                if not database_url:
                    raise RuntimeError("Missing required environment variable: NEON_DB (or DATABASE_URL)")
                app.storage_service.config  # Fail fast if S3_* environment variables are missing

            job = app.pdf_job_repository.get_job(args.job_id)
            if job is None:
                raise RuntimeError(f"PDF job '{args.job_id}' was not found.")
            source_language = str(job.get("source_language") or "auto").strip().lower()
            requested_translation = bool(job.get("translate_to_amharic", False))
            if source_language == "am":
                formatter = create_gemini_formatter()
                translation_formatter = None
                metadata_formatter: MetadataFormatter = formatter
                toc_formatter: TocFormatter = formatter
                route_auto_english_to_amharic = False
            elif source_language == "en" or requested_translation:
                formatter = create_formatter("groq")
                gemini_formatter = create_gemini_formatter()
                translation_formatter = cast(
                    TranslationFormatter, gemini_formatter
                )
                metadata_formatter = gemini_formatter
                toc_formatter = gemini_formatter
                route_auto_english_to_amharic = False
            else:
                formatter = create_gemini_formatter()
                translation_formatter = None
                metadata_formatter = formatter
                toc_formatter = formatter
                route_auto_english_to_amharic = source_language == "auto"

            if translation_formatter is None:
                logging.getLogger(__name__).info(
                    "Gemini source formatter selected: source_provider=%s source_model=%s deferred_english_translation=%s",
                    formatter.provider,
                    formatter.model,
                    route_auto_english_to_amharic,
                )
            else:
                logging.getLogger(__name__).info(
                    "Bilingual text formatters selected: source_provider=%s source_model=%s translation_provider=%s translation_model=%s",
                    formatter.provider,
                    formatter.model,
                    translation_formatter.provider,
                    translation_formatter.model,
                )
            max_pages = _max_pages_for_job(app, job)
            extractor = PyMuPdfExtractor(
                max_pages=max_pages,
                ocr_lang=os.getenv("PDF_OCR_LANG", "amh+eng").strip() or "amh+eng",
                scanned_document_mode=os.getenv("PDF_SCANNED_DOCUMENT_MODE", "text_only").strip().lower(),
                scanned_page_ratio_threshold=float(
                    os.getenv("PDF_SCANNED_PAGE_RATIO_THRESHOLD", "0.60")
                ),
                force_ocr=_env_flag("PDF_FORCE_OCR"),
            )
            processor = PdfJobProcessor(
                job_repo=app.pdf_job_repository,
                book_repo=app.book_repository,
                storage=app.storage_service,
                extractor=extractor,
                formatter=formatter,
                translation_formatter=translation_formatter,
                metadata_formatter=metadata_formatter,
                toc_formatter=toc_formatter,
                route_auto_english_to_amharic=route_auto_english_to_amharic,
                max_pages=max_pages,
            )
            book_slug = processor.process_job(args.job_id)
            print(f"Completed job {args.job_id} -> draft book '{book_slug}'")
        except Exception as exc:
            try:
                _record_worker_startup_failure(app, args.job_id, exc)
            except Exception:
                logging.getLogger(__name__).exception(
                    "Could not record startup failure for PDF job %s",
                    args.job_id,
                )
            raise
    return 0


if __name__ == "__main__":
    sys.exit(main())
