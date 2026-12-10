from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import pytest

from app.services.pdf_jobs import JobStatus, PdfJobError
from worker.chapter_accumulator import ChunkValidationError, ClosedChapter
from worker.chapter_contract import ChapterPart, calculate_source_hash
from worker.chapter_validation import validate_translation_response
from worker.formatter_errors import FormatterAlignmentError
from worker.formatter_settings import DEFAULT_API_TIMEOUT_SECONDS
from worker.gemini_client import GeminiConfig
from worker.groq_client import (
    DEFAULT_MAX_RETRY_WINDOW_SECONDS,
    GroqConfig,
    GroqConfigError,
    GroqFormatter,
    GroqRateLimitError,
    GroqRetryWindowExceededError,
)
from worker.pdf_pipeline import ExtractedBook, PdfExtractor, PdfJobProcessor
from worker.pdf_job_resume import _structured_segment_indices, _validate_segment_alignment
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
            "part_id": part.part_id,
            "source_hash": part.source_hash,
            "title_am": "የመጀመሪያ ምዕራፍ",
            "translation": "የአማርኛ የምዕራፍ ይዘት በቂ ቃላት ያሉት ነው።",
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


def test_provider_clients_share_the_default_request_timeout() -> None:
    gemini = GeminiConfig.from_env({"GEMINI_API_KEY": "test-gemini-key"})
    groq = GroqConfig.from_env({"GROQ_API_KEY": "test-groq-key"})

    assert gemini.timeout_seconds == DEFAULT_API_TIMEOUT_SECONDS
    assert groq.timeout_seconds == DEFAULT_API_TIMEOUT_SECONDS
    assert groq.max_retry_window_seconds == DEFAULT_MAX_RETRY_WINDOW_SECONDS
    configured = GroqConfig.from_env(
        {
            "GROQ_API_KEY": "test-groq-key",
            "GROQ_MAX_RETRY_WINDOW_SECONDS": "90",
        }
    )
    assert configured.max_retry_window_seconds == 90
    with pytest.raises(GroqConfigError, match="GROQ_MAX_RETRY_WINDOW_SECONDS"):
        GroqConfig.from_env(
            {
                "GROQ_API_KEY": "test-groq-key",
                "GROQ_MAX_RETRY_WINDOW_SECONDS": "0",
            }
        )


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
        for letter in ("A", "B", "C")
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
        part,
        {
            "part_id": part.part_id,
            "source_hash": part.source_hash,
            "title_am": "የመጀመሪያ ምዕራፍ",
            "translation": "የአማርኛ ይዘት።",
        },
    ) == ("የመጀመሪያ ምዕራፍ", "የአማርኛ ይዘት።")
    with pytest.raises(FormatterAlignmentError, match="part ID"):
        validate_translation_response(
            part,
            {
                "part_id": "another-part",
                "source_hash": part.source_hash,
                "title_am": "የመጀመሪያ ምዕራፍ",
                "translation": "የአማርኛ ይዘት።",
            },
        )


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
