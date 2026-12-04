"""End-to-end PDF extraction, Gemini structuring, and persistence pipeline."""

from __future__ import annotations

from abc import ABC, abstractmethod
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass
import importlib.util
import io
import json
import logging
import math
from pathlib import Path
import sys
from typing import Any, Callable, Optional

from app.services.book_repository import DatabaseBookRepository
from app.services.pdf_jobs import JobStatus, PdfJobError, PdfJobRepository
from app.services.storage import ObjectStorage
from worker.chapter_accumulator import ChapterContinuationAccumulator, ClosedChapter
from worker.chapter_builder import ChapterBuilder
from worker.gemini_client import (
    GeminiFormatter,
)
from worker.toc_detector import (
    TOC_SCAN_MAX_PAGES,
    PdfExtractionError,
    TocDetectionResult,
    TocEntry,
    detect_toc,
)


logger = logging.getLogger(__name__)

# Bound concurrent page OCR to limit peak memory and Tesseract CPU oversubscription.
PDF_EXTRACTION_MAX_WORKERS = 3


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
    pdf_toc: tuple[tuple[int, str, int], ...] = ()


class PdfExtractor(ABC):
    """Abstract interface for extracting markdown, cover, and images from a PDF."""

    @abstractmethod
    def extract(
        self,
        pdf_path: Path,
        work_dir: Path,
        progress_callback: Optional[Callable[[int, int], None]] = None,
    ) -> ExtractedBook:
        """Extract ordered markdown, cover WebP, and inline images from `pdf_path`."""

    @abstractmethod
    def detect_toc(
        self,
        pdf_path: Path,
        work_dir: Path,
        formatter: GeminiFormatter,
    ) -> TocDetectionResult:
        """OCR only the bounded TOC preview and fail before full extraction if absent."""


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

    def detect_toc(
        self,
        pdf_path: Path,
        work_dir: Path,
        formatter: GeminiFormatter,
    ) -> TocDetectionResult:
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
            pdf_toc = tuple(
                (int(item[0]), str(item[1]), int(item[2]))
                for item in doc.get_toc()
                if len(item) >= 3
            )
        finally:
            doc.close()

        mod = self._load_extractor_module()
        preview_dir = work_dir / "toc_preview"
        preview_images_dir = preview_dir / "images"
        preview_images_dir.mkdir(parents=True, exist_ok=True)
        cfg = self._extraction_config(preview_dir, raster_mode="render")
        page_indices = list(range(min(page_count, TOC_SCAN_MAX_PAGES)))
        info = mod.scan_document(
            str(pdf_path),
            sample=len(page_indices),
            page_limit=len(page_indices),
        )
        preview_pages = mod.worker((str(pdf_path), page_indices, cfg, info))
        preview_pages.sort(key=lambda page: page["page"])
        preview_markdown = mod.to_markdown(preview_pages, cfg)
        return detect_toc(
            raw_markdown=preview_markdown,
            pdf_toc=pdf_toc,
            formatter=formatter,
        )

    def _extraction_config(self, out_dir: Path, raster_mode: str = "extract") -> dict[str, Any]:
        return {
            "out": str(out_dir),
            "dpi": 180,
            "max_px": 3200,
            "raster_mode": raster_mode,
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

    def extract(
        self,
        pdf_path: Path,
        work_dir: Path,
        progress_callback: Optional[Callable[[int, int], None]] = None,
    ) -> ExtractedBook:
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
            raw_toc = doc.get_toc() or []
            pdf_toc = tuple(
                (int(item[0]), str(item[1]), int(item[2]))
                for item in raw_toc
                if len(item) >= 3
            )
        finally:
            doc.close()

        mod = self._load_extractor_module()
        out_dir = work_dir / "extracted"
        images_dir = out_dir / "images"
        images_dir.mkdir(parents=True, exist_ok=True)

        cfg = self._extraction_config(out_dir)

        logger.info("PDF Stage 4 layout scan BEGIN pages=%d", page_count)
        info = mod.scan_document(str(pdf_path))
        logger.info("PDF Stage 4 layout scan END pages=%d", info["pages"])
        pages = list(range(info["pages"]))
        chunk = max(1, min(25, math.ceil(len(pages) / 4)))
        page_batches = [pages[i : i + chunk] for i in range(0, len(pages), chunk)]
        worker_count = min(PDF_EXTRACTION_MAX_WORKERS, len(page_batches))
        ordered = []
        completed_pages = 0
        logger.info(
            "PDF Stage 4 OCR scheduling: pages=%d batches=%d batch_size<=%d workers=%d worker_cap=%d",
            len(pages),
            len(page_batches),
            chunk,
            worker_count,
            PDF_EXTRACTION_MAX_WORKERS,
        )
        if worker_count == 1:
            for page_batch in page_batches:
                worker_args = (
                    (str(pdf_path), page_batch, cfg, info, progress_callback)
                    if progress_callback is not None
                    else (str(pdf_path), page_batch, cfg, info)
                )
                batch_result = mod.worker(worker_args)
                ordered.extend(batch_result)
                completed_pages += len(page_batch)
                logger.info(
                    "PDF Stage 4 OCR batch completed: pages_completed=%d/%d batch_pages=%d",
                    completed_pages,
                    len(pages),
                    len(page_batch),
                )
        else:
            with ProcessPoolExecutor(max_workers=worker_count) as executor:
                future_batches = {
                    executor.submit(
                        _extract_pdf_page_batch,
                        str(pdf_path),
                        page_batch,
                        cfg,
                        info,
                    ): page_batch
                    for page_batch in page_batches
                }
                for future in as_completed(future_batches):
                    page_batch = future_batches[future]
                    batch_result = future.result()
                    ordered.extend(batch_result)
                    completed_pages += len(page_batch)
                    if progress_callback is not None:
                        progress_callback(completed_pages, len(pages))
                    logger.info(
                        "PDF Stage 4 OCR batch completed: pages_completed=%d/%d batch_pages=%d workers=%d",
                        completed_pages,
                        len(pages),
                        len(page_batch),
                        worker_count,
                    )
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
            pdf_toc=pdf_toc,
        )


def _extract_pdf_page_batch(
    pdf_path: str,
    page_batch: list[int],
    cfg: dict[str, Any],
    info: dict[str, Any],
) -> list[dict[str, Any]]:
    """Process one OCR batch through an importable top-level worker target."""
    extractor_module = PyMuPdfExtractor._load_extractor_module()
    return extractor_module.worker((pdf_path, page_batch, cfg, info))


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
            self._book_repo.upsert_appended_chapters(slug, rows)
        return cid

    @staticmethod
    def _artifact_keys(job_id: str) -> tuple[str, str]:
        prefix = f"pdf-jobs/{job_id}"
        return f"{prefix}/extraction.zip", f"{prefix}/checkpoint.json"

    @staticmethod
    def _toc_to_dict(toc: TocDetectionResult) -> dict[str, Any]:
        return {
            "entries": [entry.__dict__ for entry in toc.entries],
            "all_entries": [entry.__dict__ for entry in toc.all_entries],
            "source": toc.source,
            "page_offset": toc.page_offset,
        }

    @staticmethod
    def _toc_from_dict(value: dict[str, Any]) -> TocDetectionResult:
        if not isinstance(value, dict):
            raise PdfExtractionError("Stored extraction artifact has invalid TOC data.")
        try:
            entries = tuple(TocEntry(**entry) for entry in value["entries"])
            all_entries = tuple(TocEntry(**entry) for entry in value["all_entries"])
            source = value["source"]
            page_offset = value["page_offset"]
        except (KeyError, TypeError) as exc:
            raise PdfExtractionError("Stored extraction artifact has invalid TOC entries.") from exc
        if not entries or not all_entries or not isinstance(source, str):
            raise PdfExtractionError("Stored extraction artifact has empty or invalid TOC data.")
        if page_offset is not None and (isinstance(page_offset, bool) or not isinstance(page_offset, int)):
            raise PdfExtractionError("Stored extraction artifact has an invalid TOC page offset.")
        return TocDetectionResult(entries, all_entries, source, page_offset)

    def _save_checkpoint(self, key: str, checkpoint: dict[str, Any]) -> None:
        encoded = json.dumps(checkpoint, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._storage.upload_bytes(key, encoded, "application/json")

    def _load_checkpoint(
        self, key: str, job_id: str, source_sha256: Optional[str]
    ) -> dict[str, Any]:
        try:
            checkpoint = json.loads(self._storage.download_bytes(key))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise PdfJobError(f"PDF job {job_id} has an invalid stored checkpoint: {exc}") from exc
        if not isinstance(checkpoint, dict):
            raise PdfJobError(f"PDF job {job_id} checkpoint must be a JSON object.")
        if checkpoint.get("version") != 1 or checkpoint.get("job_id") != job_id:
            raise PdfJobError(f"PDF job {job_id} checkpoint version or job ID is invalid.")
        checkpoint_sha256 = checkpoint.get("source_sha256")
        if not isinstance(checkpoint_sha256, str) or len(checkpoint_sha256) != 64:
            raise PdfJobError(f"PDF job {job_id} checkpoint source SHA-256 is invalid.")
        if source_sha256 and checkpoint_sha256 != source_sha256:
            raise PdfJobError(f"PDF job {job_id} checkpoint does not match its uploaded PDF.")
        next_chunk = checkpoint.get("next_chunk_index")
        total_chunks = checkpoint.get("total_chunks")
        next_chapter_id = checkpoint.get("next_chapter_id")
        if (
            isinstance(next_chunk, bool)
            or not isinstance(next_chunk, int)
            or isinstance(total_chunks, bool)
            or not isinstance(total_chunks, int)
            or total_chunks <= 0
            or next_chunk < 0
            or next_chunk > total_chunks
            or isinstance(next_chapter_id, bool)
            or not isinstance(next_chapter_id, int)
            or next_chapter_id <= 0
            or not isinstance(checkpoint.get("accumulator"), dict)
            or not isinstance(checkpoint.get("artifact_key"), str)
        ):
            raise PdfJobError(f"PDF job {job_id} checkpoint fields are invalid.")
        return checkpoint

    @staticmethod
    def _extracted_from_artifacts(artifacts: PersistedPdfArtifacts) -> ExtractedBook:
        return ExtractedBook(
            page_count=artifacts.page_count,
            is_scanned=artifacts.is_scanned,
            raw_markdown=artifacts.cleaned_markdown,
            pdf_meta=artifacts.pdf_meta,
            cover_webp=artifacts.cover_webp,
            images=tuple(
                ExtractedImage(filename, data, content_type)
                for filename, data, content_type in artifacts.images
            ),
            filename_map=artifacts.filename_map,
            pdf_toc=artifacts.pdf_toc,
        )

    @staticmethod
    def _checkpoint(
        job_id: str,
        source_sha256: str,
        artifact_key: str,
        next_chunk_index: int,
        total_chunks: int,
        next_chapter_id: int,
        accumulator: ChapterContinuationAccumulator,
    ) -> dict[str, Any]:
        return {
            "version": 1,
            "job_id": job_id,
            "source_sha256": source_sha256,
            "artifact_key": artifact_key,
            "next_chunk_index": next_chunk_index,
            "total_chunks": total_chunks,
            "next_chapter_id": next_chapter_id,
            "accumulator": accumulator.checkpoint(),
        }

    def process_job(self, job_id: str) -> str:
        from worker.pdf_job_resume import process_resumable_job

        return process_resumable_job(self, job_id)
