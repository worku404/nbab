import io

import pytest
from PIL import Image

from app import create_app


@pytest.fixture()
def phase4_app(tmp_path, monkeypatch):
    monkeypatch.delenv("NEON_DB", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("ADMIN_USERNAMES", "admin_user")

    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "DATABASE_PATH": str(tmp_path / "phase4.db"),
        }
    )

    with app.app_context():
        app.user_service.create_user("alice", "pw1")
        app.user_service.create_user("bob", "pw2")
        app.user_service.create_user("admin_user", "pw3")

        app.book_repository.create_book(
            slug="alice-draft",
            owner_username="alice",
            title_en="Alice Draft",
            title_am="የአሊስ ረቂቅ",
            status="draft",
            languages=["am"],
        )
        app.book_repository.upsert_chapters(
            "alice-draft",
            [
                {
                    "id": 1,
                    "language": "am",
                    "title": "Chapter 1",
                    "body_markdown": "## Chapter 1\n\nInitial paragraph.",
                },
                {
                    "id": 2,
                    "language": "am",
                    "title": "Chapter 2",
                    "body_markdown": "## Chapter 2\n\nSecond paragraph.",
                },
            ],
        )

    return app


def _login(client, username: str) -> None:
    with client.session_transaction() as sess:
        sess["username"] = username


def test_draft_editor_access_and_editing_lifecycle(phase4_app):
    guest = phase4_app.test_client()
    bob = phase4_app.test_client()
    alice = phase4_app.test_client()
    admin = phase4_app.test_client()

    _login(bob, "bob")
    _login(alice, "alice")
    _login(admin, "admin_user")

    # Guest & Bob cannot open editor
    assert guest.get("/books/alice-draft/edit").status_code == 404
    assert bob.get("/books/alice-draft/edit").status_code == 404

    # Alice & Admin can open editor
    assert alice.get("/books/alice-draft/edit").status_code == 200
    assert admin.get("/books/alice-draft/edit?chapter=2").status_code == 200

    # Metadata editing: 401 guest, 403 bob, 400 empty title, 200 alice
    assert guest.patch("/api/books/alice-draft/metadata", json={"title_en": "X"}).status_code == 401
    assert bob.patch("/api/books/alice-draft/metadata", json={"title_en": "X"}).status_code == 403
    assert alice.patch("/api/books/alice-draft/metadata", json={"title_en": ""}).status_code == 400

    meta_ok = alice.patch(
        "/api/books/alice-draft/metadata",
        json={"title_en": "Alice Revised", "author_en": "Alice"},
    )
    assert meta_ok.status_code == 200
    assert meta_ok.get_json()["book"]["title_en"] == "Alice Revised"

    # Chapter editing & deletion
    assert bob.put(
        "/api/books/alice-draft/chapters/1",
        json={"title": "Hijack", "body_markdown": "No"},
    ).status_code == 403
    assert alice.put(
        "/api/books/alice-draft/chapters/1",
        json={"title": "Updated Ch 1", "body_markdown": ""},
    ).status_code == 400

    ch_ok = alice.put(
        "/api/books/alice-draft/chapters/1",
        json={"title": "Updated Ch 1", "body_markdown": "## Updated Ch 1\n\nNew content."},
    )
    assert ch_ok.status_code == 200
    assert ch_ok.get_json()["chapter"]["title"] == "Updated Ch 1"

    assert bob.delete("/api/books/alice-draft/chapters/2").status_code == 403
    assert alice.delete("/api/books/alice-draft/chapters/2").status_code == 200
    assert alice.delete("/api/books/alice-draft/chapters/99").status_code == 404


def test_cover_upload_stores_optimized_variants_and_preserves_draft_privacy(phase4_app):
    class CoverStorage:
        def __init__(self):
            self.objects = {}

        def upload_bytes(self, key, data, content_type):
            self.objects[key] = (data, content_type)

        def object_exists(self, key):
            return key in self.objects

        def download_bytes(self, key):
            return self.objects[key][0]

        def delete_object(self, key):
            self.objects.pop(key, None)

    storage = CoverStorage()
    phase4_app.storage_service = storage
    guest = phase4_app.test_client()
    bob = phase4_app.test_client()
    alice = phase4_app.test_client()
    _login(bob, "bob")
    _login(alice, "alice")

    image_output = io.BytesIO()
    Image.new("RGB", (1200, 1800), "navy").save(image_output, format="PNG")
    image_bytes = image_output.getvalue()

    assert guest.post("/api/books/alice-draft/cover").status_code == 401
    assert bob.post("/api/books/alice-draft/cover").status_code == 403
    bad_upload = alice.post(
        "/api/books/alice-draft/cover",
        data={"cover": (io.BytesIO(b"not an image"), "cover.png")},
        content_type="multipart/form-data",
    )
    assert bad_upload.status_code == 400
    assert storage.objects == {}

    uploaded = alice.post(
        "/api/books/alice-draft/cover",
        data={"cover": (io.BytesIO(image_bytes), "cover.png")},
        content_type="multipart/form-data",
    )
    assert uploaded.status_code == 200
    payload = uploaded.get_json()
    display_key = payload["book"]["cover_key"]
    thumb_key = display_key.replace("-display.webp", "-thumb.webp")
    assert storage.objects[display_key][1] == "image/webp"
    assert storage.objects[thumb_key][1] == "image/webp"

    for key, max_size in ((display_key, (640, 840)), (thumb_key, (240, 320))):
        with Image.open(io.BytesIO(storage.objects[key][0])) as optimized:
            assert optimized.format == "WEBP"
            assert optimized.width <= max_size[0]
            assert optimized.height <= max_size[1]

    cover = alice.get(payload["cover_url"])
    assert cover.status_code == 200
    assert cover.mimetype == "image/webp"
    assert "private" in cover.headers["Cache-Control"]
    assert guest.get(payload["cover_url"]).status_code == 404


def test_submit_for_review_and_admin_moderation_workflow(phase4_app):
    guest = phase4_app.test_client()
    alice = phase4_app.test_client()
    bob = phase4_app.test_client()
    admin = phase4_app.test_client()

    _login(alice, "alice")
    _login(bob, "bob")
    _login(admin, "admin_user")

    # Bob cannot submit Alice's book
    assert bob.post("/api/books/alice-draft/submit-review").status_code == 403

    # Alice submits for public review
    sub = alice.post("/api/books/alice-draft/submit-review")
    assert sub.status_code == 200
    assert sub.get_json()["book"]["status"] == "pending_approval"

    # Non-admin blocked from moderation queue & API
    assert alice.get("/admin/moderation").status_code == 403
    assert alice.post(
        "/api/admin/books/alice-draft/moderate",
        json={"action": "approve"},
    ).status_code == 403

    # Admin sees pending book in the queue and all-books management page
    queue_resp = admin.get("/admin/moderation")
    assert queue_resp.status_code == 200
    assert b"alice-draft" in queue_resp.data
    assert alice.get("/admin/books").status_code == 403
    books_resp = admin.get("/admin/books")
    assert books_resp.status_code == 200
    assert b"alice-draft" in books_resp.data
    assert b"js-admin-book-delete" in books_resp.data
    assert b"js-admin-book-slug-form" in books_resp.data

    # Reject without reason fails loudly with 400
    bad_rej = admin.post(
        "/api/admin/books/alice-draft/moderate",
        json={"action": "reject", "reason": ""},
    )
    assert bad_rej.status_code == 400

    # Reject with reason sets rejected status
    rej = admin.post(
        "/api/admin/books/alice-draft/moderate",
        json={"action": "reject", "reason": "Needs better chapter titles"},
    )
    assert rej.status_code == 200
    assert rej.get_json()["book"]["status"] == "rejected"
    assert rej.get_json()["book"]["rejection_reason"] == "Needs better chapter titles"

    # Resubmit & approve -> becomes public and visible to guest
    assert alice.post("/api/books/alice-draft/submit-review").status_code == 200
    app_resp = admin.post(
        "/api/admin/books/alice-draft/moderate",
        json={"action": "approve"},
    )
    assert app_resp.status_code == 200
    assert app_resp.get_json()["book"]["status"] == "public"
    assert guest.get("/books/alice-draft").status_code == 200


def test_admin_can_rename_book_slug_without_losing_references(phase4_app):
    app = phase4_app
    admin = app.test_client()
    alice = app.test_client()
    _login(admin, "admin_user")
    _login(alice, "alice")

    with app.app_context():
        app.book_repository.create_book(
            slug="existing-book",
            owner_username="alice",
            title_en="Existing Book",
            title_am="መጽሐፍ",
            languages=["am"],
        )
        db = app.db_service
        db.execute(
            "INSERT INTO book_enrollments (username, book_slug) VALUES (?, ?)",
            ("alice", "alice-draft"),
        ).close()
        db.execute(
            "INSERT INTO chapter_progress (username, book_slug, chapter_id) VALUES (?, ?, ?)",
            ("alice", "alice-draft", 1),
        ).close()
        db.execute(
            "INSERT INTO user_bookmarks (username, book_slug, chapter_id) VALUES (?, ?, ?)",
            ("alice", "alice-draft", 1),
        ).close()
        db.execute(
            "INSERT INTO book_likes (book_slug, like_count) VALUES (?, ?)",
            ("alice-draft", 4),
        ).close()
        db.execute(
            """
            UPDATE book_chapters
            SET body_markdown = '![image](/api/books/alice-draft/assets/image.webp)'
            WHERE book_slug = ?
            """,
            ("alice-draft",),
        ).close()
        db.commit()

    assert alice.patch(
        "/api/admin/books/alice-draft/slug",
        json={"slug": "alice-renamed"},
    ).status_code == 403
    assert admin.patch(
        "/api/admin/books/alice-draft/slug",
        json={"slug": "existing-book"},
    ).status_code == 409
    renamed = admin.patch(
        "/api/admin/books/alice-draft/slug",
        json={"slug": "alice-renamed"},
    )
    assert renamed.status_code == 200
    assert renamed.get_json()["book"]["slug"] == "alice-renamed"

    with app.app_context():
        assert app.book_repository.get_book("alice-draft") is None
        assert app.book_repository.get_chapter("alice-renamed", 1)["title"] == "Chapter 1"
        assert app.book_repository.get_book("alice-renamed")["asset_storage_slug"] == "alice-draft"
        assert "/api/books/alice-renamed/assets/image.webp" in app.book_repository.get_chapter(
            "alice-renamed", 1
        )["body"]
        assert app.user_service.get_progress("alice", book_slug="alice-renamed") == [1]
        assert app.bookmark_service.list_chapter_ids("alice", "alice-renamed") == [1]
        enrollments = app.db_service.execute(
            "SELECT book_slug FROM book_enrollments WHERE username = ?",
            ("alice",),
        )
        assert enrollments.fetchone()["book_slug"] == "alice-renamed"
        enrollments.close()
        likes = app.db_service.execute(
            "SELECT like_count FROM book_likes WHERE book_slug = ?",
            ("alice-renamed",),
        )
        assert likes.fetchone()["like_count"] == 4
        likes.close()

    assert admin.patch(
        "/api/admin/books/alice-renamed/slug",
        json={"slug": "not valid"},
    ).status_code == 400
    assert admin.patch(
        "/api/admin/books/alice-renamed/slug",
        json={"slug": "alice-renamed"},
    ).status_code == 200
    assert admin.get("/books/alice-draft").status_code == 404


def test_delete_book_cleans_storage_records_history_and_quota(phase4_app):
    class FakeStorage:
        def __init__(self):
            self.objects = {
                "books/alice-draft/cover.webp",
                "uploads/alice/del.pdf",
            }
            self.deleted_prefixes = []

        def delete_prefix(self, prefix):
            self.deleted_prefixes.append(prefix)
            self.objects = {key for key in self.objects if not key.startswith(prefix)}
            return 1

        def object_exists(self, key):
            return key in self.objects

        def delete_object(self, key):
            self.objects.discard(key)

    class FakeDispatcher:
        def __init__(self):
            self.cancelled_job_ids = []

        def cancel_pdf_job(self, job_id):
            self.cancelled_job_ids.append(job_id)
            return True

    storage = FakeStorage()
    dispatcher = FakeDispatcher()
    phase4_app.storage_service = storage
    phase4_app.job_dispatcher = dispatcher
    bob = phase4_app.test_client()
    alice = phase4_app.test_client()
    _login(bob, "bob")
    _login(alice, "alice")

    with phase4_app.app_context():
        job = phase4_app.pdf_job_repository.create_job("alice", "uploads/alice/del.pdf", 1024)
        storage.objects.add(f"pdf-jobs/{job['job_id']}/checkpoint.json")
        phase4_app.pdf_job_repository.update_job(
            job["job_id"],
            status="extracting",
            book_slug="alice-draft",
            stage_message="Processing book",
        )
        phase4_app.db_service.execute(
            "INSERT INTO book_enrollments (username, book_slug) VALUES (?, ?)",
            ("alice", "alice-draft"),
        ).close()
        phase4_app.db_service.execute(
            "INSERT INTO book_likes (book_slug, like_count) VALUES (?, ?)",
            ("alice-draft", 1),
        ).close()
        phase4_app.db_service.execute(
            "INSERT INTO user_book_likes (username, book_slug) VALUES (?, ?)",
            ("alice", "alice-draft"),
        ).close()
        phase4_app.db_service.execute(
            "INSERT INTO chapter_progress (username, book_slug, chapter_id) VALUES (?, ?, ?)",
            ("alice", "alice-draft", 1),
        ).close()
        phase4_app.db_service.commit()
        assert phase4_app.pdf_job_repository.count_recent_jobs("alice") == 1
        assert len(phase4_app.pdf_job_repository.list_user_jobs("alice")) == 1

    assert bob.delete("/api/books/alice-draft").status_code == 403
    assert alice.delete("/api/books/alice-draft").status_code == 200
    assert alice.get("/books/alice-draft").status_code == 404
    assert storage.objects == set()
    assert "books/alice-draft/" in storage.deleted_prefixes
    assert f"pdf-jobs/{job['job_id']}/" in storage.deleted_prefixes
    assert dispatcher.cancelled_job_ids == [job["job_id"]]

    job_data = alice.get(f"/api/jobs/{job['job_id']}").get_json()
    assert job_data["book_slug"] == "alice-draft"
    assert job_data["status"] == "cancelled"
    assert job_data["stage_message"] == "Book deleted"

    with phase4_app.app_context():
        deleted_job = phase4_app.pdf_job_repository.get_job(job["job_id"])
        assert deleted_job["book_deleted"] is True
        assert phase4_app.pdf_job_repository.count_recent_jobs("alice") == 0
        assert phase4_app.pdf_job_repository.list_user_jobs("alice") == []
        for table in (
            "book_enrollments",
            "book_likes",
            "user_book_likes",
            "chapter_progress",
            "book_chapters",
        ):
            cur = phase4_app.db_service.execute(
                f"SELECT COUNT(*) AS cnt FROM {table} WHERE book_slug = ?",
                ("alice-draft",),
            )
            assert cur.fetchone()["cnt"] == 0
            cur.close()

    upload_html = alice.get("/upload?lang=en").data.decode("utf-8")
    assert "2 / 2" in upload_html
    assert job["job_id"] not in upload_html


def test_book_deletion_retries_after_partial_storage_cleanup(phase4_app):
    from app.services.storage import StorageOperationError

    class FlakyStorage:
        def __init__(self):
            self.objects = {
                "books/alice-draft/cover.webp",
                "uploads/alice/retry.pdf",
            }
            self.fail_artifact_prefix_once = True

        def delete_prefix(self, prefix):
            if prefix.startswith("pdf-jobs/") and self.fail_artifact_prefix_once:
                self.fail_artifact_prefix_once = False
                raise StorageOperationError("temporary storage failure")
            self.objects = {key for key in self.objects if not key.startswith(prefix)}
            return 1

        def object_exists(self, key):
            return key in self.objects

        def delete_object(self, key):
            self.objects.discard(key)

    phase4_app.storage_service = FlakyStorage()
    client = phase4_app.test_client()
    _login(client, "alice")
    with phase4_app.app_context():
        phase4_app.pdf_job_repository.create_job(
            "alice", "uploads/alice/retry.pdf", 1024, is_admin=True
        )
        retry_job = phase4_app.pdf_job_repository.get_job_by_storage_key(
            "uploads/alice/retry.pdf"
        )
        phase4_app.pdf_job_repository.update_job(
            retry_job["job_id"],
            status="completed",
            book_slug="alice-draft",
        )
        phase4_app.storage_service.objects.add(
            f"pdf-jobs/{retry_job['job_id']}/checkpoint.json"
        )

    failed_delete = client.delete("/api/books/alice-draft")
    assert failed_delete.status_code == 503
    with phase4_app.app_context():
        assert phase4_app.book_repository.get_book("alice-draft") is not None
        assert phase4_app.pdf_job_repository.count_recent_jobs("alice") == 0

    retried_delete = client.delete("/api/books/alice-draft")
    assert retried_delete.status_code == 200
    assert phase4_app.storage_service.objects == set()
