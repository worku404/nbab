import io
import json
import pytest
from urllib.error import HTTPError

from app import create_app
from app.services.dispatcher import (
    DispatcherConfigError,
    DispatcherError,
    GitHubActionsConfig,
    GitHubActionsDispatcher,
    JobDispatcher,
)
from app.services.pdf_jobs import JobStatus, PdfJobRepository
from app.services.storage import B2S3Config, B2StorageService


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

    def generate_presigned_url(self, operation, Params, ExpiresIn):
        return f"https://s3.example/{Params['Bucket']}/{Params['Key']}?op={operation}&exp={ExpiresIn}"

    def head_object(self, Bucket, Key):
        if Key not in self.objects:
            raise FakeS3Error("404", 404)
        return {"ContentLength": len(self.objects[Key][0])}


class FakeDispatcher(JobDispatcher):
    def __init__(self):
        self.dispatched_job_ids: list[str] = []

    def dispatch_pdf_job(self, job_id: str) -> None:
        self.dispatched_job_ids.append(job_id)


@pytest.fixture()
def phase2_app(tmp_path, monkeypatch):
    monkeypatch.delenv("NEON_DB", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("ADMIN_USERNAMES", "admin_user")

    db_file = tmp_path / "phase2.db"
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "DATABASE_PATH": str(db_file),
        }
    )

    fake_s3 = FakeS3Client()
    app.storage_service = B2StorageService(
        config=B2S3Config(
            bucket="test-bucket",
            endpoint_url="https://s3.us-east-005.backblazeb2.com",
            region="us-east-005",
            access_key_id="key",
            secret_access_key="secret",
        ),
        client_factory=lambda _cfg: fake_s3,
    )
    fake_dispatcher = FakeDispatcher()
    app.job_dispatcher = fake_dispatcher

    with app.app_context():
        app.user_service.create_user("alice", "pw1")
        app.user_service.create_user("bob", "pw2")
        app.user_service.create_user("admin_user", "pw3")

    return app, fake_s3, fake_dispatcher


def _login(client, username: str) -> None:
    with client.session_transaction() as sess:
        sess["username"] = username


def test_github_actions_config_fails_fast(monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_REPO", raising=False)

    with pytest.raises(DispatcherConfigError, match="GITHUB_ACTIONS_TOKEN"):
        GitHubActionsConfig.from_env()

    monkeypatch.setenv("GITHUB_ACTIONS_TOKEN", "ghp_test")
    with pytest.raises(DispatcherConfigError, match="GITHUB_REPO"):
        GitHubActionsConfig.from_env()

    monkeypatch.setenv("GITHUB_REPO", "invalid-repo")
    with pytest.raises(DispatcherConfigError, match="owner/repo"):
        GitHubActionsConfig.from_env()


def test_github_actions_dispatcher_sends_request_and_handles_http_error():
    captured = {}

    class FakeResp:
        status = 204

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(req, timeout):
        captured["url"] = req.full_url
        captured["timeout"] = timeout
        captured["body"] = json.loads(req.data.decode("utf-8"))
        return FakeResp()

    dispatcher = GitHubActionsDispatcher(
        config_loader=lambda: GitHubActionsConfig(
            token="ghp_test",
            repo="owner/repo",
            workflow_id="process-pdf.yml",
            ref="main",
        ),
        urlopen_fn=fake_urlopen,
    )
    dispatcher.dispatch_pdf_job("job-123")
    assert captured["url"] == "https://api.github.com/repos/owner/repo/actions/workflows/process-pdf.yml/dispatches"
    assert captured["timeout"] == 15
    assert captured["body"] == {"ref": "main", "inputs": {"job_id": "job-123"}}

    def failing_urlopen(req, timeout):
        raise HTTPError(req.full_url, 403, "Forbidden", {}, io.BytesIO(b""))

    failing_dispatcher = GitHubActionsDispatcher(
        config_loader=lambda: GitHubActionsConfig(token="ghp_test", repo="owner/repo"),
        urlopen_fn=failing_urlopen,
    )
    with pytest.raises(DispatcherError, match="HTTP 403"):
        failing_dispatcher.dispatch_pdf_job("job-123")


def test_upload_page_renders_for_guest_and_user(phase2_app):
    app, _, _ = phase2_app
    client = app.test_client()

    guest_resp = client.get("/upload")
    assert guest_resp.status_code == 200
    assert b"Sign in to upload" in guest_resp.data

    _login(client, "alice")
    user_resp = client.get("/upload")
    assert user_resp.status_code == 200
    assert b"pdf-upload-form" in user_resp.data
    assert b"2 / 2" in user_resp.data


def test_presign_validation_and_quota(phase2_app):
    app, _, _ = phase2_app
    client = app.test_client()

    assert client.post("/api/uploads/presign", json={}).status_code == 401

    _login(client, "alice")

    bad_ext = client.post(
        "/api/uploads/presign",
        json={"filename": "notes.txt", "file_size_bytes": 100, "content_type": "application/pdf"},
    )
    assert bad_ext.status_code == 400

    bad_size = client.post(
        "/api/uploads/presign",
        json={
            "filename": "book.pdf",
            "file_size_bytes": PdfJobRepository.MAX_FILE_SIZE_BYTES + 1,
            "content_type": "application/pdf",
        },
    )
    assert bad_size.status_code == 400

    bad_sha = client.post(
        "/api/uploads/presign",
        json={
            "filename": "book.pdf",
            "file_size_bytes": 1024,
            "content_type": "application/pdf",
            "sha256": "not-hex",
        },
    )
    assert bad_sha.status_code == 400

    r1 = client.post(
        "/api/uploads/presign",
        json={"filename": "book1.pdf", "file_size_bytes": 1024, "content_type": "application/pdf"},
    )
    assert r1.status_code == 200
    job1_id = r1.get_json()["job_id"]

    with app.app_context():
        app.pdf_job_repository.update_job(job1_id, status=JobStatus.COMPLETED)

    r2 = client.post(
        "/api/uploads/presign",
        json={"filename": "book2.pdf", "file_size_bytes": 1024, "content_type": "application/pdf"},
    )
    assert r2.status_code == 200
    job2_id = r2.get_json()["job_id"]

    with app.app_context():
        app.pdf_job_repository.update_job(job2_id, status=JobStatus.COMPLETED)

    r3 = client.post(
        "/api/uploads/presign",
        json={"filename": "book3.pdf", "file_size_bytes": 1024, "content_type": "application/pdf"},
    )
    assert r3.status_code == 429


def test_start_upload_requires_b2_object_and_valid_dispatcher(phase2_app, monkeypatch):
    app, fake_s3, fake_dispatcher = phase2_app
    alice_client = app.test_client()
    bob_client = app.test_client()

    _login(alice_client, "alice")
    _login(bob_client, "bob")

    presign = alice_client.post(
        "/api/uploads/presign",
        json={"filename": "book.pdf", "file_size_bytes": 2048, "content_type": "application/pdf"},
    )
    data = presign.get_json()
    job_id = data["job_id"]
    b2_key = data["pdf_b2_key"]

    # Bob cannot start Alice's job
    assert bob_client.post(f"/api/uploads/{job_id}/start").status_code == 404

    # Missing file in B2 fails loudly
    missing_resp = alice_client.post(f"/api/uploads/{job_id}/start")
    assert missing_resp.status_code == 400

    # Put fake PDF in B2, then test successful dispatch
    fake_s3.objects[b2_key] = (b"%PDF-1.4\n", "application/pdf")
    ok_resp = alice_client.post(f"/api/uploads/{job_id}/start")
    assert ok_resp.status_code == 202
    assert fake_dispatcher.dispatched_job_ids == [job_id]

    # Status API & HTML accessible to Alice and admin, hidden from Bob
    assert alice_client.get(f"/api/jobs/{job_id}").status_code == 200
    assert alice_client.get(f"/jobs/{job_id}").status_code == 200
    assert bob_client.get(f"/api/jobs/{job_id}").status_code == 404
    assert bob_client.get(f"/jobs/{job_id}").status_code == 404

    # Missing GitHub Actions config fails loudly with 503 and marks job failed
    monkeypatch.delenv("GITHUB_ACTIONS_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_REPO", raising=False)
    app.job_dispatcher = GitHubActionsDispatcher()
    with app.app_context():
        app.pdf_job_repository.update_job(job_id, status=JobStatus.COMPLETED)

    presign2 = alice_client.post(
        "/api/uploads/presign",
        json={"filename": "book2.pdf", "file_size_bytes": 2048, "content_type": "application/pdf"},
    ).get_json()
    fake_s3.objects[presign2["pdf_b2_key"]] = (b"%PDF-1.4\n", "application/pdf")
    fail_resp = alice_client.post(f"/api/uploads/{presign2['job_id']}/start")
    assert fail_resp.status_code == 503
    assert alice_client.get(f"/api/jobs/{presign2['job_id']}").get_json()["status"] == "failed"


def test_db_book_cover_and_asset_proxy_enforces_privacy_and_safe_paths(phase2_app):
    app, _, _ = phase2_app
    with app.app_context():
        app.book_repository.create_book(
            slug="alice-draft-book",
            owner_username="alice",
            title_en="Alice Draft",
            title_am="የአሊስ ረቂቅ",
            cover_key="books/alice-draft-book/cover.webp",
            status="draft",
            languages=["am"],
        )

    guest = app.test_client()
    bob = app.test_client()
    alice = app.test_client()
    admin = app.test_client()
    _login(bob, "bob")
    _login(alice, "alice")
    _login(admin, "admin_user")

    # Guest & Bob blocked from private draft cover and inline asset
    assert guest.get("/books/alice-draft-book/cover").status_code == 404
    assert bob.get("/books/alice-draft-book/cover").status_code == 404
    assert guest.get("/api/books/alice-draft-book/assets/fig1.webp").status_code == 404
    assert bob.get("/api/books/alice-draft-book/assets/fig1.webp").status_code == 404

    # Alice (owner) & Admin get 302 pre-signed B2 URLs with private cache headers
    for cl in (alice, admin):
        cover_resp = cl.get("/books/alice-draft-book/cover")
        assert cover_resp.status_code == 302
        assert "books/alice-draft-book/cover.webp" in cover_resp.headers["Location"]
        assert "private" in cover_resp.headers["Cache-Control"]

        asset_resp = cl.get("/api/books/alice-draft-book/assets/fig1.webp")
        assert asset_resp.status_code == 302
        assert "books/alice-draft-book/images/fig1.webp" in asset_resp.headers["Location"]
        assert "private" in asset_resp.headers["Cache-Control"]

    # Path traversal and disallowed extensions rejected with 400
    assert alice.get("/api/books/alice-draft-book/assets/..%2Fsecret.webp").status_code == 400
    assert alice.get("/api/books/alice-draft-book/assets/sub/fig1.webp").status_code == 400
    assert alice.get("/api/books/alice-draft-book/assets/script.svg").status_code == 400


def test_cancel_active_job_unblocks_user_and_enforces_ownership(phase2_app):
    app, _, _ = phase2_app
    guest = app.test_client()
    alice = app.test_client()
    bob = app.test_client()
    _login(alice, "alice")
    _login(bob, "bob")

    job_id = alice.post(
        "/api/uploads/presign",
        json={"filename": "stuck.pdf", "file_size_bytes": 1024, "content_type": "application/pdf"},
    ).get_json()["job_id"]

    assert guest.post(f"/api/jobs/{job_id}/cancel").status_code == 401
    assert bob.post(f"/api/jobs/{job_id}/cancel").status_code == 404

    cancel_resp = alice.post(f"/api/jobs/{job_id}/cancel")
    assert cancel_resp.status_code == 200
    assert cancel_resp.get_json()["status"] == "failed"

    # Cancelling again returns 409
    assert alice.post(f"/api/jobs/{job_id}/cancel").status_code == 409

    # Alice can immediately start a new upload
    next_resp = alice.post(
        "/api/uploads/presign",
        json={"filename": "next.pdf", "file_size_bytes": 1024, "content_type": "application/pdf"},
    )
    assert next_resp.status_code == 200


def test_retry_failed_job_reuses_b2_object_and_dispatches(phase2_app):
    app, fake_s3, fake_dispatcher = phase2_app
    guest = app.test_client()
    alice = app.test_client()
    bob = app.test_client()
    _login(alice, "alice")
    _login(bob, "bob")

    presign = alice.post(
        "/api/uploads/presign",
        json={"filename": "retry.pdf", "file_size_bytes": 1024, "content_type": "application/pdf"},
    ).get_json()
    job_id = presign["job_id"]
    b2_key = presign["pdf_b2_key"]

    # Cannot retry an active job
    assert alice.post(f"/api/jobs/{job_id}/retry").status_code == 409

    # Mark failed, check auth/ownership/missing-B2
    with app.app_context():
        app.pdf_job_repository.update_job(job_id, status=JobStatus.FAILED, error_message="503")

    assert guest.post(f"/api/jobs/{job_id}/retry").status_code == 401
    assert bob.post(f"/api/jobs/{job_id}/retry").status_code == 404
    assert alice.post(f"/api/jobs/{job_id}/retry").status_code == 400

    # Put PDF in B2 -> retry succeeds with 202
    fake_s3.objects[b2_key] = (b"%PDF-1.4\n", "application/pdf")
    retry_resp = alice.post(f"/api/jobs/{job_id}/retry")
    assert retry_resp.status_code == 202
    assert retry_resp.get_json()["status"] == "queued"
    assert job_id in fake_dispatcher.dispatched_job_ids


def test_job_notifications_endpoint_requires_auth_and_returns_user_jobs(phase2_app):
    app, _, _ = phase2_app
    guest = app.test_client()
    alice = app.test_client()
    _login(alice, "alice")

    assert guest.get("/api/jobs/notifications").status_code == 401

    alice.post(
        "/api/uploads/presign",
        json={"filename": "notify.pdf", "file_size_bytes": 1024, "content_type": "application/pdf"},
    )
    resp = alice.get("/api/jobs/notifications")
    assert resp.status_code == 200
    payload = resp.get_json()
    assert payload["has_active"] is True
    assert len(payload["jobs"]) == 1
