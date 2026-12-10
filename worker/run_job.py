"""CLI entrypoint for remote and local PDF processing jobs."""

from __future__ import annotations

import argparse
import logging
import os
import sys

from app import create_app
from worker.formatter_factory import create_formatter
from worker.pdf_pipeline import PdfJobProcessor, PyMuPdfExtractor


def _env_flag(name: str) -> bool:
    return os.getenv(name, "").strip().lower() in {"1", "true", "yes", "on"}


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

    app = create_app()
    with app.app_context():
        if app.config["PDF_RUNTIME"] == "remote":
            database_url = (os.getenv("NEON_DB") or os.getenv("DATABASE_URL") or "").strip()
            if not database_url:
                raise RuntimeError("Missing required environment variable: NEON_DB (or DATABASE_URL)")
            app.storage_service.config  # Fail fast if S3_* environment variables are missing

        formatter = create_formatter("groq")
        translation_formatter = create_formatter("google")
        logging.getLogger(__name__).info(
            "Bilingual text formatters selected: source_provider=%s source_model=%s translation_provider=%s translation_model=%s",
            formatter.provider,
            formatter.model,
            translation_formatter.provider,
            translation_formatter.model,
        )
        extractor = PyMuPdfExtractor(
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
        )
        book_slug = processor.process_job(args.job_id)
        print(f"Completed job {args.job_id} -> draft book '{book_slug}'")
    return 0


if __name__ == "__main__":
    sys.exit(main())
