"""End-to-end PDF extraction, AI text structuring, and persistence pipeline."""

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
from worker.chapter_contract import ChapterPart, calculate_source_hash
from worker.formatter_protocol import TextFormatter, TranslationFormatter
from worker.pdf_job_artifacts import PersistedPdfArtifacts, PersistedPdfExtraction
from worker.language_detection import (
    LANGUAGE_AMHARIC,
    LANGUAGE_ENGLISH,
    detect_primary_language,
)
from worker.toc_detector import (
    TOC_BACK_SCAN_PAGES,
    TOC_SCAN_MAX_PAGES,
    PdfExtractionError,
    TocDetectionResult,
    TocEntry,
    detect_toc,
)


logger = logging.getLogger(__name__)

# Bound concurrent page OCR to limit peak memory and Tesseract CPU oversubscription.
PDF_EXTRACTION_MAX_WORKERS = 3
ENGLISH_ONLY_TRANSLATION_ERROR = (
    "The provided PDF is Amharic or unknown book. "
    "Upload another book and try again (only English books are supported)."
)
LANGUAGE_SELECTION_ERROR = (
    "Could not confidently identify this PDF as English or Amharic. "
    "Choose the source language and upload again."
)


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
    text_only_scanned_pdf: bool = False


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
        formatter: TextFormatter,
        language_callback: Optional[Callable[[str, str], None]] = None,
        preview_progress_callback: Optional[Callable[[int, int], None]] = None,
        require_english_only: bool = False,
        allow_amharic_native: bool = False,
    ) -> TocDetectionResult:
        """Detect TOC from bookmarks or bounded preview pages; returns source='none' if absent."""


# Process-local cache for persistent multiprocessing workers (Windows spawn-safe)
_PROC_EXTRACTOR_MOD = None
_PROC_INIT_DONE = False


def _init_pdf_worker(pdf_path: str, cfg: dict[str, Any], info: dict[str, Any]) -> None:
    """Initialize extractor module, PDF handle, and OCR engine once per worker process."""
    global _PROC_EXTRACTOR_MOD, _PROC_INIT_DONE
    _PROC_EXTRACTOR_MOD = PyMuPdfExtractor._load_extractor_module()
    if hasattr(_PROC_EXTRACTOR_MOD, "_init_worker"):
        _PROC_EXTRACTOR_MOD._init_worker(pdf_path, cfg, info)
        _PROC_INIT_DONE = True
    else:
        _PROC_INIT_DONE = False


def _extract_pdf_page_batch(
    pdf_path: str,
    page_batch: list[int],
    cfg: dict[str, Any],
    info: dict[str, Any],
) -> list[dict[str, Any]]:
    """Process one OCR batch using persistent worker state when available."""
    global _PROC_EXTRACTOR_MOD
    if _PROC_INIT_DONE and _PROC_EXTRACTOR_MOD is not None and hasattr(_PROC_EXTRACTOR_MOD, "_worker_chunk"):
        return _PROC_EXTRACTOR_MOD._worker_chunk(page_batch)
    extractor_module = _PROC_EXTRACTOR_MOD or PyMuPdfExtractor._load_extractor_module()
    return extractor_module.worker((pdf_path, page_batch, cfg, info))


class PyMuPdfExtractor(PdfExtractor):
    """Uses examples/pdf_extractor.py + PyMuPDF + Pillow to extract PDFs."""

    def __init__(
        self,
        max_pages: int = PdfJobRepository.MAX_PAGES,
        ocr_lang: str = "amh+eng",
        scanned_document_mode: str = "text_only",
        scanned_page_ratio_threshold: float = 0.60,
        force_ocr: bool = False,
    ) -> None:
        if scanned_document_mode not in {"text_only", "preserve_visuals"}:
            raise ValueError("scanned_document_mode must be 'text_only' or 'preserve_visuals'.")
        if not 0 < scanned_page_ratio_threshold <= 1:
            raise ValueError("scanned_page_ratio_threshold must be greater than 0 and at most 1.")
        self._max_pages = max_pages
        self._ocr_lang = ocr_lang
        self._scanned_document_mode = scanned_document_mode
        self._scanned_page_ratio_threshold = scanned_page_ratio_threshold
        self._force_ocr = force_ocr

    @staticmethod
    def _load_extractor_module():
        repo_root = Path(__file__).resolve().parent.parent
        module_path = repo_root / "examples" / "pdf_extractor.py"
        if not module_path.exists():
            raise PdfExtractionError(f"Extractor script not found: {module_path}")
        if "examples_pdf_extractor" in sys.modules:
            return sys.modules["examples_pdf_extractor"]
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

    def _extraction_config(
        self,
        out_dir: Path,
        raster_mode: str = "extract",
        text_only_scanned_pdf: bool = False,
    ) -> dict[str, Any]:
        return {
            "out": str(out_dir),
            "dpi": 300,
            "max_px": 4200,
            "raster_mode": raster_mode,
            "asides": "inline",
            "ocr": "auto",
            "lang": self._ocr_lang,
            "psm": None,
            "ocr_conf": 30.0,
            "ocr_min_pt": 24.0,
            "tesseract_cmd": None,
            "tessdata_dir": None,
            "force_ocr": self._force_ocr,
            "no_scan_images": True,
            "text_only_scanned_pdf": text_only_scanned_pdf,
            "vec_gap": 4.0,
            "merge_tol": 1.5,
            "max_fig_frac": 0.7,
            "min_pt": 4.0,
            "keep_recurring": False,
            "save_parts": False,
            "extract_tables": True,
            "include_annots": True,
            "dehyphenate": True,
            "join_cross_page": True,
            "running_heads": False,
            "debug": False,
        }

    def detect_toc(
        self,
        pdf_path: Path,
        work_dir: Path,
        formatter: TextFormatter,
        language_callback: Optional[Callable[[str, str], None]] = None,
        preview_progress_callback: Optional[Callable[[int, int], None]] = None,
        require_english_only: bool = False,
        allow_amharic_native: bool = False,
    ) -> TocDetectionResult:
        if hasattr(formatter, "set_prompt_context"):
            formatter.set_prompt_context("mixed", "mixed")
        try:
            import pymupdf as fitz
        except ImportError:
            import fitz

        doc = fitz.open(str(pdf_path))
        try:
            page_count = len(doc)
            if page_count <= 0:
                raise PdfExtractionError("PDF contains 0 pages.")
            pdf_toc = tuple(
                (int(item[0]), str(item[1]), int(item[2]))
                for item in (doc.get_toc() or [])
                if len(item) >= 3
            )
            quick_preview_text = (
                "\n".join(
                    doc[i].get_text("text")
                    for i in range(min(page_count, TOC_SCAN_MAX_PAGES))
                ).strip()
                if require_english_only or allow_amharic_native
                else ""
            )
        finally:
            doc.close()

        # Fast path: check embedded PDF bookmarks before running any preview OCR
        bookmark_check = detect_toc(raw_markdown="", pdf_toc=pdf_toc, formatter=formatter)
        if bookmark_check.source == "bookmarks" and bookmark_check.entries:
            if not require_english_only and not allow_amharic_native:
                return bookmark_check
            if quick_preview_text:
                quick_lang = detect_primary_language(quick_preview_text)
                if (quick_lang.ethiopic_letters + quick_lang.latin_letters) >= 20:
                    if language_callback is not None:
                        language_callback(quick_lang.mode, "opening_pages")
                    if require_english_only and quick_lang.mode != LANGUAGE_ENGLISH:
                        raise PdfExtractionError(ENGLISH_ONLY_TRANSLATION_ERROR)
                    if quick_lang.mode == LANGUAGE_ENGLISH or (
                        allow_amharic_native and quick_lang.mode == LANGUAGE_AMHARIC
                    ):
                        return bookmark_check

        mod = self._load_extractor_module()
        preview_dir = work_dir / "toc_preview"
        (preview_dir / "images").mkdir(parents=True, exist_ok=True)
        info = mod.scan_document(
            str(pdf_path),
            scanned_page_ratio_threshold=self._scanned_page_ratio_threshold,
            analyze_recurring_images=False,
        )
        source_mode = "ocr" if info.get("is_scanned_pdf", False) else "native"
        text_only = self._scanned_document_mode == "text_only" and info.get("is_scanned_pdf", False)
        cfg = self._extraction_config(
            preview_dir,
            raster_mode="extract",
            text_only_scanned_pdf=text_only,
        )

        # Pass 1: Opening pages (1..TOC_SCAN_MAX_PAGES)
        front_indices = list(range(min(page_count, TOC_SCAN_MAX_PAGES)))

        def report_preview_progress(completed_pdf_page: int, _document_page_count: int) -> None:
            if preview_progress_callback is not None:
                # Present this bounded pass as n / pages checked, rather than
                # n / total pages in the full PDF.
                preview_progress_callback(completed_pdf_page, len(front_indices))

        front_pages = mod.worker((str(pdf_path), front_indices, cfg, info, report_preview_progress))
        front_pages.sort(key=lambda page: page["page"])
        front_md = mod.to_markdown(front_pages, cfg)
        language = detect_primary_language(front_md)
        if (
            require_english_only
            and (language.ethiopic_letters + language.latin_letters) >= 20
            and language.mode != LANGUAGE_ENGLISH
        ):
            raise PdfExtractionError(ENGLISH_ONLY_TRANSLATION_ERROR)
        if hasattr(formatter, "set_prompt_context"):
            formatter.set_prompt_context(language.mode, source_mode)
        if language_callback is not None:
            language_callback(language.mode, "opening_pages")
        if bookmark_check.source == "bookmarks" and bookmark_check.entries:
            return bookmark_check
        result = detect_toc(raw_markdown=front_md, pdf_toc=(), formatter=formatter)
        if result.entries:
            return result

        # Pass 2: Closing pages for books with a back-of-book TOC (common in Amharic publications)
        if page_count > TOC_SCAN_MAX_PAGES:
            back_start = max(TOC_SCAN_MAX_PAGES, page_count - TOC_BACK_SCAN_PAGES)
            back_indices = list(range(back_start, page_count))
            if back_indices:
                logger.info(
                    "No TOC in opening %d pages; checking closing pages %d-%d.",
                    TOC_SCAN_MAX_PAGES,
                    back_indices[0] + 1,
                    back_indices[-1] + 1,
                )
                back_pages = mod.worker((str(pdf_path), back_indices, cfg, info))
                back_pages.sort(key=lambda page: page["page"])
                back_md = mod.to_markdown(back_pages, cfg)
                if language.mode == "mixed":
                    back_language = detect_primary_language(back_md)
                    if hasattr(formatter, "set_prompt_context"):
                        formatter.set_prompt_context(back_language.mode, source_mode)
                    if language_callback is not None:
                        language_callback(back_language.mode, "closing_pages")
                back_result = detect_toc(raw_markdown=back_md, pdf_toc=(), formatter=formatter)
                if back_result.entries:
                    return back_result

        return TocDetectionResult(entries=(), all_entries=(), source="none", page_offset=None)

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

        logger.info("PDF Stage 4 layout scan BEGIN pages=%d", page_count)
        info = mod.scan_document(
            str(pdf_path),
            scanned_page_ratio_threshold=self._scanned_page_ratio_threshold,
        )
        text_only_scanned_pdf = (
            self._scanned_document_mode == "text_only" and info.get("is_scanned_pdf", False)
        )
        cfg = self._extraction_config(out_dir, text_only_scanned_pdf=text_only_scanned_pdf)
        logger.info(
            "PDF Stage 4 layout scan END pages=%d sample=%d scanned_sample_pages=%d scanned_ratio=%.3f scanned_pdf=%s mode=%s",
            info["pages"],
            info.get("sampled_pages", 0),
            info.get("scanned_sample_pages", 0),
            info.get("scanned_page_ratio", 0.0),
            info.get("is_scanned_pdf", False),
            "text_only" if text_only_scanned_pdf else "preserve_visuals",
        )

        pages = list(range(info["pages"]))
        # Report extraction progress at least every five completed pages.
        chunk = max(1, min(5, math.ceil(len(pages) / (PDF_EXTRACTION_MAX_WORKERS * 3))))
        page_batches = [pages[i : i + chunk] for i in range(0, len(pages), chunk)]
        worker_count = min(PDF_EXTRACTION_MAX_WORKERS, len(page_batches))
        ordered: list[dict[str, Any]] = []
        completed_pages = 0

        if worker_count == 1:
            for page_batch in page_batches:
                batch_result = mod.worker((str(pdf_path), page_batch, cfg, info))
                ordered.extend(batch_result)
                completed_pages += len(page_batch)
                if progress_callback is not None:
                    progress_callback(completed_pages, len(pages))
        else:
            with ProcessPoolExecutor(
                max_workers=worker_count,
                initializer=_init_pdf_worker,
                initargs=(str(pdf_path), cfg, info),
            ) as executor:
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
        scan_els = sum(1 for p in ordered for e in p.get("elements", []) if e.get("scan"))
        is_scanned = bool(info.get("is_scanned_pdf")) or scan_els > 0

        logger.info(
            "PDF extraction complete: pages=%d scanned=%s scan_elements=%d extracted_markdown_chars=%d",
            page_count,
            is_scanned,
            scan_els,
            len(raw_markdown),
        )
        extracted_images: list[ExtractedImage] = []
        filename_map: dict[str, str] = {}
        cover_webp: Optional[bytes] = None
        # The cover remains a book asset even when scanned-page visuals are omitted
        # from text-only OCR extraction.
        cover_doc = fitz.open(str(pdf_path))
        try:
            first_pix = cover_doc[0].get_pixmap(dpi=150)
            cover_webp = self._to_webp_bytes(first_pix.tobytes("png"), max_side=640, quality=78)
        finally:
            cover_doc.close()

        if not text_only_scanned_pdf:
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
            text_only_scanned_pdf=text_only_scanned_pdf,
        )


class PdfJobProcessor:
    """Orchestrates downloading, extracting, AI structuring, and saving a PDF job."""

    def __init__(
        self,
        job_repo: PdfJobRepository,
        book_repo: DatabaseBookRepository,
        storage: ObjectStorage,
        extractor: PdfExtractor,
        formatter: TextFormatter,
        translation_formatter: Optional[TranslationFormatter] = None,
    ) -> None:
        self._job_repo = job_repo
        self._book_repo = book_repo
        self._storage = storage
        self._extractor = extractor
        self._formatter = formatter
        self._translation_formatter = translation_formatter
        if translation_formatter is not None:
            source_provider = str(getattr(formatter, "provider", "")).strip().lower()
            translation_provider = str(getattr(translation_formatter, "provider", "")).strip().lower()
            if source_provider != "groq" or translation_provider not in {"google", "gemini"}:
                raise ValueError(
                    "Bilingual processing requires Groq to structure the English source "
                    "and Gemini to translate canonical chapter parts."
                )

    def _ensure_not_cancelled(self, job_id: str) -> None:
        latest = self._job_repo.get_job(job_id)
        if latest and latest["status"] in {JobStatus.FAILED, JobStatus.CANCELLING, JobStatus.CANCELLED}:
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
        translated_titles: Optional[dict[int, str]] = None,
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
            display_title = (
                translated_titles.get(ch.chapter_index, ch.title)
                if translated_titles is not None and ch.chapter_index is not None
                else ch.title
            )
            split_parts = ChapterBuilder.split_oversized_chapter(
                title=display_title,
                body_markdown=body_md,
                language=primary_lang,
            )
            for part_title, part_body in split_parts:
                logger.info(
                    "PDF chapter persisted: chapter_id=%d title_chars=%d pages=%d-%d markdown_chars=%d",
                    cid,
                    len(part_title),
                    ch.start_page,
                    ch.end_page,
                    len(part_body),
                )
                rows.append(
                    {
                        "id": cid,
                        "language": primary_lang,
                        "title": part_title,
                        "body_markdown": part_body,
                        "review_note": ch.review_note,
                    }
                )
                cid += 1

        if rows:
            self._book_repo.upsert_appended_chapters(slug, rows)
        return cid

    def _build_bilingual_translation_parts(
        self,
        *,
        job_id: str,
        slug: str,
        chapters: list[ClosedChapter],
        filename_map: dict[str, str],
        start_chapter_id: int,
    ) -> tuple[list[ChapterPart], int]:
        parts: list[ChapterPart] = []
        next_chapter_id = start_chapter_id
        for chapter in chapters:
            source_index = chapter.chapter_index
            if source_index is None:
                raise PdfJobError(
                    "A finalized bilingual source chapter is missing its TOC identity.",
                    code="BILINGUAL_ALIGNMENT_FAILED",
                )
            source_body = ChapterBuilder.rewrite_asset_urls(
                chapter.markdown, slug=slug, filename_map=filename_map
            ).strip()
            split_parts = ChapterBuilder.split_oversized_chapter(
                title=chapter.title,
                body_markdown=source_body,
                language="en",
            )
            if not split_parts:
                continue
            part_count = len(split_parts)
            for part_index, (title_en, source_markdown) in enumerate(split_parts, start=1):

                source_hash = calculate_source_hash(
                    source_chapter_index=source_index,
                    part_index=part_index,
                    source_markdown=source_markdown,
                )
                parts.append(
                    ChapterPart(
                        job_id=job_id,
                        chapter_id=next_chapter_id,
                        source_chapter_index=source_index,
                        part_index=part_index,
                        part_count=part_count,
                        title_en=title_en,
                        source_markdown=source_markdown,
                        source_hash=source_hash,
                        start_page=chapter.start_page,
                        end_page=chapter.end_page,
                        review_note=chapter.review_note,
                    )
                )
                next_chapter_id += 1
        return parts, next_chapter_id

    def _persist_bilingual_english_parts(
        self,
        slug: str,
        parts: list[ChapterPart],
    ) -> None:
        rows: list[dict[str, Any]] = []
        for part in parts:
            existing = self._book_repo.get_chapter(slug, part.chapter_id, language="en")
            if existing:
                existing_hash = calculate_source_hash(
                    source_chapter_index=part.source_chapter_index,
                    part_index=part.part_index,
                    source_markdown=existing["body"].strip(),
                )
                if existing_hash != part.source_hash:
                    raise PdfJobError(
                        f"Saved English chapter part {part.part_id} does not match its checkpoint.",
                        code="BILINGUAL_SOURCE_CHANGED",
                    )
                continue
            rows.append(
                {
                    "id": part.chapter_id,
                    "language": "en",
                    "title": part.title_en,
                    "body_markdown": part.source_markdown,
                    "review_note": part.review_note,
                }
            )
        if rows:
            self._book_repo.upsert_appended_chapters(slug, rows)

    def _persist_bilingual_amharic_part(
        self,
        slug: str,
        part: ChapterPart,
        translated_title: str,
        translation: str,
    ) -> None:
        source = self._book_repo.get_chapter(slug, part.chapter_id, language="en")
        if not source:
            raise PdfJobError(
                f"English source for translation part {part.part_id} is not saved.",
                code="BILINGUAL_SOURCE_MISSING",
            )
        source_hash = calculate_source_hash(
            source_chapter_index=part.source_chapter_index,
            part_index=part.part_index,
            source_markdown=source["body"].strip(),
        )
        if source_hash != part.source_hash:
            raise PdfJobError(
                f"English source for translation part {part.part_id} changed during translation.",
                code="BILINGUAL_SOURCE_CHANGED",
            )
        self._book_repo.upsert_appended_chapters(
            slug,
            [
                {
                    "id": part.chapter_id,
                    "language": "am",
                    "title": translated_title,
                    "body_markdown": translation,
                    "review_note": part.review_note,
                }
            ],
        )

    @staticmethod
    def _artifact_keys(job_id: str) -> tuple[str, str]:
        prefix = f"pdf-jobs/{job_id}"
        return f"{prefix}/extraction.zip", f"{prefix}/checkpoint.json"

    @staticmethod
    def _raw_extraction_key(job_id: str) -> str:
        return f"pdf-jobs/{job_id}/raw-extraction.zip"

    @staticmethod
    def _toc_to_dict(toc: TocDetectionResult) -> dict[str, Any]:
        return {
            "entries": [entry.__dict__ for entry in toc.entries],
            "all_entries": [entry.__dict__ for entry in toc.all_entries],
            "source": toc.source,
            "page_offset": toc.page_offset,
            "toc_pdf_pages": list(toc.toc_pdf_pages),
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
            toc_pdf_pages = tuple(int(p) for p in (value.get("toc_pdf_pages") or ()))
        except (KeyError, TypeError, ValueError) as exc:
            raise PdfExtractionError("Stored extraction artifact has invalid TOC entries.") from exc
        if not isinstance(source, str):
            raise PdfExtractionError("Stored extraction artifact has invalid TOC data.")
        if page_offset is not None and (isinstance(page_offset, bool) or not isinstance(page_offset, int)):
            raise PdfExtractionError("Stored extraction artifact has an invalid TOC page offset.")
        return TocDetectionResult(entries, all_entries, source, page_offset, toc_pdf_pages)

    def _save_checkpoint(self, key: str, checkpoint: dict[str, Any]) -> None:
        encoded = json.dumps(checkpoint, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self._storage.upload_bytes(key, encoded, "application/json")

    def _load_checkpoint(
        self,
        key: str,
        job_id: str,
        source_sha256: Optional[str],
        *,
        bilingual: bool = False,
    ) -> dict[str, Any]:
        try:
            checkpoint = json.loads(self._storage.download_bytes(key))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise PdfJobError(f"PDF job {job_id} has an invalid stored checkpoint: {exc}") from exc
        if not isinstance(checkpoint, dict):
            raise PdfJobError(f"PDF job {job_id} checkpoint must be a JSON object.")
        checkpoint_version = checkpoint.get("version")
        supported_versions = {2, 3} if bilingual else {1}
        if checkpoint.get("job_id") != job_id:
            raise PdfJobError(f"PDF job {job_id} checkpoint job ID is invalid.")
        if checkpoint_version not in supported_versions:
            processing_mode = "bilingual" if bilingual else "single-language"
            expected_versions = ", ".join(str(version) for version in sorted(supported_versions))
            raise PdfJobError(
                f"PDF job {job_id} checkpoint version {checkpoint_version!r} "
                f"is incompatible with {processing_mode} processing; expected version "
                f"{expected_versions}. Rebuild it from the original PDF after clearing "
                "the old checkpoint and extraction artifact."
            )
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
            or (
                bilingual
                and checkpoint_version == 2
                and not isinstance(checkpoint.get("translation_accumulator"), dict)
            )
            or not isinstance(checkpoint.get("artifact_key"), str)
        ):
            raise PdfJobError(f"PDF job {job_id} checkpoint fields are invalid.")
        pending_source_chunk = checkpoint.get("pending_source_chunk")
        if bilingual and pending_source_chunk is not None:
            if (
                not isinstance(pending_source_chunk, dict)
                or pending_source_chunk.get("chunk_index") != next_chunk
                or not isinstance(pending_source_chunk.get("closed_chapters"), list)
                or not isinstance(pending_source_chunk.get("segment_indices"), list)
                or any(
                    value is not None
                    and (isinstance(value, bool) or not isinstance(value, int))
                    for value in pending_source_chunk.get("segment_indices", [])
                )
                or not isinstance(pending_source_chunk.get("context_tail"), str)
                or not isinstance(pending_source_chunk.get("previous_tail"), str)
                or (
                    checkpoint_version == 3
                    and not isinstance(pending_source_chunk.get("translation_parts"), list)
                )
            ):
                raise PdfJobError(f"PDF job {job_id} has an invalid pending bilingual chunk.")
            if checkpoint_version == 3:
                try:
                    for part in pending_source_chunk["translation_parts"]:
                        ChapterPart.from_payload(part)
                except (TypeError, ValueError) as exc:
                    raise PdfJobError(
                        f"PDF job {job_id} has an invalid pending translation part."
                    ) from exc
        return checkpoint

    @staticmethod
    def _extracted_from_extraction_artifact(artifacts: PersistedPdfExtraction) -> ExtractedBook:
        return ExtractedBook(
            page_count=artifacts.page_count,
            is_scanned=artifacts.is_scanned,
            raw_markdown=artifacts.raw_markdown,
            pdf_meta=artifacts.pdf_meta,
            cover_webp=artifacts.cover_webp,
            images=tuple(
                ExtractedImage(filename, data, content_type)
                for filename, data, content_type in artifacts.images
            ),
            filename_map=artifacts.filename_map,
            pdf_toc=artifacts.pdf_toc,
            text_only_scanned_pdf=artifacts.text_only_scanned_pdf,
        )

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
            text_only_scanned_pdf=artifacts.text_only_scanned_pdf,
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
        previous_tail: str = "",
        bilingual: bool = False,
        pending_source_chunk: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        checkpoint: dict[str, Any] = {
            "version": 3 if bilingual else 1,
            "job_id": job_id,
            "source_sha256": source_sha256,
            "artifact_key": artifact_key,
            "next_chunk_index": next_chunk_index,
            "total_chunks": total_chunks,
            "next_chapter_id": next_chapter_id,
            "previous_tail": previous_tail,
            "accumulator": accumulator.checkpoint(),
        }
        if bilingual:
            checkpoint["pending_source_chunk"] = pending_source_chunk
        return checkpoint

    def process_job(self, job_id: str) -> str:
        from worker.pdf_job_resume import process_resumable_job

        return process_resumable_job(self, job_id)
