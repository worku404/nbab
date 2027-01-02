import io
import json
import pytest

from app.services.book_repository import (
    BookAccessError,
    BookAccessPolicy,
    BookNotFoundError,
    BookRepositoryError,
    BookStatus,
    DatabaseBookRepository,
)
from app.services.pdf_jobs import (
    ActiveJobExistsError,
    JobStatus,
    PdfJobRepository,
    PdfJobValidationError,
    UploadQuotaExceededError,
)
from app.services.local_storage import LocalFileStorage
from app.services.storage import (
    B2S3Config,
    B2StorageService,
    StorageConfigurationError,
    StorageOperationError,
)


class FakeS3Error(Exception):
    def __init__(self, code: str, status: int):
        super().__init__(code)
        self.response = {
            "ResponseMetadata": {"HTTPStatusCode": status},
            "Error": {"Code": code},
        }


class FakeS3Client:
    def __init__(self):
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.cors_configs: list[dict] = []
        self.list_objects_calls = 0

    def generate_presigned_url(self, operation, Params, ExpiresIn):
        return f"https://s3.example/{Params['Bucket']}/{Params['Key']}?op={operation}&exp={ExpiresIn}"

    def put_object(self, Bucket, Key, Body, ContentType):
        self.objects[Key] = (Body, ContentType)

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise FakeS3Error("NoSuchKey", 404)
        return {"Body": io.BytesIO(self.objects[Key][0])}

    def delete_object(self, Bucket, Key):
        self.objects.pop(Key, None)

    def head_object(self, Bucket, Key):
        if Key not in self.objects:
            raise FakeS3Error("404", 404)
        return {"ContentLength": len(self.objects[Key][0])}

    def list_objects_v2(self, Bucket, Prefix, MaxKeys=1000, ContinuationToken=None):
        self.list_objects_calls += 1
        keys = sorted(key for key in self.objects if key.startswith(Prefix))
        start = int(ContinuationToken or 0)
        page = keys[start : start + MaxKeys]
        truncated = start + MaxKeys < len(keys)
        return {
            "Contents": [{"Key": key} for key in page],
            "IsTruncated": truncated,
            "NextContinuationToken": str(start + MaxKeys) if truncated else None,
        }

    def put_bucket_cors(self, Bucket, CORSConfiguration):
        self.cors_configs.append(CORSConfiguration)


def test_b2_config_fails_fast_on_missing_or_invalid_env():
    with pytest.raises(StorageConfigurationError, match="S3_BUCKET"):
        B2S3Config.from_env({})

    with pytest.raises(StorageConfigurationError, match="ACCESS_KEY_ID"):
        B2S3Config.from_env({
            "S3_BUCKET": "my-bucket",
            "S3_ENDPOINT_URL": "https://s3.us-east-005.backblazeb2.com",
            "S3_REGION": "us-east-005",
            "SECRET_ACCESS_KEY": "sec",
        })

    with pytest.raises(StorageConfigurationError, match="https://"):
        B2S3Config.from_env({
            "S3_BUCKET": "my-bucket",
            "S3_ENDPOINT_URL": "ftp://invalid",
            "S3_REGION": "us-east-005",
            "ACCESS_KEY_ID": "key",
            "SECRET_ACCESS_KEY": "sec",
        })


def test_b2_storage_service_operations_and_validation():
    cfg = B2S3Config(
        bucket="nebab-bucket",
        endpoint_url="https://s3.us-east-005.backblazeb2.com",
        region="us-east-005",
        access_key_id="kid",
        secret_access_key="sec",
    )
    fake_client = FakeS3Client()
    storage = B2StorageService(config=cfg, client_factory=lambda _: fake_client)

    put_url = storage.create_presigned_upload_url("uploads/job1.pdf", "application/pdf")
    assert "put_object" in put_url

    storage.upload_bytes("books/demo/cover.webp", b"webp-bytes", "image/webp")
    storage.upload_bytes("books/demo/images/fig.webp", b"fig-bytes", "image/webp")
    storage.upload_bytes("books/demo-copy/cover.webp", b"other", "image/webp")
    assert storage.list_object_keys("books/demo/") == {
        "books/demo/cover.webp",
        "books/demo/images/fig.webp",
    }
    for index in range(1001):
        fake_client.objects[f"books/paged/{index:04d}.webp"] = (b"", "image/webp")
    calls_before_paged_list = fake_client.list_objects_calls
    assert len(storage.list_object_keys("books/paged/")) == 1001
    assert fake_client.list_objects_calls - calls_before_paged_list == 2
    assert storage.object_exists("books/demo/cover.webp") is True
    assert storage.object_exists("books/demo/missing.webp") is False
    assert storage.get_object_size("books/demo/cover.webp") == len(b"webp-bytes")
    assert storage.get_object_size("books/demo/missing.webp") is None
    assert storage.download_bytes("books/demo/cover.webp") == b"webp-bytes"

    get_url = storage.create_presigned_download_url("books/demo/cover.webp")
    assert "get_object" in get_url

    storage.configure_cors(["https://nbab.vercel.app"])
    assert len(fake_client.cors_configs) == 1

    storage.delete_object("books/demo/cover.webp")
    assert storage.object_exists("books/demo/cover.webp") is False

    with pytest.raises(StorageOperationError, match="traversal"):
        storage.upload_bytes("../secret.txt", b"x", "text/plain")


def test_local_storage_delete_prefix_accepts_trailing_slash(tmp_path):
    storage = LocalFileStorage(tmp_path / "storage")
    storage.upload_bytes("books/demo/cover.webp", b"cover", "image/webp")
    storage.upload_bytes("books/demo/chapters/chapter.webp", b"chapter", "image/webp")
    storage.upload_bytes("books/demo-copy/cover.webp", b"other", "image/webp")

    assert storage.delete_prefix("books/demo/") == 2
    assert storage.object_exists("books/demo/cover.webp") is False
    assert storage.object_exists("books/demo/chapters/chapter.webp") is False
    assert storage.object_exists("books/demo-copy/cover.webp") is True
    assert storage.get_object_size("books/demo-copy/cover.webp") == len(b"other")
    assert storage.get_object_size("books/demo/cover.webp") is None


def test_db_book_privacy_draft_edit_and_admin_approval(app, client):
    with app.app_context():
        app.user_service.create_user("author1", "pass1")
        app.user_service.create_user("other_user", "pass2")
        app.user_service.create_user("admin_user", "pass3")
        app.user_service._admin_usernames = {"admin_user"}

        repo = app.book_repository
        book = repo.create_book(
            slug="custom-amharic-book",
            owner_username="author1",
            title_en="Custom Amharic Book",
            title_am="ልዩ መጽሐፍ",
            author_en="Author One",
            author_am="ደራሲ 1",
            languages=["am"],
        )
        assert book["status"] == BookStatus.DRAFT

        repo.upsert_chapters("custom-amharic-book", [
            {"id": 1, "language": "am", "title": "ምዕራፍ 1", "body_markdown": "### ጅምር\n\n" + ("ቃል " * 200)},
            {"id": 2, "language": "am", "title": "ምዕራፍ 2", "body_markdown": "ሁለተኛ ክፍል"},
        ])

        # Owner & admin can view; other_user & anonymous get None
        assert app.book_service.get_book("custom-amharic-book", viewer_username="author1") is not None
        assert app.book_service.get_book("custom-amharic-book", viewer_username="admin_user", is_admin=True) is not None
        assert app.book_service.get_book("custom-amharic-book", viewer_username="other_user") is None
        assert app.book_service.get_book("custom-amharic-book") is None

        # Non-owner cannot edit or delete
        with pytest.raises(BookAccessError):
            repo.update_book_metadata("custom-amharic-book", "other_user", title_en="Hacked")
        with pytest.raises(BookAccessError):
            repo.moderate_book("custom-amharic-book", approve=True, is_admin=False)

        # Owner updates chapter and requests public review
        updated_ch = repo.update_chapter(
            "custom-amharic-book", 2, "author1", "የታደሰ ምዕራፍ 2", "> [!NOTE]\n> ማስታወሻ"
        )
        assert 'callout-note' in updated_ch["body_html"]

        pending = repo.request_public_review("custom-amharic-book", "author1")
        assert pending["status"] == BookStatus.PENDING_APPROVAL
        assert len(repo.list_pending_books()) == 1

    # Route-level isolation check: anonymous visitor gets 404 while pending
    assert client.get("/books/custom-amharic-book").status_code == 404
    assert client.get("/books/custom-amharic-book/read").status_code == 404

    # Admin approves -> becomes public and readable by anyone
    with app.app_context():
        approved = app.book_repository.moderate_book("custom-amharic-book", approve=True, is_admin=True)
        assert approved["status"] == BookStatus.PUBLIC

    public_resp = client.get("/books/custom-amharic-book")
    assert public_resp.status_code == 200
    assert "ልዩ መጽሐፍ" in public_resp.data.decode("utf-8")

    read_resp = client.get("/books/custom-amharic-book/read?chapter=2")
    assert read_resp.status_code == 200
    assert "callout-note" in read_resp.data.decode("utf-8")


def test_pdf_job_quotas_and_lifecycle(app):
    with app.app_context():
        app.user_service.create_user("uploader", "pass")
        app.user_service.create_user("boss_admin", "pass")
        jobs = app.pdf_job_repository

        # Invalid sizes fail loudly
        with pytest.raises(PdfJobValidationError):
            jobs.create_job("uploader", "uploads/a.pdf", 0)
        with pytest.raises(PdfJobValidationError):
            jobs.create_job("uploader", "uploads/a.pdf", PdfJobRepository.MAX_FILE_SIZE_BYTES + 1)

        # Job 1 created (uploading) -> second concurrent job blocked
        j1 = jobs.create_job("uploader", "uploads/1.pdf", 1024)
        with pytest.raises(ActiveJobExistsError):
            jobs.create_job("uploader", "uploads/2.pdf", 1024)

        # Finish Job 1, create Job 2 and finish it -> 3rd job in 24h hits daily quota
        jobs.update_job(j1["job_id"], JobStatus.COMPLETED, progress_percent=100, book_slug="b1")
        j2 = jobs.create_job("uploader", "uploads/2.pdf", 2048)
        jobs.update_job(j2["job_id"], JobStatus.COMPLETED, progress_percent=100, book_slug="b2")

        with pytest.raises(UploadQuotaExceededError):
            jobs.create_job("uploader", "uploads/3.pdf", 1024)

        # Admin bypasses quota
        for idx in range(3):
            adm_job = jobs.create_job("boss_admin", f"uploads/adm-{idx}.pdf", 1024, is_admin=True)
            assert adm_job["status"] == JobStatus.UPLOADING


def test_database_chapters_store_and_edit_each_language_independently(app):
    with app.app_context():
        app.user_service.create_user("bilingual_author", "pass")
        repo = app.book_repository
        repo.create_book(
            slug="bilingual-draft",
            owner_username="bilingual_author",
            title_en="Bilingual Draft",
            title_am="ሁለት ቋንቋ ረቂቅ",
            languages=["en", "am"],
        )
        repo.upsert_chapters("bilingual-draft", [
            {"id": 1, "language": "en", "title": "Opening", "body_markdown": "English body."},
            {"id": 1, "language": "am", "title": "መግቢያ", "body_markdown": "የአማርኛ አካል።"},
        ])

        english = repo.get_chapter("bilingual-draft", 1, language="en")
        amharic = repo.get_chapter("bilingual-draft", 1, language="am")
        assert english["title"] == "Opening"
        assert amharic["title"] == "መግቢያ"
        assert repo.get_chapter("bilingual-draft", 1, language="fr") is None

        sidebar = repo.get_chapters_sidebar("bilingual-draft")
        assert len(sidebar) == 1
        assert sidebar[0]["languages"] == ["am", "en"]
        assert sidebar[0]["title"] == "መግቢያ"
        assert sidebar[0]["title_en"] == "Opening"

        stats = repo.get_book("bilingual-draft")["stats"]
        assert stats["en"]["chapter_count"] == 1
        assert stats["am"]["chapter_count"] == 1

        updated = repo.update_chapter(
            "bilingual-draft", 1, "bilingual_author", "Start", "Updated English body.",
            language="en",
        )
        assert updated["title"] == "Start"
        assert repo.get_chapter("bilingual-draft", 1, language="am")["title"] == "መግቢያ"

        repo.delete_chapter("bilingual-draft", 1, "bilingual_author")
        assert repo.get_chapter("bilingual-draft", 1, language="en") is None
        assert repo.get_chapter("bilingual-draft", 1, language="am") is None


def test_editor_preserves_and_edits_the_selected_chapter_language(app, client):
    with app.app_context():
        app.user_service.create_user("editor_author", "pass")
        repo = app.book_repository
        repo.create_book(
            slug="editor-bilingual",
            owner_username="editor_author",
            title_en="Editor Book",
            title_am="የአርታዒ መጽሐፍ",
            languages=["en", "am"],
        )
        repo.upsert_chapters("editor-bilingual", [
            {"id": 1, "language": "en", "title": "English heading", "body_markdown": "English body."},
            {"id": 1, "language": "am", "title": "የአማርኛ ርዕስ", "body_markdown": "የአማርኛ አካል።"},
            {"id": 2, "language": "am", "title": "ሁለተኛ ምዕራፍ", "body_markdown": "የሁለተኛ ምዕራፍ ይዘት።"},
        ])

    login = client.post("/api/auth/login", json={"username": "editor_author", "password": "pass"})
    assert login.status_code == 200

    english_page = client.get("/books/editor-bilingual/edit?chapter=1&lang=en")
    assert english_page.status_code == 200
    assert b'data-language="en"' in english_page.data
    assert b"English body." in english_page.data
    assert b"English heading" in english_page.data

    missing_translation = client.get("/books/editor-bilingual/edit?chapter=2&lang=en")
    assert missing_translation.status_code == 200
    normalized_html = b" ".join(missing_translation.data.split())
    assert b"This chapter has no saved version in the selected language." in normalized_html

    invalid_language = client.get("/books/editor-bilingual/edit?chapter=1&lang=fr")
    assert invalid_language.status_code == 200
    assert "ይህ ቋንቋ ለዚህ መጽሐፍ አይገኝም።".encode() in invalid_language.data

    saved = client.put(
        "/api/books/editor-bilingual/chapters/1",
        json={"title": "Edited English", "body_markdown": "Edited English body.", "language": "en"},
    )
    assert saved.status_code == 200
    with app.app_context():
        assert app.book_repository.get_chapter("editor-bilingual", 1, language="en")["title"] == "Edited English"
        assert app.book_repository.get_chapter("editor-bilingual", 1, language="am")["title"] == "የአማርኛ ርዕስ"
