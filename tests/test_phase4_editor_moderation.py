import pytest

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

    # Admin sees pending book in queue
    queue_resp = admin.get("/admin/moderation")
    assert queue_resp.status_code == 200
    assert b"alice-draft" in queue_resp.data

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


def test_delete_book_requires_owner_or_admin(phase4_app):
    bob = phase4_app.test_client()
    alice = phase4_app.test_client()
    _login(bob, "bob")
    _login(alice, "alice")

    with phase4_app.app_context():
        job = phase4_app.pdf_job_repository.create_job("alice", "uploads/alice/del.pdf", 1024)
        phase4_app.pdf_job_repository.update_job(
            job["job_id"],
            status="completed",
            book_slug="alice-draft",
            stage_message="Ready for draft review",
        )

    assert bob.delete("/api/books/alice-draft").status_code == 403
    assert alice.delete("/api/books/alice-draft").status_code == 200
    assert alice.get("/books/alice-draft").status_code == 404

    job_data = alice.get(f"/api/jobs/{job['job_id']}").get_json()
    assert job_data["book_slug"] is None
    assert job_data["stage_message"] == "Book deleted"
