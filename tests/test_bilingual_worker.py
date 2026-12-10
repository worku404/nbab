from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest

from app.services.pdf_jobs import JobStatus, PdfJobError
from worker.chapter_accumulator import ChunkValidationError, ClosedChapter
from worker.formatter_settings import DEFAULT_API_TIMEOUT_SECONDS
from worker.gemini_client import GeminiConfig
from worker.groq_client import GroqConfig
from worker.pdf_pipeline import ExtractedBook, PdfExtractor, PdfJobProcessor
from worker.pdf_job_resume import (
    _normalize_pending_source_segment_indices,
    _structured_segment_indices,
    _validate_segment_alignment,
)
from worker.toc_detector import TocDetectionResult, TocEntry


class MemoryStorage:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def upload_bytes(self, object_key: str, data: bytes, content_type: str) -> None:
        self.objects[object_key] = data

    def download_bytes(self, object_key: str) -> bytes:
        return self.objects[object_key]

    def delete_object(self, object_key: str) -> None:
        del self.objects[object_key]

    def object_exists(self, object_key: str) -> bool:
        return object_key in self.objects


class StaticExtractor(PdfExtractor):
    def __init__(self, markdown: str) -> None:
        self.markdown = markdown
        self.english_only_required = False

    def detect_toc(
        self,
        pdf_path: Path,
        work_dir: Path,
        formatter: Any,
        language_callback=None,
        preview_progress_callback=None,
        require_english_only: bool = False,
    ) -> TocDetectionResult:
        self.english_only_required = require_english_only
        entry = TocEntry(index=1, label="Chapter 1", title="First Chapter", page_hint=1)
        if language_callback is not None:
            language_callback("english", "opening_pages")
        return TocDetectionResult(
            entries=(entry,),
            all_entries=(entry,),
            source="bookmarks",
            page_offset=None,
        )

    def extract(self, pdf_path: Path, work_dir: Path, progress_callback=None) -> ExtractedBook:
        if progress_callback is not None:
            progress_callback(1, 1)
        return ExtractedBook(
            page_count=1,
            is_scanned=False,
            raw_markdown=self.markdown,
            pdf_meta={},
            cover_webp=None,
            images=(),
            filename_map={},
        )


class EnglishFormatter:
    provider = "groq"
    model = "test-source"

    def __init__(self) -> None:
        self.calls = 0
        self.language_mode = ""

    def set_prompt_context(self, language_mode: str, source_mode: str) -> None:
        self.language_mode = language_mode

    def extract_metadata(self, front_matter_md: str, pdf_meta: dict[str, Any]) -> dict[str, Any]:
        return {
            "title_en": "Paired Test Book",
            "title_am": "የጥንድ ሙከራ መጽሐፍ",
            "author_en": "Test Author",
            "author_am": "ሙከራ ደራሲ",
            "description_en": "A paired test.",
            "description_am": "የጥንድ ሙከራ።",
            "languages": ["en"],
        }

    def process_structured_chunk(
        self,
        chunk_md: str,
        open_index: int | None,
        window_entries: list[TocEntry],
        chunk_index: int,
        total_chunks: int,
        **kwargs: Any,
    ) -> dict[str, Any]:
        self.calls += 1
        assert self.language_mode == "english"
        return {
            "segments": [
                {
                    "chapter_index": 1,
                    "title": "First Chapter",
                    "source_start": "First Chapter",
                    "markdown": "English chapter content with enough words for validation.",
                }
            ]
        }


class AmharicFormatter:
    provider = "google"
    model = "test-translation"

    def __init__(self) -> None:
        self.calls = 0
        self.fail_first_call = True
        self.translate_mode = False

    def set_prompt_context(
        self,
        language_mode: str,
        source_mode: str,
        *,
        translate_to_amharic: bool = False,
    ) -> None:
        self.translate_mode = translate_to_amharic

    def set_retry_observer(self, observer) -> None:
        self.retry_observer = observer

    def set_cancel_check(self, cancel_check) -> None:
        self.cancel_check = cancel_check

    def translate_toc_titles(self, entries: list[TocEntry]) -> dict[int, str]:
        return {1: "የመጀመሪያ ምዕራፍ"}

    def process_structured_chunk(
        self,
        chunk_md: str,
        open_index: int | None,
        window_entries: list[TocEntry],
        chunk_index: int,
        total_chunks: int,
        **kwargs: Any,
    ) -> dict[str, Any]:
        self.calls += 1
        assert self.translate_mode is True
        if self.fail_first_call:
            self.fail_first_call = False
            raise RuntimeError("translation provider unavailable for this attempt")
        return {
            "segments": [
                {
                    "chapter_index": 1,
                    "title": "First Chapter",
                    "source_start": "First Chapter",
                    "markdown": "የአማርኛ የምዕራፍ ይዘት በቂ ቃላት ያሉት ነው።",
                }
            ]
        }


def test_bilingual_worker_checkpoints_source_and_retries_only_translation(app) -> None:
    markdown = (
        "<!-- page 1 -->\nFirst Chapter\n"
        "This English source paragraph contains more than eighty Latin characters "
        "so language detection can classify the uploaded PDF as English."
    )
    extractor = StaticExtractor(markdown)
    english = EnglishFormatter()
    amharic = AmharicFormatter()
    storage = MemoryStorage()

    with app.app_context():
        job = app.pdf_job_repository.create_job(
            "bilingual_author", "uploads/bilingual/source.pdf", 1024
        )
        app.pdf_job_repository.update_job(job["job_id"], status=JobStatus.QUEUED)
        storage.upload_bytes(job["pdf_b2_key"], b"%PDF-1.7\nsource", "application/pdf")
        processor = PdfJobProcessor(
            job_repo=app.pdf_job_repository,
            book_repo=app.book_repository,
            storage=cast(Any, storage),
            extractor=cast(Any, extractor),
            formatter=cast(Any, english),
            translation_formatter=cast(Any, amharic),
        )

        try:
            processor.process_job(job["job_id"])
        except RuntimeError as exc:
            assert "translation provider unavailable" in str(exc)
        else:
            raise AssertionError("The first translation failure should stop the worker.")

        assert extractor.english_only_required is True
        assert english.calls == 1
        assert amharic.calls == 1
        failed = app.pdf_job_repository.get_job(job["job_id"])
        assert failed["status"] == JobStatus.FAILED

        app.pdf_job_repository.update_job(
            job["job_id"],
            status=JobStatus.QUEUED,
            progress_percent=0,
            clear_error=True,
            allow_from_failed=True,
        )
        slug = processor.process_job(job["job_id"])

        assert english.calls == 1
        assert amharic.calls == 2
        book = app.book_repository.get_book(slug)
        assert book["languages"] == ["en", "am"]
        english_chapter = app.book_repository.get_chapter(slug, 1, language="en")
        amharic_chapter = app.book_repository.get_chapter(slug, 1, language="am")
        assert english_chapter["title"] == "First Chapter"
        assert amharic_chapter["title"] == "የመጀመሪያ ምዕራፍ"
        assert english_chapter["body"] == "English chapter content with enough words for validation."
        assert "የአማርኛ" in amharic_chapter["body"]


def test_provider_clients_share_the_default_request_timeout() -> None:
    gemini = GeminiConfig.from_env({"GEMINI_API_KEY": "test-gemini-key"})
    groq = GroqConfig.from_env({"GROQ_API_KEY": "test-groq-key"})

    assert gemini.timeout_seconds == DEFAULT_API_TIMEOUT_SECONDS
    assert groq.timeout_seconds == DEFAULT_API_TIMEOUT_SECONDS


def test_bilingual_segment_alignment_ignores_blank_chapter_content() -> None:
    source = {
        "segments": [
            {"chapter_index": 1, "markdown": "English content."},
            {"chapter_index": 2, "markdown": "   "},
        ]
    }
    translated = {
        "segments": [
            {"chapter_index": 1, "markdown": "የእንግሊዝኛ ይዘት።"},
            {"chapter_index": 2, "markdown": "የሁለተኛ ምዕራፍ ይዘት።"},
        ]
    }
    source_indices = _structured_segment_indices(source)

    assert source_indices == [1]
    with pytest.raises(ChunkValidationError, match="do not match"):
        _validate_segment_alignment(_structured_segment_indices(translated), source_indices)


def test_old_pending_source_checkpoint_ignores_unaccepted_segment_ids() -> None:
    pending_source_chunk = {"segment_indices": [1, 2, 3]}
    english_closed = [
        ClosedChapter(
            title="First Chapter",
            start_page=1,
            end_page=2,
            markdown="English source chapter content.",
            chapter_index=1,
        )
    ]

    assert _normalize_pending_source_segment_indices(
        pending_source_chunk, english_closed, source_open_index=2
    ) == [1, 2]


def test_bilingual_chunk_rejects_different_chapter_identities() -> None:
    with pytest.raises(ChunkValidationError, match="do not match"):
        _validate_segment_alignment([1, 3], [1, 2])


def test_bilingual_persistence_rejects_different_source_page_ranges(app) -> None:
    with app.app_context():
        processor = PdfJobProcessor(
            job_repo=app.pdf_job_repository,
            book_repo=app.book_repository,
            storage=cast(Any, MemoryStorage()),
            extractor=cast(Any, StaticExtractor("")),
            formatter=cast(Any, EnglishFormatter()),
            translation_formatter=cast(Any, AmharicFormatter()),
        )
        english = ClosedChapter(
            title="First Chapter",
            start_page=1,
            end_page=2,
            markdown="English source chapter content.",
            review_note="",
            chapter_index=1,
        )
        amharic = ClosedChapter(
            title="First Chapter",
            start_page=1,
            end_page=3,
            markdown="የአማርኛ ምዕራፍ ይዘት።",
            review_note="",
            chapter_index=1,
        )

        with pytest.raises(PdfJobError, match="different source page ranges"):
            processor._persist_bilingual_chapters(
                slug="unused",
                english_chapters=[english],
                amharic_chapters=[amharic],
                filename_map={},
                start_chapter_id=1,
                translated_titles={1: "የመጀመሪያ ምዕራፍ"},
            )


def test_old_checkpoint_reports_bilingual_rebuild_requirement(app) -> None:
    storage = MemoryStorage()
    storage.upload_bytes(
        "checkpoint",
        b'{"version":1,"job_id":"job"}',
        "application/json",
    )
    processor = PdfJobProcessor(
        job_repo=app.pdf_job_repository,
        book_repo=app.book_repository,
        storage=cast(Any, storage),
        extractor=cast(Any, StaticExtractor("")),
        formatter=cast(Any, EnglishFormatter()),
        translation_formatter=cast(Any, AmharicFormatter()),
    )

    with pytest.raises(PdfJobError, match="original PDF"):
        processor._load_checkpoint("checkpoint", "job", None, bilingual=True)
