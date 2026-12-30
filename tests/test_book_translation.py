import io
import json
import pytest

from app import create_app
from app.services.pdf_jobs import JobStatus, PdfJobValidationError
from worker.formatters.formatter_errors import FormatterMalformedResponseError
from worker.providers.gemini import GeminiConfig, GeminiFormatter
from worker.pdf_job_artifacts import PersistedPdfArtifacts, build_archive, read_archive
from worker.language_detection import UNSUPPORTED_LANGUAGE_ERROR
from worker.pdf_pipeline import (
    ExtractedBook,
    PdfExtractionError,
    PdfExtractor,
    PdfJobProcessor,
    PyMuPdfExtractor,
)
from worker.chapters.chapter_contract import ChapterPart, calculate_source_hash
from worker.prompts import (
    amharic_translation_part_messages,
    structured_chunk_messages,
)
from worker.prompts.summarization import amharic_summarization_chunk_policy
from worker.toc_detector import TocDetectionResult, TocEntry


class _FakeS3:
    def __init__(self):
        self.objects: dict[str, tuple[bytes, str]] = {}

    def put_object(self, Bucket, Key, Body, ContentType):
        self.objects[Key] = (Body, ContentType)

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise KeyError(Key)
        return {"Body": io.BytesIO(self.objects[Key][0])}

    def head_object(self, Bucket, Key):
        if Key not in self.objects:
            error = RuntimeError(f"No such key: {Key}")
            error.response = {
                "ResponseMetadata": {"HTTPStatusCode": 404},
                "Error": {"Code": "NoSuchKey"},
            }
            raise error
        return {"ContentLength": len(self.objects[Key][0])}

    def delete_object(self, Bucket, Key):
        self.objects.pop(Key, None)


def _make_storage(fake_s3):
    from app.services.storage import B2S3Config, B2StorageService

    return B2StorageService(
        config=B2S3Config(
            bucket="bucket",
            endpoint_url="https://s3.us-east-005.backblazeb2.com",
            region="us-east-005",
            access_key_id="k",
            secret_access_key="s",
        ),
        client_factory=lambda _cfg: fake_s3,
    )


def test_presign_and_upload_page_support_source_language(tmp_path, monkeypatch):
    monkeypatch.delenv("NEON_DB", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("PDF_RUNTIME", "local")
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    monkeypatch.setenv("LOCAL_DATABASE_PATH", str(tmp_path / "upload_translate.db"))
    monkeypatch.setenv("LOCAL_STORAGE_ROOT", str(tmp_path / "local_store"))
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "DATABASE_PATH": str(tmp_path / "upload_translate.db"),
            "PDF_RUNTIME": "local",
            "LOCAL_STORAGE_ROOT": str(tmp_path / "local_store"),
        }
    )

    client = app.test_client()
    reg = client.post("/api/auth/register", json={"username": "alice", "password": "secret"})
    assert reg.status_code == 200

    page_html = client.get("/upload").data.decode("utf-8")
    assert 'id="upload-submit-btn"' in page_html
    assert 'id="pdf-source-language"' not in page_html
    assert 'Book language' not in page_html

    bad_resp = client.post(
        "/api/uploads/presign",
        json={
            "filename": "book.pdf",
            "file_size_bytes": 1024,
            "content_type": "application/pdf",
            "translate_to_amharic": "yes",
        },
    )
    assert bad_resp.status_code == 400

    ok_resp = client.post(
        "/api/uploads/presign",
        json={
            "filename": "english.pdf",
            "file_size_bytes": 2048,
            "content_type": "application/pdf",
        },
    )
    assert ok_resp.status_code == 200
    job_id = ok_resp.get_json()["job_id"]

    with app.app_context():
        job = app.pdf_job_repository.get_job(job_id)
        assert job is not None

        with pytest.raises(PdfJobValidationError, match="boolean"):
            app.pdf_job_repository.create_job(
                "alice", "uploads/alice/x.pdf", 1024, translate_to_amharic="bad"  # type: ignore[arg-type]
            )


def test_translation_prompts_and_toc_title_translation():
    sys_msg, user_msg = structured_chunk_messages(
        chunk_md="<!-- page 1 -->\nChapter 1: Focus\nDeep concentration creates clarity.",
        open_index=None,
        window_entries=[TocEntry(index=1, label="Chapter 1", title="Focus", page_hint=1)],
        chunk_index=0,
        total_chunks=1,
        language_mode="english",
        source_mode="native",
        translate_to_amharic=True,
    )
    assert "ወደ ተፈጥሯዊ አማርኛ ተርጉም" in sys_msg
    assert "የኢትዮጵያ ፊደላት" in sys_msg
    assert "![...](...)" in sys_msg
    assert 'chapter_index = null እና markdown = ""' in sys_msg
    assert "Focus" in user_msg

    sample_text = "Deep concentration creates clarity."
    source_hash = calculate_source_hash(
        source_chapter_index=1,
        part_index=1,
        source_markdown=sample_text,
    )
    part = ChapterPart(
        job_id="job-1",
        chapter_id=1,
        source_chapter_index=1,
        part_index=1,
        part_count=2,
        title_en="Focus",
        source_markdown=sample_text,
        source_hash=source_hash,
        start_page=1,
        end_page=1,
    )
    part_sys, part_user = amharic_translation_part_messages(part)
    assert "የክፍል ቅደም ተከተል፡ 1 / 2" in part_user
    assert "2 / 2" not in part_user
    assert "part_id" not in part_user and "part_id" not in part_sys
    assert "source_hash" not in part_user and "source_hash" not in part_sys
    assert "SOURCE PART JSON" not in part_user
    assert "ርዕስ፡ Focus" in part_user
    assert "Deep concentration creates clarity." in part_user
    assert "<<<TITLE_AM>>>" in part_sys and "<<<END_TITLE_AM>>>" in part_sys
    assert "የዕብራይስጥ" not in part_sys and "የዓረብኛ" not in part_sys

    summary_policy = amharic_summarization_chunk_policy()
    for marker in ("> [!NOTE]", "> [!TIP]", "> [!IMPORTANT]", "> [!WARNING]", "> [!CAUTION]"):
        assert marker in summary_policy

    def fake_urlopen(_req, timeout=0):
        payload = {
            "candidates": [
                {
                    "finishReason": "STOP",
                    "content": {
                        "parts": [
                            {
                                "text": json.dumps(
                                    [
                                        {"index": 1, "title_am": "ትኩረት"},
                                        {"index": 2, "title_am": "ትዕግሥት"},
                                    ],
                                    ensure_ascii=False,
                                )
                            }
                        ]
                    },
                }
            ]
        }

        class _Resp:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return json.dumps(payload).encode("utf-8")

        return _Resp()

    fmt = GeminiFormatter(config=GeminiConfig(api_keys=("k1",)), urlopen_fn=fake_urlopen)
    entries = [
        TocEntry(index=1, label="1", title="Focus", page_hint=1),
        TocEntry(index=2, label="2", title="Patience", page_hint=5),
    ]
    assert fmt.translate_toc_titles(entries) == {1: "ትኩረት", 2: "ትዕግሥት"}

    with pytest.raises(FormatterMalformedResponseError, match="omitted chapter indices"):
        fmt.translate_toc_titles(
            entries + [TocEntry(index=3, label="3", title="Missing", page_hint=10)]
        )


def test_persisted_artifacts_round_trip_translated_toc_titles():
    artifacts = PersistedPdfArtifacts(
        source_sha256="a" * 64,
        cleaned_markdown="<!-- page 1 -->\nHello",
        chunks=("<!-- page 1 -->\nHello",),
        toc_result={"entries": [], "all_entries": [], "source": "bookmarks", "page_offset": None},
        metadata={"title_en": "Book", "title_am": "መጽሐፍ", "languages": ["en"]},
        page_count=1,
        is_scanned=False,
        pdf_meta={},
        cover_webp=None,
        images=(),
        filename_map={},
        pdf_toc=(),
        language_mode="english",
        translated_toc_titles={1: "መግቢያ", 2: "ምዕራፍ ሁለት"},
    )
    loaded = read_archive(build_archive(artifacts), "a" * 64)
    assert loaded.translated_toc_titles == {1: "መግቢያ", 2: "ምዕራፍ ሁለት"}


def test_pymupdf_detect_toc_accepts_amharic_with_bookmarks_and_rejects_unsupported(tmp_path):
    import pymupdf as fitz

    pdf_path = tmp_path / "amharic_bookmarked.pdf"
    doc = fitz.open()
    page1 = doc.new_page()
    page1.insert_text((72, 72), "Amharic test")
    page2 = doc.new_page()
    amharic_preview = "ይህ የአማርኛ መጽሐፍ ነው። በዚህ ምዕራፍ ውስጥ ስለ ትኩረት እና ትዕግሥት እንማራለን።"
    page2.insert_htmlbox(
        fitz.Rect(72, 72, 500, 300),
        f"<p>{amharic_preview} {amharic_preview} {amharic_preview}</p>",
    )
    doc.set_toc([[1, "Chapter 1", 1], [1, "Chapter 2", 2]])
    doc.save(str(pdf_path))
    doc.close()

    extractor = PyMuPdfExtractor()
    formatter = GeminiFormatter(config=GeminiConfig(api_keys=("k1",)))
    native_result = extractor.detect_toc(
        pdf_path,
        tmp_path / "native-work",
        formatter=formatter,
    )
    assert native_result.source == "bookmarks"
    assert len(native_result.entries) == 2

    arabic_pdf = tmp_path / "arabic_bookmarked.pdf"
    doc = fitz.open()
    page = doc.new_page()
    arabic_text = "مرحبا بالعالم هذا كتاب باللغة العربية فقط للتجربة " * 5
    page.insert_htmlbox(fitz.Rect(72, 72, 500, 300), f"<p>{arabic_text}</p>")
    doc.set_toc([[1, "Chapter 1", 1], [1, "Chapter 2", 2]])
    doc.save(str(arabic_pdf))
    doc.close()

    with pytest.raises(PdfExtractionError, match="neither Amharic nor English"):
        extractor.detect_toc(
            arabic_pdf,
            tmp_path / "arabic-work",
            formatter=formatter,
        )


def test_translate_job_rejects_amharic_and_translates_english_end_to_end(tmp_path, monkeypatch):
    monkeypatch.delenv("NEON_DB", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "DATABASE_PATH": str(tmp_path / "translate_e2e.db"),
        }
    )
    fake_s3 = _FakeS3()
    storage = _make_storage(fake_s3)

    class StaticExtractor(PdfExtractor):
        def __init__(self, extracted: ExtractedBook, toc_result: TocDetectionResult):
            self._extracted = extracted
            self._toc = toc_result
            self.extract_called = False

        def detect_toc(
            self,
            pdf_path,
            work_dir,
            formatter,
            language_callback=None,
            preview_progress_callback=None,
        ):
            if "ይህ" in self._extracted.raw_markdown:
                raise PdfExtractionError(UNSUPPORTED_LANGUAGE_ERROR)
            if language_callback:
                language_callback("english", "opening_pages")
            return self._toc

        def extract(self, pdf_path, work_dir, progress_callback=None):
            self.extract_called = True
            if progress_callback is not None:
                for completed_pages in range(1, self._extracted.page_count + 1):
                    progress_callback(completed_pages, self._extracted.page_count)
            return self._extracted

    class TranslatingSpyFormatter(GeminiFormatter):
        def __init__(self):
            super().__init__(config=GeminiConfig(api_keys=("k1",)))
            self.prompt_contexts = []
            self.translated_title_calls = 0

        def set_prompt_context(
            self,
            language_mode: str,
            source_mode: str,
            *,
            translate_to_amharic: bool = False,
            processing_mode: str = "standard",
        ):
            super().set_prompt_context(
                language_mode,
                source_mode,
                translate_to_amharic=translate_to_amharic,
                processing_mode=processing_mode,
            )
            self.prompt_contexts.append((language_mode, source_mode, translate_to_amharic))

        def extract_metadata(self, front_matter_md, pdf_meta):
            return {
                "title_en": "Quiet Strength",
                "title_am": "ጸጥ ያለ ጥንካሬ",
                "author_en": "Jane Doe",
                "author_am": "ጄን ዶ",
                "description_en": "A short book about focus.",
                "description_am": "ስለ ትኩረት የሚናገር አጭር መጽሐፍ።",
                "languages": ["en"],
                "chapter_label_en": "Chapter",
                "chapter_label_am": "ምዕራፍ",
            }

        def translate_toc_titles(self, entries):
            self.translated_title_calls += 1
            return {1: "የትኩረት ኃይል", 2: "የትዕግሥት መንገድ"}

        def process_structured_chunk(
            self,
            chunk_md,
            open_index,
            window_entries,
            chunk_index,
            total_chunks,
            retry_reason=None,
            request_attempt=1,
            text_only_scanned_pdf=False,
            previous_tail="",
        ):
            assert self._translate_to_amharic is True
            return {
                "segments": [
                    {
                        "chapter_index": 1,
                        "title": "Power of Focus",
                        "source_start": "Deep focus builds clarity and calm across every daily decision.",
                        "markdown": "ጥልቅ ትኩረት በእያንዳንዱ የዕለት ውሳኔ ላይ ግልጽነትንና እርጋታን ይገነባል።",
                    },
                    {
                        "chapter_index": 2,
                        "title": "Way of Patience",
                        "source_start": "Patience allows steady growth without panic or distraction.",
                        "markdown": ("ትዕግሥት ያለ ጭንቀትና መዘናጋት ቀጣይነት ያለው እድገት ያስገኛል። " * 210).strip(),
                    },
                ]
            }

    with app.app_context():
        # 1. Amharic PDF in translation mode fails fast BEFORE extract() runs
        am_job = app.pdf_job_repository.create_job(
            "alice", "uploads/alice/am.pdf", 1024, translate_to_amharic=True
        )
        fake_s3.objects["uploads/alice/am.pdf"] = (b"%PDF-1.4\n...", "application/pdf")
        am_extractor = StaticExtractor(
            ExtractedBook(
                page_count=2,
                is_scanned=False,
                raw_markdown="<!-- page 1 -->\nይህ የአማርኛ መጽሐፍ ነው።",
                pdf_meta={},
                cover_webp=None,
                images=(),
                filename_map={},
            ),
            TocDetectionResult(
                entries=(TocEntry(1, "1", "አንድ", 1),),
                all_entries=(TocEntry(1, "1", "አንድ", 1),),
                source="bookmarks",
                page_offset=None,
            ),
        )
        am_proc = PdfJobProcessor(
            job_repo=app.pdf_job_repository,
            book_repo=app.book_repository,
            storage=storage,
            extractor=am_extractor,
            formatter=TranslatingSpyFormatter(),
        )
        with pytest.raises(PdfExtractionError, match="neither Amharic nor English"):
            am_proc.process_job(am_job["job_id"])
        assert am_extractor.extract_called is False
        assert app.pdf_job_repository.get_job(am_job["job_id"])["status"] == JobStatus.FAILED

        # 2. English PDF in translation mode produces Amharic book, translated sidebar titles, and ክፍል splits
        en_job = app.pdf_job_repository.create_job(
            "alice", "uploads/alice/en.pdf", 1024, translate_to_amharic=True
        )
        fake_s3.objects["uploads/alice/en.pdf"] = (b"%PDF-1.4\n...", "application/pdf")
        en_raw = (
            "<!-- page 1 -->\nPower of Focus\n"
            "Deep focus builds clarity and calm across every daily decision.\n"
            "<!-- page 2 -->\nWay of Patience\n"
            + ("Patience allows steady growth without panic or distraction. " * 20)
        )
        toc = TocDetectionResult(
            entries=(
                TocEntry(1, "Chapter 1", "Power of Focus", 1),
                TocEntry(2, "Chapter 2", "Way of Patience", 2),
            ),
            all_entries=(
                TocEntry(1, "Chapter 1", "Power of Focus", 1),
                TocEntry(2, "Chapter 2", "Way of Patience", 2),
            ),
            source="bookmarks",
            page_offset=None,
        )
        spy = TranslatingSpyFormatter()
        en_proc = PdfJobProcessor(
            job_repo=app.pdf_job_repository,
            book_repo=app.book_repository,
            storage=storage,
            extractor=StaticExtractor(
                ExtractedBook(
                    page_count=2,
                    is_scanned=False,
                    raw_markdown=en_raw,
                    pdf_meta={},
                    cover_webp=None,
                    images=(),
                    filename_map={},
                ),
                toc,
            ),
            formatter=spy,
        )
        slug = en_proc.process_job(en_job["job_id"])
        assert slug == "quiet-strength"
        assert spy.translated_title_calls == 1
        assert ("english", "native", True) in spy.prompt_contexts

        book = app.book_repository.get_book(slug)
        assert book is not None
        assert book["languages"] == ["am"]

        sidebar = app.book_repository.get_chapters_sidebar(slug)
        assert sidebar[0]["title"] == "የትኩረት ኃይል"
        assert sidebar[0]["language"] == "am"
        assert sidebar[1]["title"] == "የትዕግሥት መንገድ - ክፍል 1"
        assert sidebar[2]["title"] == "የትዕግሥት መንገድ - ክፍል 2"
