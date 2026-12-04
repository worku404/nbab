"""End-to-end PDF extraction, Gemini structuring, and persistence pipeline."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
import importlib.util
import io
import logging
import math
from pathlib import Path
import sys
import tempfile
from typing import Any, Optional

from app.services.book_repository import BookStatus, DatabaseBookRepository
from app.services.pdf_jobs import JobStatus, PdfJobError, PdfJobRepository
from app.services.storage import ObjectStorage
from worker.chapter_accumulator import ChapterContinuationAccumulator, ClosedChapter
from worker.chapter_builder import ChapterBuilder
from worker.gemini_client import GeminiFormatter


logger = logging.getLogger(__name__)


class PdfExtractionError(RuntimeError):
    """Raised when PDF validation, rendering, or text/OCR extraction fails."""


@dataclass(frozen=True)
class ExtractedImage:
    """An extracted inline figure or raster ready for object storage."""

    filename: str
    data: bytes
    content_type: str = "image/webp"


@dataclass(frozen=True)
class ExtractedBook:
    """Output of the PDF extraction stage."""

    page_count: int
    is_scanned: bool
    raw_markdown: str
    pdf_meta: dict[str, Any]
    cover_webp: Optional[bytes]
    images: tuple[ExtractedImage, ...]
    filename_map: dict[str, str]


class PdfExtractor(ABC):
    """Abstract interface for extracting markdown, cover, and images from a PDF."""

    @abstractmethod
    def extract(self, pdf_path: Path, work_dir: Path) -> ExtractedBook:
        """Extract ordered markdown, cover WebP, and inline images from `pdf_path`."""


class PyMuPdfExtractor(PdfExtractor):
    """Uses examples/pdf_extractor.py + PyMuPDF + Pillow to extract PDFs."""

    def __init__(self, max_pages: int = PdfJobRepository.MAX_PAGES, ocr_lang: str = "amh+eng") -> None:
        self._max_pages = max_pages
        self._ocr_lang = ocr_lang

    @staticmethod
    def _load_extractor_module():
        repo_root = Path(__file__).resolve().parent.parent
        module_path = repo_root / "examples" / "pdf_extractor.py"
        if not module_path.exists():
            raise PdfExtractionError(f"Extractor script not found: {module_path}")
        spec = importlib.util.spec_from_file_location("examples_pdf_extractor", module_path)
        if spec is None or spec.loader is None:
            raise PdfExtractionError("Could not load examples/pdf_extractor.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules["examples_pdf_extractor"] = mod
        spec.loader.exec_module(mod)
        return mod

    @staticmethod
    def _to_webp_bytes(raw_bytes: bytes, max_side: int = 1400, quality: int = 82) -> bytes:
        from PIL import Image

        with Image.open(io.BytesIO(raw_bytes)) as img:
            rgb = img.convert("RGB")
            rgb.thumbnail((max_side, max_side))
            buf = io.BytesIO()
            rgb.save(buf, format="WEBP", quality=quality, method=6)
            return buf.getvalue()

    def extract(self, pdf_path: Path, work_dir: Path) -> ExtractedBook:
        try:
            import pymupdf as fitz
        except ImportError:
            import fitz

        doc = fitz.open(str(pdf_path))
        try:
            page_count = len(doc)
            if page_count <= 0:
                raise PdfExtractionError("PDF contains 0 pages.")
            if page_count > self._max_pages:
                raise PdfExtractionError(
                    f"PDF has {page_count} pages, exceeding the {self._max_pages}-page limit."
                )
            first_pix = doc[0].get_pixmap(dpi=150)
            cover_webp = self._to_webp_bytes(first_pix.tobytes("png"), max_side=900, quality=85)
        finally:
            doc.close()

        mod = self._load_extractor_module()
        out_dir = work_dir / "extracted"
        images_dir = out_dir / "images"
        images_dir.mkdir(parents=True, exist_ok=True)

        cfg = {
            "out": str(out_dir),
            "dpi": 180,
            "max_px": 3200,
            "raster_mode": "extract",
            "asides": "inline",
            "ocr": "auto",
            "lang": self._ocr_lang,
            "psm": None,
            "ocr_conf": 60.0,
            "ocr_min_pt": 24.0,
            "tesseract_cmd": None,
            "tessdata_dir": None,
            "no_scan_images": True,
            "vec_gap": 4.0,
            "merge_tol": 1.5,
            "max_fig_frac": 0.7,
            "min_pt": 4.0,
            "keep_recurring": False,
            "save_parts": False,
            "dehyphenate": True,
            "running_heads": False,
            "debug": False,
        }

        info = mod.scan_document(str(pdf_path))
        pages = list(range(info["pages"]))
        chunk = max(1, min(25, math.ceil(len(pages) / 4)))
        ordered = []
        for i in range(0, len(pages), chunk):
            ordered.extend(mod.worker((str(pdf_path), pages[i : i + chunk], cfg, info)))
        ordered.sort(key=lambda r: r["page"])

        raw_markdown = mod.to_markdown(ordered, cfg)
        ocr_els = sum(
            1 for p in ordered for e in p.get("elements", []) if e.get("ocr") or e.get("ocr_parts")
        )
        scan_els = sum(
            1 for p in ordered for e in p.get("elements", []) if e.get("scan")
        )
        is_scanned = scan_els > 0 or (ocr_els > 0 and len(raw_markdown.strip()) > 0 and scan_els >= page_count // 3)

        extracted_images: list[ExtractedImage] = []
        filename_map: dict[str, str] = {}
        for img_file in sorted(images_dir.iterdir()):
            if not img_file.is_file():
                continue
            webp_name = f"{img_file.stem}.webp"
            webp_bytes = self._to_webp_bytes(img_file.read_bytes())
            filename_map[img_file.name] = webp_name
            extracted_images.append(
                ExtractedImage(filename=webp_name, data=webp_bytes, content_type="image/webp")
            )

        return ExtractedBook(
            page_count=page_count,
            is_scanned=is_scanned,
            raw_markdown=raw_markdown,
            pdf_meta=info.get("meta") or {},
            cover_webp=cover_webp,
            images=tuple(extracted_images),
            filename_map=filename_map,
        )


class PdfJobProcessor:
    """Orchestrates downloading, extracting, Gemini formatting, and saving a PDF job."""

    def __init__(
        self,
        job_repo: PdfJobRepository,
        book_repo: DatabaseBookRepository,
        storage: ObjectStorage,
        extractor: PdfExtractor,
        formatter: GeminiFormatter,
    ) -> None:
        self._job_repo = job_repo
        self._book_repo = book_repo
        self._storage = storage
        self._extractor = extractor
        self._formatter = formatter

    def _ensure_not_cancelled(self, job_id: str) -> None:
        latest = self._job_repo.get_job(job_id)
        if latest and latest["status"] == JobStatus.FAILED:
            raise PdfJobError(
                latest.get("error_message") or "Job was cancelled.",
                code="JOB_CANCELLED",
            )

    def _persist_closed_chapters(
        self,
        slug: str,
        closed_chapters: list[ClosedChapter],
        primary_lang: str,
        filename_map: dict[str, str],
        start_chapter_id: int,
    ) -> int:
        if not closed_chapters:
            return start_chapter_id

        rows: list[dict[str, Any]] = []
        cid = start_chapter_id
        for ch in closed_chapters:
            body_md = ChapterBuilder.rewrite_asset_urls(
                ch.markdown, slug=slug, filename_map=filename_map
            ).strip()
            if not body_md:
                continue
            logger.info(
                "PDF chapter persisted: slug=%s chapter_id=%d title_chars=%d pages=%d-%d markdown_chars=%d",
                slug,
                cid,
                len(ch.title),
                ch.start_page,
                ch.end_page,
                len(body_md),
            )
            logger.info("PDF chapter body chapter_id=%d BEGIN\n%s\nPDF chapter body chapter_id=%d END", cid, body_md, cid)
            rows.append(
                {
                    "id": cid,
                    "language": primary_lang,
                    "title": ch.title[:200],
                    "body_markdown": body_md,
                }
            )
            cid += 1

        if rows:
            self._book_repo.append_chapters(slug, rows)
        return cid

    def process_job(self, job_id: str) -> str:
        """Execute the full pipeline for `job_id` and return the created `book_slug`."""
        job = self._job_repo.get_job(job_id)
        if not job:
            raise PdfJobError(f"PDF job '{job_id}' not found.", code="JOB_NOT_FOUND")
        if job["status"] == JobStatus.FAILED:
            raise PdfJobError(
                job.get("error_message") or "Job was cancelled.",
                code="JOB_CANCELLED",
            )

        try:
            with tempfile.TemporaryDirectory(prefix="nebab_pdf_") as tmp_str:
                work_dir = Path(tmp_str)
                local_pdf = work_dir / "source.pdf"

                pdf_bytes = self._storage.download_bytes(job["pdf_b2_key"])
                if not pdf_bytes.startswith(b"%PDF-"):
                    raise PdfExtractionError("Downloaded object is not a valid PDF (%PDF- missing).")
                local_pdf.write_bytes(pdf_bytes)

                self._job_repo.update_job(
                    job_id,
                    status=JobStatus.EXTRACTING,
                    progress_percent=15,
                    stage_message="Extracting text, figures, and OCR...",
                )
                extracted = self._extractor.extract(local_pdf, work_dir)
                logger.info(
                    "PDF Stage 4 extraction complete: job_id=%s pages=%d scanned=%s raw_markdown_chars=%d images=%d",
                    job_id,
                    extracted.page_count,
                    extracted.is_scanned,
                    len(extracted.raw_markdown),
                    len(extracted.images),
                )
                logger.info("PDF Stage 4 raw Markdown BEGIN job_id=%s\n%s\nPDF Stage 4 raw Markdown END job_id=%s", job_id, extracted.raw_markdown, job_id)
                cleaned_raw = ChapterBuilder.strip_recurring_margin_lines(extracted.raw_markdown)
                logger.info(
                    "PDF Stage 4 margin cleanup: job_id=%s markdown_chars_before=%d after=%d",
                    job_id,
                    len(extracted.raw_markdown),
                    len(cleaned_raw),
                )
                logger.info("PDF Stage 4 cleaned Markdown BEGIN job_id=%s\n%s\nPDF Stage 4 cleaned Markdown END job_id=%s", job_id, cleaned_raw, job_id)

                self._job_repo.update_job(
                    job_id,
                    status=JobStatus.FORMATTING,
                    progress_percent=45,
                    page_count=extracted.page_count,
                    is_scanned=extracted.is_scanned,
                    stage_message="Analyzing book metadata...",
                )

                meta = self._formatter.extract_metadata(
                    cleaned_raw, extracted.pdf_meta
                )
                chunks = ChapterBuilder.chunk_markdown(cleaned_raw)
                if not chunks:
                    raise PdfExtractionError("No readable text could be extracted from this PDF.")
                logger.info(
                    "PDF chunking complete: job_id=%s max_chunk_chars=%d chunks=%d chunk_sizes=%s",
                    job_id,
                    ChapterBuilder.MAX_CHUNK_CHARS,
                    len(chunks),
                    [len(chunk) for chunk in chunks],
                )
                for chunk_index, chunk_text in enumerate(chunks, start=1):
                    logger.info(
                        "PDF raw Gemini chunk BEGIN job_id=%s chunk=%d/%d\n%s\nPDF raw Gemini chunk END job_id=%s chunk=%d/%d",
                        job_id,
                        chunk_index,
                        len(chunks),
                        chunk_text,
                        job_id,
                        chunk_index,
                        len(chunks),
                    )

                slug = ChapterBuilder.build_slug(
                    meta["title_en"],
                    lambda candidate: self._book_repo.get_book(candidate) is not None,
                )

                cover_key = None
                if extracted.cover_webp:
                    cover_key = f"books/{slug}/cover.webp"
                    self._storage.upload_bytes(cover_key, extracted.cover_webp, "image/webp")

                for img in extracted.images:
                    self._storage.upload_bytes(
                        f"books/{slug}/images/{img.filename}",
                        img.data,
                        img.content_type,
                    )

                languages = [str(lang).strip().lower() for lang in meta["languages"] if str(lang).strip()]
                primary_lang = languages[0] if languages else "am"

                self._book_repo.create_book(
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
                self._job_repo.update_job(
                    job_id,
                    status=JobStatus.FORMATTING,
                    progress_percent=50,
                    book_slug=slug,
                    stage_message=f"Structuring chapters (0/{len(chunks)} chunks)...",
                )

                accumulator = ChapterContinuationAccumulator()
                next_chapter_id = 1
                total_chunks = len(chunks)

                for idx, chunk_md in enumerate(chunks):
                    self._ensure_not_cancelled(job_id)
                    structured = self._formatter.process_structured_chunk(
                        chunk_md=chunk_md,
                        previous_tail_title=accumulator.previous_tail_title,
                        chunk_index=idx,
                        total_chunks=total_chunks,
                    )
                    chunk_start_page, _ = ChapterBuilder.extract_page_range(chunk_md)
                    previous_tail_title = accumulator.previous_tail_title
                    newly_closed = accumulator.apply_chunk_result(
                        structured,
                        default_start_page=chunk_start_page,
                    )
                    logger.info(
                        "PDF chunk assembled: job_id=%s chunk=%d/%d previous_tail_title_present=%s newly_closed_count=%d pending_tail_title_present=%s pending_tail_chars=%d",
                        job_id,
                        idx + 1,
                        total_chunks,
                        bool(previous_tail_title),
                        len(newly_closed),
                        bool(accumulator.previous_tail_title),
                        accumulator.pending_tail_chars,
                    )
                    logger.info(
                        "PDF assembled closed chapters BEGIN job_id=%s chunk=%d/%d\n%s\nPDF assembled closed chapters END job_id=%s chunk=%d/%d",
                        job_id,
                        idx + 1,
                        total_chunks,
                        "\n\n".join(
                            f"## {chapter.title} (pages {chapter.start_page}-{chapter.end_page})\n\n{chapter.markdown}"
                            for chapter in newly_closed
                        ),
                        job_id,
                        idx + 1,
                        total_chunks,
                    )
                    next_chapter_id = self._persist_closed_chapters(
                        slug=slug,
                        closed_chapters=newly_closed,
                        primary_lang=primary_lang,
                        filename_map=extracted.filename_map,
                        start_chapter_id=next_chapter_id,
                    )
                    pct = 50 + int(((idx + 1) / total_chunks) * 42)
                    ready_count = next_chapter_id - 1
                    self._job_repo.update_job(
                        job_id,
                        status=JobStatus.FORMATTING,
                        progress_percent=pct,
                        stage_message=f"Structured {ready_count} chapters ({idx + 1}/{total_chunks} chunks)...",
                    )
                    logger.info(
                        "PDF frontend status updated: job_id=%s progress=%d ready_chapters=%d chunk=%d/%d",
                        job_id,
                        pct,
                        ready_count,
                        idx + 1,
                        total_chunks,
                    )

                self._ensure_not_cancelled(job_id)
                trailing = accumulator.finalize()
                logger.info(
                    "PDF final tail finalized: job_id=%s chapter_count=%d",
                    job_id,
                    len(trailing),
                )
                logger.info(
                    "PDF final chapters BEGIN job_id=%s\n%s\nPDF final chapters END job_id=%s",
                    job_id,
                    "\n\n".join(
                        f"## {chapter.title} (pages {chapter.start_page}-{chapter.end_page})\n\n{chapter.markdown}"
                        for chapter in trailing
                    ),
                    job_id,
                )
                next_chapter_id = self._persist_closed_chapters(
                    slug=slug,
                    closed_chapters=trailing,
                    primary_lang=primary_lang,
                    filename_map=extracted.filename_map,
                    start_chapter_id=next_chapter_id,
                )
                if next_chapter_id <= 1:
                    raise PdfExtractionError("Failed to organize extracted text into chapters.")

                self._storage.delete_object(job["pdf_b2_key"])

                self._job_repo.update_job(
                    job_id,
                    status=JobStatus.COMPLETED,
                    progress_percent=100,
                    book_slug=slug,
                    stage_message="Ready for draft review",
                )
                return slug
        except Exception as exc:
            self._job_repo.update_job(
                job_id,
                status=JobStatus.FAILED,
                error_message=str(exc)[:1000],
            )
            raise
