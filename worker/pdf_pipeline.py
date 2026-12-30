"""End-to-end PDF extraction, AI text structuring, and persistence pipeline."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any, Optional, cast

from app.services.book_repository import DatabaseBookRepository
from app.services.pdf_jobs import JobStatus, PdfJobError, PdfJobRepository
from app.services.storage import ObjectStorage
from worker.chapters.chapter_accumulator import ChapterContinuationAccumulator, ClosedChapter
from worker.chapters.chapter_builder import ChapterBuilder
from worker.chapters.chapter_contract import ChapterPart, calculate_source_hash
from worker.formatters.formatter_factory import create_formatter
from worker.formatters.formatter_protocol import (
    ChunkFormatter,
    MetadataFormatter,
    TocFormatter,
    TranslationFormatter,
)
from worker.pdf_job_artifacts import PersistedPdfArtifacts, PersistedPdfExtraction
from worker.stages.s3_extract_pdf import (
    ENGLISH_ONLY_TRANSLATION_ERROR,
    LANGUAGE_SELECTION_ERROR,
    PDF_EXTRACTION_MAX_WORKERS,
    ExtractedBook,
    ExtractedImage,
    PdfExtractor,
    PyMuPdfExtractor,
    _extract_pdf_page_batch,
    _init_pdf_worker,
)
from worker.toc_detector import PdfExtractionError, TocDetectionResult, TocEntry


logger = logging.getLogger(__name__)


class PdfJobProcessor:
    """Orchestrates downloading, extracting, AI structuring, and saving a PDF job."""

    def __init__(
        self,
        job_repo: PdfJobRepository,
        book_repo: DatabaseBookRepository,
        storage: ObjectStorage,
        extractor: PdfExtractor,
        formatter: ChunkFormatter,
        translation_formatter: Optional[TranslationFormatter] = None,
        *,
        metadata_formatter: Optional[MetadataFormatter] = None,
        toc_formatter: Optional[TocFormatter] = None,
        formatter_factory: Optional[Callable[[str], ChunkFormatter]] = None,
        route_auto_english_to_amharic: bool = False,
        max_pages: int | None = PdfJobRepository.MAX_PAGES,
    ) -> None:
        self._job_repo = job_repo
        self._book_repo = book_repo
        self._storage = storage
        self._extractor = extractor
        self._formatter = formatter
        self._translation_formatter = translation_formatter
        self._metadata_formatter = metadata_formatter
        if self._metadata_formatter is None:
            candidate = translation_formatter or formatter
            if isinstance(candidate, MetadataFormatter):
                self._metadata_formatter = candidate
        self._toc_formatter = toc_formatter
        if self._toc_formatter is None:
            candidate = translation_formatter or formatter
            if isinstance(candidate, TocFormatter):
                self._toc_formatter = candidate
        self._formatter_factory = formatter_factory or create_formatter
        self._route_auto_english_to_amharic = route_auto_english_to_amharic
        self._max_pages = max_pages
        if translation_formatter is not None:
            self._validate_bilingual_formatters(formatter, translation_formatter)

    @staticmethod
    def _validate_bilingual_formatters(
        formatter: ChunkFormatter,
        translation_formatter: TranslationFormatter,
    ) -> None:
        source_provider = str(getattr(formatter, "provider", "")).strip().lower()
        translation_provider = str(getattr(translation_formatter, "provider", "")).strip().lower()
        if source_provider != "groq" or translation_provider not in {"google", "gemini"}:
            raise ValueError(
                "Bilingual processing requires Groq to structure the English source "
                "and Gemini to translate canonical chapter parts."
            )

    def activate_english_bilingual_route(self) -> None:
        """Switch to Groq source formatting and Gemini translation after English detection."""
        formatter = self._formatter_factory("groq")
        candidate = self._formatter_factory("google")
        if not isinstance(candidate, MetadataFormatter):
            raise TypeError("The Gemini formatter must provide metadata extraction.")
        if not isinstance(candidate, TocFormatter):
            raise TypeError("The Gemini formatter must provide TOC extraction.")
        translation_formatter = cast(TranslationFormatter, candidate)
        self._validate_bilingual_formatters(formatter, translation_formatter)
        self._formatter = formatter
        self._translation_formatter = translation_formatter
        self._metadata_formatter = candidate
        self._toc_formatter = candidate

    def validate_page_count(self, page_count: int) -> None:
        """Enforce the account's page limit, including restored extraction artifacts."""
        if self._max_pages is not None and page_count > self._max_pages:
            raise PdfExtractionError(
                f"PDF has {page_count} pages, exceeding the {self._max_pages}-page limit."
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
