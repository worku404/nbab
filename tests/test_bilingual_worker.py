from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.services.pdf_jobs import JobStatus, PdfJobError
from worker.chapters.chapter_accumulator import (
    ChapterContinuationAccumulator,
    ClosedChapter,
)
from worker.chapters.chapter_contract import ChapterPart, calculate_source_hash
from worker.chapters.chapter_errors import ChunkValidationError
from worker.chapters.chapter_response_validation import ValidatedSegment
from worker.chapters.chapter_validation import validate_translation_response
from worker.formatters.formatter_errors import (
    FormatterAlignmentError,
    FormatterRecoverableRequestError,
    FormatterRequestTooLargeError,
)
from worker.formatters.formatter_settings import DEFAULT_API_TIMEOUT_SECONDS
from worker.providers.gemini import GeminiConfig
from worker.providers.groq import (
    DEFAULT_MAX_RETRY_WINDOW_SECONDS,
    GroqConfig,
    GroqConfigError,
    GroqFormatter,
    GroqKeyRejectedError,
    GroqRateLimitError,
    GroqRecoverableBadRequestError,
    GroqRequestTooLargeError,
    GroqRetryWindowExceededError,
    GroqStructuredOutputError,
    retry_after_seconds as _retry_after_seconds,
)
from worker.providers.groq.token_budget import estimate_prompt_tokens
from worker.pdf_job_resume import (
    _mark_translation_source_for_review,
    _process_chunk_with_recovery,
    _structured_segment_indices,
    _translate_chapter_part_with_retry,
    _validate_segment_alignment,
)
from worker.pdf_pipeline import ExtractedBook, PdfExtractor, PdfJobProcessor
from worker.language_detection import (
    LANGUAGE_AMHARIC,
    LANGUAGE_ENGLISH,
    UNSUPPORTED_LANGUAGE_ERROR,
    detect_primary_language,
)
from worker.stages.s2_job_mode import resolve_job_mode
from worker.stages.s4_detect_toc import resolve_language_and_prompt_context
from worker.toc_detector import (
    TocDetectionResult,
    TocEntry,
    apply_skip_filter,
)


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
        self.allow_amharic_native = False

    def detect_toc(
        self,
        pdf_path: Path,
        work_dir: Path,
        formatter: Any,
        language_callback=None,
        preview_progress_callback=None,
    ) -> TocDetectionResult:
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
        self.metadata_inputs: list[str] = []
        self.chunk_inputs: list[str] = []
        self.processing_mode = "standard"

    def set_prompt_context(
        self,
        language_mode: str,
        source_mode: str,
        *,
        translate_to_amharic: bool = False,
        processing_mode: str = "standard",
    ) -> None:
        self.language_mode = language_mode
        self.processing_mode = processing_mode

    def extract_metadata(self, front_matter_md: str, pdf_meta: dict[str, Any]) -> dict[str, Any]:
        self.metadata_inputs.append(front_matter_md)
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
        self.chunk_inputs.append(chunk_md)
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

    def extract_metadata(
        self, _opening_markdown: str, _pdf_meta: dict[str, Any]
    ) -> dict[str, Any]:
        return {
            "title_en": "Paired Test Book",
            "title_am": "የሙከራ መጽሐፍ",
            "author_en": "",
            "author_am": "",
            "description_en": "",
            "description_am": "",
            "languages": ["en", "am"],
            "chapter_label_en": "Chapter",
            "chapter_label_am": "ምዕራፍ",
        }

    def translate_toc_titles(self, entries: list[TocEntry]) -> dict[int, str]:
        return {1: "የመጀመሪያ ምዕራፍ"}

    def extract_toc_from_pages(
        self, _toc_pages_md: str, retry_reason: str | None = None
    ) -> list[dict[str, Any]]:
        return []

    def select_chapters_from_headings(
        self, _candidates: Any, _total_pages: int
    ) -> list[dict[str, Any]]:
        return []

    def translate_chapter_part(
        self,
        part: ChapterPart,
        *,
        request_attempt: int = 1,
        retry_reason: str | None = None,
    ) -> dict[str, Any]:
        self.calls += 1
        assert self.translate_mode is True
        if self.fail_first_call:
            self.fail_first_call = False
            raise RuntimeError("translation provider unavailable for this attempt")
        return {
            "title_am": "የመጀመሪያ ምዕራፍ",
            "translation": "የአማርኛ የምዕራፍ ይዘት በቂ ቃላት ያሉት ነው።",
        }


class NativeAmharicFormatter:
    provider = "google"
    model = "test-native-amharic"

    def __init__(self, *, fail_first_structure: bool = False) -> None:
        self.language_mode = ""
        self.contexts: list[tuple[str, str, bool]] = []
        self.fail_first_structure = fail_first_structure
        self.calls = 0

    def set_prompt_context(
        self,
        language_mode: str,
        source_mode: str,
        *,
        translate_to_amharic: bool = False,
        processing_mode: str = "standard",
    ) -> None:
        self.language_mode = language_mode
        self.contexts.append((language_mode, source_mode, translate_to_amharic))

    def extract_metadata(self, front_matter_md: str, pdf_meta: dict[str, Any]) -> dict[str, Any]:
        assert self.language_mode == "amharic"
        return {
            "title_en": "Native Amharic Test Book",
            "title_am": "የአማርኛ ሙከራ መጽሐፍ",
            "author_en": "",
            "author_am": "",
            "description_en": "",
            "description_am": "",
            "languages": ["am"],
            "chapter_label_en": "Chapter",
            "chapter_label_am": "ምዕራፍ",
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
        assert self.language_mode == "amharic"
        if self.fail_first_structure:
            self.fail_first_structure = False
            raise RuntimeError("temporary native formatter failure")
        return {
            "segments": [
                {
                    "chapter_index": 1,
                    "title": "ምዕራፍ አንድ",
                    "source_start": "ምዕራፍ አንድ",
                    "markdown": NATIVE_AMHARIC_BODY,
                }
            ]
        }


class NativeAmharicExtractor(StaticExtractor):
    def __init__(self) -> None:
        super().__init__(
            "<!-- page 1 -->\nምዕራፍ አንድ\n" + NATIVE_AMHARIC_BODY
        )
        self.allow_amharic_native = False
        self.require_english_only = False

    def detect_toc(
        self,
        pdf_path: Path,
        work_dir: Path,
        formatter: Any,
        language_callback=None,
        preview_progress_callback=None,
        require_english_only: bool = False,
        allow_amharic_native: bool = False,
    ) -> TocDetectionResult:
        self.require_english_only = require_english_only
        self.allow_amharic_native = allow_amharic_native
        if language_callback is not None:
            language_callback("amharic", "opening_pages")
        entry = TocEntry(index=1, label="ምዕራፍ አንድ", title="ምዕራፍ አንድ", page_hint=1)
        return TocDetectionResult(
            entries=(entry,),
            all_entries=(entry,),
            source="bookmarks",
            page_offset=None,
        )


NATIVE_AMHARIC_BODY = (
    "ይህ የአማርኛ መጽሐፍ ታሪክን እና ትምህርትን በጥልቀት ያብራራል። "
    "አንባቢዎች ከዚህ ምዕራፍ የሚጠቅሙ ሐሳቦችን እንዲያገኙ ይረዳል። "
) * 4


def test_detect_primary_language_rejects_unsupported_and_ambiguous_scripts() -> None:
    assert detect_primary_language("ሰላም " * 40).mode == LANGUAGE_AMHARIC
    assert detect_primary_language("English words here " * 15).mode == LANGUAGE_ENGLISH
    assert detect_primary_language("مرحبا بالعالم " * 30).mode is None
    assert detect_primary_language("short").mode is None
    assert detect_primary_language(("ሰላም " * 25) + ("hello " * 25)).mode is None


def test_native_amharic_jobs_save_amharic_only_without_translation(app) -> None:
    extractor = NativeAmharicExtractor()
    native_formatter = NativeAmharicFormatter()
    storage = MemoryStorage()

    def unexpected_provider_route(provider: str) -> Any:
        pytest.fail(f"unexpected provider route to {provider}")

    with app.app_context():
        job = app.pdf_job_repository.create_job(
            "native_author",
            "uploads/native/auto.pdf",
            1024,
        )
        app.pdf_job_repository.update_job(job["job_id"], status=JobStatus.QUEUED)
        storage.upload_bytes(job["pdf_b2_key"], b"%PDF-1.7\\nnative source", "application/pdf")
        processor = PdfJobProcessor(
            job_repo=app.pdf_job_repository,
            book_repo=app.book_repository,
            storage=cast(Any, storage),
            extractor=cast(Any, extractor),
            formatter=cast(Any, native_formatter),
            formatter_factory=unexpected_provider_route,
            route_auto_english_to_amharic=True,
        )

        slug = processor.process_job(job["job_id"])

        completed_job = app.pdf_job_repository.get_job(job["job_id"])
        assert completed_job["status"] == JobStatus.COMPLETED
        assert processor._translation_formatter is None
        assert native_formatter.provider == "google"
        assert native_formatter.contexts[-1] == ("amharic", "native", False)

        book = app.book_repository.get_book(slug)
        assert book is not None
        assert book["languages"] == ["am"]
        chapter = app.book_repository.get_chapter(slug, 1, language="am")
        assert chapter is not None
        assert chapter["body"] == NATIVE_AMHARIC_BODY.strip()
        assert app.book_repository.get_chapter(slug, 1, language="en") is None


def test_unsupported_language_is_rejected_with_clear_message(app) -> None:
    with app.app_context():
        job = app.pdf_job_repository.create_job(
            "unsupported_author",
            "uploads/unsupported/book.pdf",
            1024,
        )
        app.pdf_job_repository.update_job(job["job_id"], status=JobStatus.QUEUED)
        processor = PdfJobProcessor(
            job_repo=app.pdf_job_repository,
            book_repo=app.book_repository,
            storage=cast(Any, MemoryStorage()),
            extractor=cast(Any, StaticExtractor("")),
            formatter=cast(Any, NativeAmharicFormatter()),
            route_auto_english_to_amharic=True,
        )
        mode = resolve_job_mode(processor, job["job_id"], job)
        with pytest.raises(Exception, match="neither Amharic nor English"):
            resolve_language_and_prompt_context(
                processor,
                job["job_id"],
                "مرحبا بالعالم هذا كتاب باللغة العربية " * 15,
                False,
                mode,
                lambda language, sample: None,
            )
    assert "only Amharic and English" in UNSUPPORTED_LANGUAGE_ERROR


@pytest.mark.parametrize("needs_translation", [False, True])
def test_auto_english_routes_through_groq_only_when_translation_is_needed(
    app, needs_translation: bool
) -> None:
    class GeminiDetectionFormatter(EnglishFormatter):
        provider = "google"

    initial_formatter = GeminiDetectionFormatter()
    groq_formatter = EnglishFormatter()
    translation_formatter = AmharicFormatter()
    factory_calls: list[str] = []

    def formatter_factory(provider: str) -> Any:
        factory_calls.append(provider)
        return {"groq": groq_formatter, "google": translation_formatter}[provider]

    with app.app_context():
        job = app.pdf_job_repository.create_job(
            "auto_english_author",
            f"uploads/auto-english/{needs_translation}.pdf",
            1024,
        )
        app.pdf_job_repository.update_job(job["job_id"], status=JobStatus.QUEUED)
        processor = PdfJobProcessor(
            job_repo=app.pdf_job_repository,
            book_repo=app.book_repository,
            storage=cast(Any, MemoryStorage()),
            extractor=cast(Any, StaticExtractor("")),
            formatter=cast(Any, initial_formatter),
            formatter_factory=formatter_factory,
            route_auto_english_to_amharic=needs_translation,
        )
        mode = resolve_job_mode(processor, job["job_id"], job)
        detected_language, _ = resolve_language_and_prompt_context(
            processor,
            job["job_id"],
            "This English book contains enough Latin-script letters to identify its language. " * 4,
            False,
            mode,
            lambda language, sample: None,
        )

        assert detected_language == "english"
        if needs_translation:
            assert mode.bilingual is True
            assert processor._formatter is groq_formatter
            assert processor._translation_formatter is translation_formatter
            assert processor._metadata_formatter is translation_formatter
            assert factory_calls == ["groq", "google"]
            assert translation_formatter.translate_mode is True
        else:
            assert mode.bilingual is False
            assert processor._formatter is initial_formatter
            assert processor._translation_formatter is None
            assert factory_calls == []


def test_worker_entrypoint_always_starts_with_gemini_auto_detect(monkeypatch) -> None:
    from contextlib import nullcontext
    from types import SimpleNamespace

    from worker import run_job

    class JobRepository:
        def get_job(self, job_id: str) -> dict[str, Any]:
            return {
                "job_id": job_id,
                "status": JobStatus.QUEUED,
                "translate_to_amharic": False,
            }

    class FakeApp:
        def __init__(self) -> None:
            self.config = {"PDF_RUNTIME": "local"}
            self.pdf_job_repository = JobRepository()
            self.book_repository = object()
            self.storage_service = object()

        def app_context(self):
            return nullcontext()

    gemini_formatter = SimpleNamespace(provider="google", model="google-test")
    created_app = FakeApp()

    class FakeProcessor:
        def __init__(self, **kwargs: Any) -> None:
            assert kwargs["formatter"] is gemini_formatter
            assert kwargs["translation_formatter"] is None
            assert kwargs["metadata_formatter"] is gemini_formatter
            assert kwargs["toc_formatter"] is gemini_formatter
            assert kwargs["route_auto_english_to_amharic"] is True

        def process_job(self, job_id: str) -> str:
            return "test-book"

    monkeypatch.setattr(run_job, "create_app", lambda: created_app)
    monkeypatch.setattr(run_job, "create_gemini_formatter", lambda: gemini_formatter)
    monkeypatch.setattr(run_job, "PyMuPdfExtractor", lambda **kwargs: object())
    monkeypatch.setattr(run_job, "PdfJobProcessor", FakeProcessor)

    assert run_job.main(["--job-id", "test-job"]) == 0


def test_auto_detected_amharic_resume_keeps_native_mode(app) -> None:
    extractor = NativeAmharicExtractor()
    native_formatter = NativeAmharicFormatter(fail_first_structure=True)
    storage = MemoryStorage()

    def unexpected_provider_route(provider: str) -> Any:
        pytest.fail(f"unexpected provider route to {provider}")

    with app.app_context():
        job = app.pdf_job_repository.create_job(
            "native_resume_author",
            "uploads/native/resume.pdf",
            1024,
        )
        app.pdf_job_repository.update_job(job["job_id"], status=JobStatus.QUEUED)
        storage.upload_bytes(job["pdf_b2_key"], b"%PDF-1.7\\nresume source", "application/pdf")
        processor = PdfJobProcessor(
            job_repo=app.pdf_job_repository,
            book_repo=app.book_repository,
            storage=cast(Any, storage),
            extractor=cast(Any, extractor),
            formatter=cast(Any, native_formatter),
            formatter_factory=unexpected_provider_route,
            route_auto_english_to_amharic=True,
        )

        with pytest.raises(RuntimeError, match="temporary native formatter failure"):
            processor.process_job(job["job_id"])

        app.pdf_job_repository.update_job(
            job["job_id"],
            status=JobStatus.QUEUED,
            progress_percent=0,
            clear_error=True,
            allow_from_failed=True,
        )
        slug = processor.process_job(job["job_id"])

        assert app.pdf_job_repository.get_job(job["job_id"])["status"] == JobStatus.COMPLETED
        assert processor._translation_formatter is None
        assert native_formatter.provider == "google"
        assert app.book_repository.get_book(slug)["languages"] == ["am"]
        assert app.book_repository.get_chapter(slug, 1, language="am") is not None
        assert app.book_repository.get_chapter(slug, 1, language="en") is None


def test_metadata_retry_reuses_saved_toc_and_pdf_extraction(app) -> None:
    class CountingNativeExtractor(NativeAmharicExtractor):
        def __init__(self) -> None:
            super().__init__()
            self.toc_calls = 0
            self.extraction_calls = 0

        def detect_toc(self, *args: Any, **kwargs: Any) -> TocDetectionResult:
            self.toc_calls += 1
            return super().detect_toc(*args, **kwargs)

        def extract(self, *args: Any, **kwargs: Any) -> ExtractedBook:
            self.extraction_calls += 1
            return super().extract(*args, **kwargs)

    class FailFirstMetadataFormatter(NativeAmharicFormatter):
        def __init__(self) -> None:
            super().__init__()
            self.metadata_calls = 0

        def extract_metadata(self, front_matter_md: str, pdf_meta: dict[str, Any]) -> dict[str, Any]:
            self.metadata_calls += 1
            if self.metadata_calls == 1:
                raise RuntimeError("temporary Gemini metadata failure")
            return super().extract_metadata(front_matter_md, pdf_meta)

    extractor = CountingNativeExtractor()
    formatter = FailFirstMetadataFormatter()
    storage = MemoryStorage()

    with app.app_context():
        job_repo = app.pdf_job_repository
        job = job_repo.create_job(
            "native_resume_author",
            "uploads/native/metadata-retry.pdf",
            1024,
        )
        job_repo.update_job(job["job_id"], status=JobStatus.QUEUED)
        storage.upload_bytes(job["pdf_b2_key"], b"%PDF-1.7\\nmetadata retry", "application/pdf")
        processor = PdfJobProcessor(
            job_repo=job_repo,
            book_repo=app.book_repository,
            storage=cast(Any, storage),
            extractor=cast(Any, extractor),
            formatter=cast(Any, formatter),
        )

        with pytest.raises(RuntimeError, match="temporary Gemini metadata failure"):
            processor.process_job(job["job_id"])

        raw_key = processor._raw_extraction_key(job["job_id"])
        assert storage.object_exists(raw_key)
        job_repo.update_job(
            job["job_id"],
            status=JobStatus.QUEUED,
            clear_error=True,
            allow_from_failed=True,
        )
        processor.process_job(job["job_id"])

        assert extractor.toc_calls == 1
        assert extractor.extraction_calls == 1
        assert formatter.metadata_calls == 2
        assert job_repo.get_job(job["job_id"])["status"] == JobStatus.COMPLETED
        assert not storage.object_exists(raw_key)


def test_metadata_checkpoint_survives_later_toc_translation_failure(app) -> None:
    class CountingStaticExtractor(StaticExtractor):
        def __init__(self, markdown: str) -> None:
            super().__init__(markdown)
            self.toc_calls = 0
            self.extraction_calls = 0

        def detect_toc(self, *args: Any, **kwargs: Any) -> TocDetectionResult:
            self.toc_calls += 1
            return super().detect_toc(*args, **kwargs)

        def extract(self, *args: Any, **kwargs: Any) -> ExtractedBook:
            self.extraction_calls += 1
            return super().extract(*args, **kwargs)

    class FailFirstTocTranslationFormatter(EnglishFormatter):
        def __init__(self) -> None:
            super().__init__()
            self.metadata_calls = 0
            self.toc_translation_calls = 0

        def extract_metadata(self, front_matter_md: str, pdf_meta: dict[str, Any]) -> dict[str, Any]:
            self.metadata_calls += 1
            return super().extract_metadata(front_matter_md, pdf_meta)

        def translate_toc_titles(self, entries: list[TocEntry]) -> dict[int, str]:
            self.toc_translation_calls += 1
            if self.toc_translation_calls == 1:
                raise RuntimeError("temporary TOC translation failure")
            return {entry.index: f"Amharic {entry.index}" for entry in entries}

    markdown = (
        "<!-- page 1 -->\nFirst Chapter\n"
        "This English source paragraph contains enough Latin characters for reliable language detection."
    )
    extractor = CountingStaticExtractor(markdown)
    formatter = FailFirstTocTranslationFormatter()
    storage = MemoryStorage()

    with app.app_context():
        job_repo = app.pdf_job_repository
        job = job_repo.create_job(
            "metadata_checkpoint_author",
            "uploads/metadata-checkpoint/source.pdf",
            1024,
            translate_to_amharic=True,
        )
        job_repo.update_job(job["job_id"], status=JobStatus.QUEUED)
        storage.upload_bytes(job["pdf_b2_key"], b"%PDF-1.7\\nmetadata checkpoint", "application/pdf")
        processor = PdfJobProcessor(
            job_repo=job_repo,
            book_repo=app.book_repository,
            storage=cast(Any, storage),
            extractor=cast(Any, extractor),
            formatter=cast(Any, formatter),
        )

        with pytest.raises(RuntimeError, match="temporary TOC translation failure"):
            processor.process_job(job["job_id"])

        raw_key = processor._raw_extraction_key(job["job_id"])
        assert storage.object_exists(raw_key)
        job_repo.update_job(
            job["job_id"],
            status=JobStatus.QUEUED,
            clear_error=True,
            allow_from_failed=True,
        )
        processor.process_job(job["job_id"])

        assert extractor.toc_calls == 1
        assert extractor.extraction_calls == 1
        assert formatter.metadata_calls == 1
        assert formatter.toc_translation_calls == 2
        assert job_repo.get_job(job["job_id"])["status"] == JobStatus.COMPLETED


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

        assert english.calls == 1
        assert amharic.calls == 1
        failed = app.pdf_job_repository.get_job(job["job_id"])
        assert failed["status"] == JobStatus.FAILED
        pending_book = app.book_repository.get_book(failed["book_slug"])
        assert pending_book is not None
        pending_english = app.book_repository.get_chapter(
            failed["book_slug"], 1, language="en"
        )
        assert pending_english is not None
        assert app.book_repository.get_chapter(
            failed["book_slug"], 1, language="am"
        ) is None
        pending_sidebar = app.book_repository.get_chapters_sidebar(failed["book_slug"])
        assert pending_sidebar[0]["languages"] == ["en"]

        _, checkpoint_key = processor._artifact_keys(job["job_id"])
        legacy_checkpoint = json.loads(storage.objects[checkpoint_key])
        legacy_checkpoint["version"] = 2
        legacy_checkpoint["next_chapter_id"] = 1
        legacy_checkpoint["translation_accumulator"] = {}
        legacy_checkpoint["pending_source_chunk"].pop("translation_parts")
        storage.upload_bytes(
            checkpoint_key,
            json.dumps(legacy_checkpoint).encode("utf-8"),
            "application/json",
        )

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


@pytest.mark.parametrize("has_toc", [True, False], ids=["listed-in-toc", "no-toc"])
def test_back_matter_is_absent_from_ai_inputs_and_saved_artifact(app, has_toc: bool) -> None:
    appendix_sentinel = "UNIQUE_APPENDIX_BODY_SENTINEL"
    markdown = (
        "<!-- page 1 -->\n# First Chapter\n\n"
        "This final chapter body is long enough for reliable English language detection "
        "and must remain available to the chapter formatter.\n\n"
        "# Appendix A\n"
        f"{appendix_sentinel} must not reach any AI request or saved extracted artifact."
    )

    class AppendixExtractor(StaticExtractor):
        def detect_toc(
            self,
            pdf_path: Path,
            work_dir: Path,
            formatter: Any,
            language_callback=None,
            preview_progress_callback=None,
            require_english_only: bool = False,
            allow_amharic_native: bool = False,
        ) -> TocDetectionResult:
            self.english_only_required = require_english_only
            if language_callback is not None:
                language_callback("english", "opening_pages")
            if not has_toc:
                return TocDetectionResult(
                    entries=(),
                    all_entries=(),
                    source="none",
                    page_offset=None,
                )
            chapter = TocEntry(index=1, label="Chapter 1", title="First Chapter", page_hint=1)
            appendix = TocEntry(index=2, label="", title="Appendix A", page_hint=1)
            active, all_entries = apply_skip_filter((chapter, appendix))
            return TocDetectionResult(
                entries=active,
                all_entries=all_entries,
                source="bookmarks",
                page_offset=None,
            )

    class ArtifactCapturingStorage(MemoryStorage):
        def __init__(self) -> None:
            super().__init__()
            self.artifact_uploads: dict[str, bytes] = {}

        def upload_bytes(self, object_key: str, data: bytes, content_type: str) -> None:
            super().upload_bytes(object_key, data, content_type)
            if object_key.endswith("/extraction.zip"):
                self.artifact_uploads[object_key] = data

    extractor = AppendixExtractor(markdown)
    english = EnglishFormatter()
    storage = ArtifactCapturingStorage()

    with app.app_context():
        job = app.pdf_job_repository.create_job(
            "backmatter_author", "uploads/backmatter/source.pdf", 1024
        )
        app.pdf_job_repository.update_job(job["job_id"], status=JobStatus.QUEUED)
        storage.upload_bytes(job["pdf_b2_key"], b"%PDF-1.7\\nbackmatter source", "application/pdf")
        processor = PdfJobProcessor(
            job_repo=app.pdf_job_repository,
            book_repo=app.book_repository,
            storage=cast(Any, storage),
            extractor=cast(Any, extractor),
            formatter=cast(Any, english),
        )

        processor.process_job(job["job_id"])

        assert len(english.metadata_inputs) == 1
        assert len(english.chunk_inputs) == 1
        for formatter_input in (*english.metadata_inputs, *english.chunk_inputs):
            assert appendix_sentinel not in formatter_input
            assert "Appendix A" not in formatter_input
            assert "This final chapter body is long enough" in formatter_input

        artifact_key, _ = processor._artifact_keys(job["job_id"])
        with zipfile.ZipFile(io.BytesIO(storage.artifact_uploads[artifact_key])) as artifact:
            cleaned_markdown = artifact.read("cleaned_markdown.md").decode("utf-8")
        assert appendix_sentinel not in cleaned_markdown
        assert "Appendix A" not in cleaned_markdown
        assert "This final chapter body is long enough" in cleaned_markdown


def test_provider_clients_share_the_default_request_timeout() -> None:
    gemini = GeminiConfig.from_env({"GEMINI_API_KEY": "test-gemini-key"})
    groq = GroqConfig.from_env({"GROQ_API_KEY": "test-groq-key"})

    assert gemini.timeout_seconds == DEFAULT_API_TIMEOUT_SECONDS
    assert groq.timeout_seconds == DEFAULT_API_TIMEOUT_SECONDS
    assert groq.max_retry_window_seconds == DEFAULT_MAX_RETRY_WINDOW_SECONDS
    assert groq.tpm_limit == 8000
    assert groq.tpm_safety_margin == 512
    configured = GroqConfig.from_env(
        {
            "GROQ_API_KEY": "test-groq-key",
            "GROQ_MAX_RETRY_WINDOW_SECONDS": "90",
            "GROQ_TPM_LIMIT": "6000",
            "GROQ_TPM_SAFETY_MARGIN": "400",
        }
    )
    assert configured.max_retry_window_seconds == 90
    assert configured.tpm_limit == 6000
    assert configured.tpm_safety_margin == 400
    with pytest.raises(GroqConfigError, match="GROQ_MAX_RETRY_WINDOW_SECONDS"):
        GroqConfig.from_env(
            {
                "GROQ_API_KEY": "test-groq-key",
                "GROQ_MAX_RETRY_WINDOW_SECONDS": "0",
            }
        )
    with pytest.raises(GroqConfigError, match="GROQ_TPM_LIMIT"):
        GroqConfig.from_env(
            {"GROQ_API_KEY": "test-groq-key", "GROQ_TPM_LIMIT": "256"}
        )
    with pytest.raises(GroqConfigError, match="GROQ_TIMEOUT_SECONDS"):
        GroqConfig.from_env(
            {"GROQ_API_KEY": "test-groq-key", "GROQ_TIMEOUT_SECONDS": "not-a-number"}
        )


def test_groq_request_token_budget_uses_default_and_structured_completion_caps(monkeypatch) -> None:
    formatter = GroqFormatter(
        config=GroqConfig(
            api_keys=("test-groq-key",),
            api_key_names=("GROQ_API_KEY",),
            tpm_limit=5000,
            tpm_safety_margin=256,
        )
    )
    calls: list[dict[str, Any]] = []

    def capture_request(_api_key: str, prompt: str, **kwargs: Any) -> str:
        calls.append({"prompt": prompt, **kwargs})
        return "{}"

    monkeypatch.setattr(formatter, "_call_api", capture_request)
    assert estimate_prompt_tokens("English words") > 0
    assert estimate_prompt_tokens("ሰላም") > estimate_prompt_tokens("hello")
    formatter.generate_text("Generic request", request_label="generic")
    formatter.generate_text("English chunk", request_label="structured_chunk=1/1")
    assert calls[0]["max_completion_tokens"] == 2048
    assert calls[1]["max_completion_tokens"] == 4096
    assert all(
        estimate_prompt_tokens(call["prompt"]) + call["max_completion_tokens"] + 256 <= 5000
        for call in calls
    )


def test_groq_retry_after_waits_for_the_full_provider_delay(monkeypatch) -> None:
    class FakeClock:
        def __init__(self) -> None:
            self.now = 0.0
            self.sleeps: list[float] = []

        def __call__(self) -> float:
            return self.now

        def sleep(self, seconds: float) -> None:
            self.sleeps.append(seconds)
            self.now += seconds

    clock = FakeClock()
    formatter = GroqFormatter(
        config=GroqConfig(
            api_keys=("test-groq-key",),
            api_key_names=("GROQ_API_KEY",),
            max_retry_window_seconds=100,
        ),
        sleep_fn=clock.sleep,
        backoff_seconds=(1,),
        clock_fn=clock,
    )
    calls = 0

    def rate_limit_once(*_args: Any, **_kwargs: Any) -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise GroqRateLimitError(
                "temporary token exhaustion",
                {"http_status": 429, "retry_after": "75"},
            )
        return "ok"

    monkeypatch.setattr(formatter, "_call_api", rate_limit_once)
    assert formatter.generate_text("small prompt") == "ok"
    assert calls == 2
    assert clock.sleeps == [75.0]
    assert _retry_after_seconds({"retry_after": "2s"}) == 2.0
    assert _retry_after_seconds({"retry_after": "Thu, 01 Jan 1970 00:00:00 GMT"}) == 0.0


def test_groq_retry_window_caps_attempt_time_and_total_retry_time(monkeypatch) -> None:
    class FakeClock:
        def __init__(self) -> None:
            self.now = 0.0

        def __call__(self) -> float:
            return self.now

        def sleep(self, seconds: float) -> None:
            self.now += seconds

    clock = FakeClock()
    formatter = GroqFormatter(
        config=GroqConfig(
            api_keys=("test-groq-key",),
            api_key_names=("GROQ_API_KEY",),
            timeout_seconds=120,
            max_retry_window_seconds=5,
        ),
        sleep_fn=clock.sleep,
        backoff_seconds=(2,),
        clock_fn=clock,
    )
    request_timeouts: list[float] = []
    calls = 0

    def fail_request(api_key: str, prompt: str, **kwargs: Any) -> str:
        nonlocal calls
        calls += 1
        timeout_seconds = float(kwargs["timeout_seconds"])
        request_timeouts.append(timeout_seconds)
        clock.now += 1 if calls == 1 else timeout_seconds
        raise GroqRateLimitError("Groq API request timed out.")

    monkeypatch.setattr(formatter, "_call_api", fail_request)

    with pytest.raises(GroqRetryWindowExceededError, match="retry window of 5 seconds"):
        formatter.generate_text("test prompt", request_label="test_retry_window")

    assert request_timeouts == [5.0, 2.0]
    assert clock.now == 5.0


def test_groq_http_400s_are_classified_for_recovery_without_mislabeling_keys() -> None:
    class FakeStatusError(Exception):
        def __init__(self, body: str, status_code: int = 400) -> None:
            super().__init__("bad request")
            self.status_code = status_code
            self.response = SimpleNamespace(text=body, headers={})

    class FakeRateLimitError(FakeStatusError):
        pass

    class FakeAuthenticationError(Exception):
        pass

    class FakePermissionDeniedError(Exception):
        pass

    class FakeAPITimeoutError(Exception):
        pass

    class FakeAPIConnectionError(Exception):
        pass

    class FakeSDK:
        RateLimitError = FakeRateLimitError
        AuthenticationError = FakeAuthenticationError
        PermissionDeniedError = FakePermissionDeniedError
        APITimeoutError = FakeAPITimeoutError
        APIConnectionError = FakeAPIConnectionError
        APIStatusError = FakeStatusError

    def failing_formatter(
        body: str,
        status_code: int = 400,
        *,
        rate_limit: bool = False,
    ) -> GroqFormatter:
        formatter = GroqFormatter(
            config=GroqConfig(
                api_keys=("test-groq-key",),
                api_key_names=("GROQ_API_KEY",),
            )
        )

        def fail_create(**_kwargs: Any) -> None:
            error_type = FakeRateLimitError if rate_limit else FakeStatusError
            raise error_type(body, status_code)

        fake_client = SimpleNamespace(
            with_options=lambda **_kwargs: SimpleNamespace(
                chat=SimpleNamespace(
                    completions=SimpleNamespace(
                        with_raw_response=SimpleNamespace(create=fail_create)
                    )
                )
            )
        )
        formatter._groq_sdk = cast(Any, FakeSDK)
        formatter._client = cast(Any, fake_client)
        return formatter

    structured = failing_formatter(
        json.dumps(
            {
                "error": {
                    "code": "json_validate_failed",
                    "message": "Generated JSON did not match the schema",
                    "failed_generation": "private generated text",
                }
            }
        )
    )
    with pytest.raises(GroqStructuredOutputError) as structured_error:
        structured._call_api(
            "test-groq-key", "prompt", "structured_chunk=1", 1, 1, None, 30
        )
    assert isinstance(structured_error.value, FormatterRecoverableRequestError)
    assert structured_error.value.provider_code == "json_validate_failed"
    assert structured_error.value.diagnostics["failed_generation_chars"] == len(
        "private generated text"
    )
    assert "private generated text" not in str(structured_error.value)

    other_bad_request = failing_formatter(
        '{"error":{"code":"invalid_request_error","message":"Unsupported request option"}}'
    )
    with pytest.raises(GroqRecoverableBadRequestError) as request_error:
        other_bad_request._call_api(
            "test-groq-key", "prompt", "metadata", 1, 1, None, 30
        )
    assert request_error.value.http_status == 400
    assert request_error.value.provider_code == "invalid_request_error"

    invalid_key = failing_formatter(
        '{"error":{"code":"invalid_api_key","message":"Invalid API key"}}'
    )
    with pytest.raises(GroqKeyRejectedError):
        invalid_key._call_api(
            "test-groq-key", "prompt", "metadata", 1, 1, None, 30
        )

    request_too_large = failing_formatter(
        json.dumps({
            "error": {
                "code": "rate_limit_exceeded",
                "message": "Requested 8322 tokens, limit 8000 tokens; reduce the request.",
            }
        }),
        status_code=429,
        rate_limit=True,
    )
    with pytest.raises(GroqRequestTooLargeError) as size_error:
        request_too_large._call_api(
            "test-groq-key", "prompt", "metadata", 1, 1, None, 30
        )
    assert isinstance(size_error.value, FormatterRequestTooLargeError)
    assert size_error.value.diagnostics["provider_code"] == "rate_limit_exceeded"

    temporary_tpm_exhaustion = failing_formatter(
        json.dumps({
            "error": {
                "code": "rate_limit_exceeded",
                "message": "Requested 3000 tokens, limit 8000 tokens; retry shortly.",
            }
        }),
        status_code=413,
    )
    with pytest.raises(GroqRateLimitError, match="temporarily exhausted"):
        temporary_tpm_exhaustion._call_api(
            "test-groq-key", "prompt", "metadata", 1, 1, None, 30
        )


def test_structured_400_retries_bisects_and_retains_source_for_bilingual_review() -> None:
    source_parts = [
        f"Retention sentence number {index} includes unique source content for review."
        for index in range(20)
    ]
    chunk_md = "<!-- page 1 -->\n\n".join(source_parts)

    class AlwaysBadRequestFormatter:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        def process_structured_chunk(self, **kwargs: Any) -> dict[str, Any]:
            self.calls.append(kwargs)
            raise GroqStructuredOutputError(
                "Groq API returned a recoverable HTTP 400: code=json_validate_failed"
            )

    formatter = AlwaysBadRequestFormatter()
    processor = SimpleNamespace(
        _formatter=formatter,
        _job_repo=SimpleNamespace(add_event=lambda *_args, **_kwargs: None),
    )
    accumulator = ChapterContinuationAccumulator([TocEntry(1, "1", "First Chapter", 1)])
    closed, _tail, _indices = _process_chunk_with_recovery(
        processor=processor,
        job_id="job-400",
        accumulator=accumulator,
        chunk_md=chunk_md,
        chunk_index=0,
        total_chunks=1,
        is_scanned=False,
        text_only_scanned_pdf=True,
        is_final_chunk=True,
        previous_tail="",
        formatter=formatter,
    )

    assert len(formatter.calls) > 2
    assert formatter.calls[1]["request_attempt"] == 2
    assert len(closed) == 1
    assert all(part in closed[0].markdown for part in source_parts)
    assert "Raw source text was retained" in closed[0].review_note


def test_bilingual_translation_400_retries_and_keeps_english_source_for_review() -> None:
    part = ChapterPart(
        job_id="translation-400",
        chapter_id=1,
        source_chapter_index=1,
        part_index=1,
        part_count=1,
        title_en="Chapter One",
        source_markdown="Original English source remains available.",
        source_hash=calculate_source_hash(
            source_chapter_index=1,
            part_index=1,
            source_markdown="Original English source remains available.",
        ),
        start_page=1,
        end_page=1,
    )

    class AlwaysBadRequestTranslationFormatter:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        def translate_chapter_part(self, chapter_part: ChapterPart, **kwargs: Any) -> dict[str, str]:
            self.calls.append(kwargs)
            raise GroqStructuredOutputError(
                "Groq API returned a recoverable HTTP 400: code=json_validate_failed"
            )

    source_row = {
        "title": "Chapter One",
        "body": part.source_markdown,
        "review_note": "",
    }
    writes: list[list[dict[str, Any]]] = []

    class FakeBookRepository:
        def get_chapter(self, _slug: str, _chapter_id: int, language: str) -> dict[str, str] | None:
            return source_row if language == "en" else None

        def upsert_appended_chapters(self, _slug: str, rows: list[dict[str, Any]]) -> None:
            writes.append(rows)
            source_row["review_note"] = rows[0]["review_note"]

    formatter = AlwaysBadRequestTranslationFormatter()
    processor = SimpleNamespace(
        _translation_formatter=formatter,
        _ensure_not_cancelled=lambda _job_id: None,
        _book_repo=FakeBookRepository(),
    )
    with pytest.raises(GroqStructuredOutputError):
        _translate_chapter_part_with_retry(processor, "translation-400", part)

    _mark_translation_source_for_review(processor, "book", part)

    assert len(formatter.calls) == 2
    assert formatter.calls[1]["request_attempt"] == 2
    assert len(writes) == 1
    assert writes[0][0]["body_markdown"] == part.source_markdown
    assert "Amharic translation could not be generated" in source_row["review_note"]


def test_bilingual_segment_alignment_ignores_blank_chapter_content() -> None:
    source = [
        ValidatedSegment(1, "", "", "English content."),
        ValidatedSegment(2, "", "", "   "),
    ]
    translated = [
        ValidatedSegment(1, "", "", "የእንግሊዝኛ ይዘት።"),
        ValidatedSegment(2, "", "", "የሁለተኛ ምዕራፍ ይዘት።"),
    ]
    source_indices = _structured_segment_indices(source)

    assert source_indices == [1]
    with pytest.raises(ChunkValidationError, match="do not match"):
        _validate_segment_alignment(_structured_segment_indices(translated), source_indices)


def test_bilingual_processor_requires_groq_source_and_gemini_translation(app) -> None:
    class GeminiSourceFormatter(EnglishFormatter):
        provider = "google"

    with app.app_context():
        with pytest.raises(ValueError, match="Groq to structure.*Gemini to translate"):
            PdfJobProcessor(
                job_repo=app.pdf_job_repository,
                book_repo=app.book_repository,
                storage=cast(Any, MemoryStorage()),
                extractor=cast(Any, StaticExtractor("")),
                formatter=cast(Any, GeminiSourceFormatter()),
                translation_formatter=cast(Any, AmharicFormatter()),
            )


def test_oversized_bilingual_chapter_parts_are_split_from_english_source(app) -> None:
    body = " ".join(
        (letter * 2100) + "."
        for letter in ("A", "B", "C", "D", "E", "F", "G", "H")
    )
    chapter = ClosedChapter(
        title="Long Chapter",
        start_page=1,
        end_page=3,
        markdown=body,
        chapter_index=1,
    )
    with app.app_context():
        processor = PdfJobProcessor(
            job_repo=app.pdf_job_repository,
            book_repo=app.book_repository,
            storage=cast(Any, MemoryStorage()),
            extractor=cast(Any, StaticExtractor("")),
            formatter=cast(Any, EnglishFormatter()),
            translation_formatter=cast(Any, AmharicFormatter()),
        )
        parts, next_chapter_id = processor._build_bilingual_translation_parts(
            job_id="split-job",
            slug="split-book",
            chapters=[chapter],
            filename_map={},
            start_chapter_id=1,
        )

    assert len(parts) == 3
    assert next_chapter_id == 4
    assert [part.part_index for part in parts] == [1, 2, 3]
    assert [part.chapter_id for part in parts] == [1, 2, 3]
    assert [part.title_en for part in parts] == [
        "Long Chapter - Part 1",
        "Long Chapter - Part 2",
        "Long Chapter - Part 3",
    ]
    assert all(part.part_count == 3 and part.source_markdown for part in parts)


def test_translation_validator_rejects_a_different_canonical_part() -> None:
    source_markdown = "English source chapter content."
    source_hash = calculate_source_hash(
        source_chapter_index=1,
        part_index=1,
        source_markdown=source_markdown,
    )
    part = ChapterPart(
        job_id="job-1",
        chapter_id=1,
        source_chapter_index=1,
        part_index=1,
        part_count=1,
        title_en="First Chapter",
        source_markdown=source_markdown,
        source_hash=source_hash,
        start_page=1,
        end_page=1,
    )

    assert validate_translation_response(
        {
            "title_am": "የመጀመሪያ ምዕራፍ",
            "translation": "የአማርኛ ይዘት።",
        },
    ) == ("የመጀመሪያ ምዕራፍ", "የአማርኛ ይዘት።")
    with pytest.raises(FormatterAlignmentError, match="empty Amharic chapter title"):
        validate_translation_response(
            {
                "title_am": "   ",
                "translation": "የአማርኛ ይዘት።",
            },
        )
    with pytest.raises(FormatterAlignmentError, match="empty Amharic text"):
        validate_translation_response(
            {
                "title_am": "የመጀመሪያ ምዕራፍ",
                "translation": "   ",
            },
        )


def test_parse_translated_chapter_part_plain_text_and_failures() -> None:
    from worker.formatters.segment_markers import (
        TITLE_AM_CLOSE,
        TITLE_AM_OPEN,
        parse_translated_chapter_part,
    )

    parsed = parse_translated_chapter_part(
        f"{TITLE_AM_OPEN}የመጀመሪያ ምዕራፍ{TITLE_AM_CLOSE}\n"
        "የመጀመሪያው አንቀጽ \"ጥቅስ\" እና\n\n| አምድ | እሴት |\n|---|---|\n| ሀ | 1 |",
        error_cls=FormatterAlignmentError,
        provider_name="Gemini",
    )
    assert parsed["title_am"] == "የመጀመሪያ ምዕራፍ"
    assert '"ጥቅስ"' in parsed["translation"]
    assert "| ሀ | 1 |" in parsed["translation"]

    with pytest.raises(FormatterAlignmentError, match="missing the"):
        parse_translated_chapter_part(
            "ያለ ርዕስ መለያ የተመለሰ ጽሑፍ።",
            error_cls=FormatterAlignmentError,
            provider_name="Gemini",
        )
    with pytest.raises(FormatterAlignmentError, match="empty Amharic chapter title"):
        parse_translated_chapter_part(
            f"{TITLE_AM_OPEN}   {TITLE_AM_CLOSE}\nይዘት አለ።",
            error_cls=FormatterAlignmentError,
            provider_name="Gemini",
        )
    with pytest.raises(FormatterAlignmentError, match="empty Amharic text"):
        parse_translated_chapter_part(
            f"{TITLE_AM_OPEN}ርዕስ{TITLE_AM_CLOSE}\n   ",
            error_cls=FormatterAlignmentError,
            provider_name="Gemini",
        )


def test_translation_bisects_on_max_tokens_instead_of_retrying_same_part() -> None:
    from worker.formatters.formatter_errors import FormatterTruncatedResponseError
    from worker.prompts import structured_chunk_messages

    paragraphs = [
        f"Paragraph {idx} explains the pharmacy locator system design in enough detail to split cleanly."
        for idx in range(1, 13)
    ]
    source_markdown = "\n\n".join(paragraphs)
    part = ChapterPart(
        job_id="bisect-job",
        chapter_id=1,
        source_chapter_index=1,
        part_index=1,
        part_count=1,
        title_en="Abstract",
        source_markdown=source_markdown,
        source_hash=calculate_source_hash(
            source_chapter_index=1,
            part_index=1,
            source_markdown=source_markdown,
        ),
        start_page=1,
        end_page=4,
    )

    class TruncateOnceOversizedFormatter:
        def __init__(self) -> None:
            self.seen_lengths: list[int] = []

        def translate_chapter_part(self, chapter_part: ChapterPart, **kwargs: Any) -> dict[str, str]:
            length = len(chapter_part.source_markdown)
            self.seen_lengths.append(length)
            if length > 700:
                raise FormatterTruncatedResponseError("MAX_TOKENS")
            return {
                "title_am": "ማጠቃለያ",
                "translation": f"የተተረጎመ ({length})።",
            }

    events: list[tuple[Any, ...]] = []

    class RecordingJobRepo:
        def add_event(self, *args: Any) -> None:
            events.append(args)

    formatter = TruncateOnceOversizedFormatter()
    processor = SimpleNamespace(
        _translation_formatter=formatter,
        _ensure_not_cancelled=lambda _job_id: None,
        _job_repo=RecordingJobRepo(),
    )

    title_am, translated_body = _translate_chapter_part_with_retry(
        processor, "bisect-job", part
    )
    assert title_am == "ማጠቃለያ"
    assert len(formatter.seen_lengths) == 3
    assert formatter.seen_lengths[0] == len(source_markdown)
    assert all(size < len(source_markdown) for size in formatter.seen_lengths[1:])
    assert translated_body.count("የተተረጎመ") == 2
    assert any(event[1] == "translation_part_bisected" for event in events)

    tiny_part = ChapterPart(
        job_id="bisect-job",
        chapter_id=2,
        source_chapter_index=2,
        part_index=1,
        part_count=1,
        title_en="Short",
        source_markdown="Too short to bisect.",
        source_hash=calculate_source_hash(
            source_chapter_index=2,
            part_index=1,
            source_markdown="Too short to bisect.",
        ),
        start_page=1,
        end_page=1,
    )
    tiny_processor = SimpleNamespace(
        _translation_formatter=SimpleNamespace(
            translate_chapter_part=lambda *_a, **_k: (_ for _ in ()).throw(
                FormatterTruncatedResponseError("MAX_TOKENS")
            )
        ),
        _ensure_not_cancelled=lambda _job_id: None,
        _job_repo=RecordingJobRepo(),
    )
    with pytest.raises(FormatterTruncatedResponseError):
        _translate_chapter_part_with_retry(tiny_processor, "bisect-job", tiny_part)

    sys_msg, _user_msg = structured_chunk_messages(
        chunk_md="1.1 Background of the Organization",
        open_index=1,
        window_entries=[TocEntry(index=2, label="1.1", title="Background", page_hint=5)],
        chunk_index=0,
        total_chunks=1,
        language_mode="english",
        source_mode="native",
        marker_delimited=True,
    )
    assert "decimal-numbered headings such as 1.1, 1.2" in sys_msg
    assert "Do NOT skip or merge a listed entry" in sys_msg


def test_bilingual_chunk_rejects_different_chapter_identities() -> None:
    with pytest.raises(ChunkValidationError, match="do not match"):
        _validate_segment_alignment([1, 3], [1, 2])



def test_legacy_bilingual_checkpoint_version_is_still_loadable(app) -> None:
    storage = MemoryStorage()
    checkpoint = {
        "version": 2,
        "job_id": "legacy-job",
        "source_sha256": "a" * 64,
        "artifact_key": "artifact",
        "next_chunk_index": 0,
        "total_chunks": 1,
        "next_chapter_id": 1,
        "previous_tail": "",
        "accumulator": {},
        "translation_accumulator": {},
        "pending_source_chunk": None,
    }
    storage.upload_bytes(
        "legacy-checkpoint",
        json.dumps(checkpoint).encode("utf-8"),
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

    assert processor._load_checkpoint(
        "legacy-checkpoint", "legacy-job", None, bilingual=True
    )["version"] == 2


def test_job_status_marks_english_only_chapters_translation_pending(app, client) -> None:
    with app.app_context():
        app.user_service.create_user("pending_author", "pass")
        app.book_repository.create_book(
            slug="pending-translation-book",
            owner_username="pending_author",
            title_en="Pending Book",
            title_am="የጥበቃ መጽሐፍ",
            languages=["en", "am"],
        )
        app.book_repository.upsert_appended_chapters(
            "pending-translation-book",
            [
                {
                    "id": 1,
                    "language": "en",
                    "title": "First Chapter",
                    "body_markdown": "English chapter content.",
                }
            ],
        )
        job = app.pdf_job_repository.create_job(
            "pending_author", "uploads/pending/source.pdf", 1024
        )
        app.pdf_job_repository.update_job(
            job["job_id"],
            status=JobStatus.FAILED,
            book_slug="pending-translation-book",
        )

    login = client.post(
        "/api/auth/login", json={"username": "pending_author", "password": "pass"}
    )
    assert login.status_code == 200
    response = client.get(f"/api/jobs/{job['job_id']}")

    assert response.status_code == 200
    chapter = response.get_json()["ready_chapter_list"][0]
    assert chapter["languages"] == ["en"]
    assert chapter["translation_pending"] is True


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
