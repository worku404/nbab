import io
import json
from pathlib import Path
from urllib.error import HTTPError
import pytest

from app import create_app
from app.services.book_repository import BookStatus
from app.services.pdf_jobs import JobStatus
from app.services.storage import B2S3Config, B2StorageService
from worker.chapter_builder import ChapterBuilder
from worker.gemini_client import (
    DEFAULT_GEMINI_MODEL,
    GeminiConfig,
    GeminiConfigError,
    GeminiError,
    GeminiFormatter,
)
from worker.pdf_pipeline import (
    ExtractedBook,
    ExtractedImage,
    PdfExtractionError,
    PdfExtractor,
    PdfJobProcessor,
)


class FakeS3Client:
    def __init__(self):
        self.objects: dict[str, tuple[bytes, str]] = {}

    def put_object(self, Bucket, Key, Body, ContentType):
        self.objects[Key] = (Body, ContentType)

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise KeyError(Key)
        return {"Body": io.BytesIO(self.objects[Key][0])}

    def delete_object(self, Bucket, Key):
        self.objects.pop(Key, None)


class FakeExtractor(PdfExtractor):
    def __init__(self, result: ExtractedBook | Exception):
        self._result = result

    def extract(self, pdf_path: Path, work_dir: Path) -> ExtractedBook:
        if isinstance(self._result, Exception):
            raise self._result
        return self._result


def test_gemini_config_defaults_and_fails_fast():
    with pytest.raises(GeminiConfigError, match="GEMINI_API_KEY"):
        GeminiConfig.from_env({})

    cfg = GeminiConfig.from_env(
        {
            "GEMINI_API_KEY": "k1",
            "API2_KEY": "k2",
            "API3_KEY": "k1",  # duplicate ignored
        }
    )
    assert cfg.model == DEFAULT_GEMINI_MODEL == "gemini-3.1-flash-lite"
    assert cfg.api_keys == ("k1", "k2")


def test_gemini_formatter_rotates_keys_on_429_and_fails_loudly():
    calls: list[tuple[str, int]] = []

    class FakeResp:
        def __init__(self, text: str):
            self._payload = json.dumps(
                {"candidates": [{"content": {"parts": [{"text": text}]}}]}
            ).encode("utf-8")

        def read(self):
            return self._payload

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(req, timeout):
        calls.append((req.full_url, timeout))
        if "key=k1" in req.full_url:
            raise HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(b""))
        return FakeResp("Cleaned text")

    cfg = GeminiConfig(api_keys=("k1", "k2"), model="gemini-3.1-flash-lite")
    sleeps: list[float] = []
    formatter = GeminiFormatter(
        config=cfg,
        urlopen_fn=fake_urlopen,
        sleep_fn=sleeps.append,
        backoff_seconds=(2.0, 4.0),
    )

    result = formatter.generate_text("Clean this")
    assert result == "Cleaned text"
    assert len(calls) == 2
    assert all(timeout == 45 for _, timeout in calls)
    assert "gemini-3.1-flash-lite:generateContent" in calls[0][0]

    def always_429(req, timeout):
        raise HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(b""))

    fail_sleeps: list[float] = []
    failing = GeminiFormatter(
        config=cfg,
        urlopen_fn=always_429,
        sleep_fn=fail_sleeps.append,
        backoff_seconds=(2.0, 4.0),
    )
    with pytest.raises(GeminiError, match="rate-limited"):
        failing.generate_text("Clean this")
    assert fail_sleeps == [2.0, 4.0]


def test_gemini_metadata_validation():
    def bad_json_urlopen(req, timeout):
        class R:
            def read(self):
                return json.dumps(
                    {"candidates": [{"content": {"parts": [{"text": "not json"}]}}]}
                ).encode("utf-8")

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        return R()

    cfg = GeminiConfig(api_keys=("k1",))
    formatter = GeminiFormatter(config=cfg, urlopen_fn=bad_json_urlopen)
    with pytest.raises(GeminiError, match="invalid metadata JSON"):
        formatter.extract_toc_and_metadata("front matter", {})


def test_chapter_builder_rewrites_assets_and_splits_chapters():
    md = (
        "## First Topic\n\n"
        "Paragraph one.\n\n"
        "![Diagram](images/fig1.png)\n\n"
        "![Hallucinated](image_path.jpg)\n\n"
        "## Second Topic\n\n"
        "Paragraph two with more details."
    )
    rewritten = ChapterBuilder.rewrite_asset_urls(
        md,
        slug="sample-book",
        filename_map={"fig1.png": "fig1.webp"},
    )
    assert "![Diagram](/api/books/sample-book/assets/fig1.webp)" in rewritten
    assert "image_path.jpg" not in rewritten

    chapters = ChapterBuilder.split_into_chapters(rewritten, primary_language="en")
    assert len(chapters) == 2
    assert chapters[0].title == "First Topic"
    assert chapters[1].title == "Second Topic"
    assert chapters[0].read_time_seconds >= 30

    # Fallback split when no ## headings exist
    long_plain = "\n\n".join(["word " * 800] * 3)
    fallback = ChapterBuilder.split_into_chapters(long_plain, primary_language="en", chapter_label="Topic")
    assert len(fallback) == 2
    assert fallback[0].title == "Topic 1"


def test_pdf_job_processor_end_to_end_and_failure_paths(tmp_path, monkeypatch):
    monkeypatch.delenv("NEON_DB", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "DATABASE_PATH": str(tmp_path / "worker.db"),
        }
    )
    fake_s3 = FakeS3Client()
    storage = B2StorageService(
        config=B2S3Config(
            bucket="bucket",
            endpoint_url="https://s3.us-east-005.backblazeb2.com",
            region="us-east-005",
            access_key_id="k",
            secret_access_key="s",
        ),
        client_factory=lambda _cfg: fake_s3,
    )

    def fake_gemini_urlopen(req, timeout):
        payload = json.loads(req.data.decode("utf-8"))
        prompt = payload["contents"][0]["parts"][0]["text"]
        if "Return ONLY valid JSON" in prompt:
            text = json.dumps(
                {
                    "title_en": "Power Notes",
                    "title_am": "የኃይል ማስታወሻ",
                    "author_en": "Author A",
                    "author_am": "ደራሲ ሀ",
                    "description_en": "Summary.",
                    "description_am": "ማጠቃለያ።",
                    "languages": ["am"],
                    "chapter_label_en": "Chapter",
                    "chapter_label_am": "ምዕራፍ",
                    "toc_titles": ["Chapter One"],
                }
            )
        else:
            text = "## Chapter One\n\nCleaned body.\n\n![fig p1](images/fig1.png)"

        class R:
            def read(self):
                return json.dumps(
                    {"candidates": [{"content": {"parts": [{"text": text}]}}]}
                ).encode("utf-8")

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        return R()

    formatter = GeminiFormatter(
        config=GeminiConfig(api_keys=("k1", "k2")),
        urlopen_fn=fake_gemini_urlopen,
    )

    with app.app_context():
        job_repo = app.pdf_job_repository
        book_repo = app.book_repository

        # 1. Success path
        job = job_repo.create_job("alice", "uploads/alice/good.pdf", 4096)
        fake_s3.objects["uploads/alice/good.pdf"] = (b"%PDF-1.4\n...", "application/pdf")

        extracted = ExtractedBook(
            page_count=12,
            is_scanned=False,
            raw_markdown="<!-- page 1 -->\nRaw text\n\n![fig p1](images/fig1.png)",
            pdf_meta={"title": "Power Notes"},
            cover_webp=b"RIFFWEBPCOVER",
            images=(ExtractedImage(filename="fig1.webp", data=b"RIFFWEBPFIG"),),
            filename_map={"fig1.png": "fig1.webp"},
        )
        processor = PdfJobProcessor(
            job_repo=job_repo,
            book_repo=book_repo,
            storage=storage,
            extractor=FakeExtractor(extracted),
            formatter=formatter,
        )

        slug = processor.process_job(job["job_id"])
        assert slug == "power-notes"

        completed_job = job_repo.get_job(job["job_id"])
        assert completed_job["status"] == JobStatus.COMPLETED
        assert completed_job["book_slug"] == "power-notes"
        assert completed_job["page_count"] == 12

        # Temporary raw PDF deleted; cover and inline image uploaded
        assert "uploads/alice/good.pdf" not in fake_s3.objects
        assert "books/power-notes/cover.webp" in fake_s3.objects
        assert "books/power-notes/images/fig1.webp" in fake_s3.objects

        saved_book = book_repo.get_book("power-notes")
        assert saved_book["status"] == BookStatus.DRAFT
        chapter = book_repo.get_chapter("power-notes", 1)
        assert chapter is not None
        assert "/api/books/power-notes/assets/fig1.webp" in chapter["body"]

        # 2. Failure path (> 250 pages) marks job failed loudly
        job2 = job_repo.create_job("alice", "uploads/alice/huge.pdf", 4096)
        fake_s3.objects["uploads/alice/huge.pdf"] = (b"%PDF-1.4\n...", "application/pdf")
        failing_processor = PdfJobProcessor(
            job_repo=job_repo,
            book_repo=book_repo,
            storage=storage,
            extractor=FakeExtractor(PdfExtractionError("PDF has 300 pages, exceeding the 250-page limit.")),
            formatter=formatter,
        )
        with pytest.raises(PdfExtractionError, match="250-page limit"):
            failing_processor.process_job(job2["job_id"])

        failed_job = job_repo.get_job(job2["job_id"])
        assert failed_job["status"] == JobStatus.FAILED
        assert "250-page limit" in failed_job["error_message"]
