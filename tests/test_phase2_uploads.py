import io
import json
from datetime import datetime, timedelta, timezone
from urllib.error import HTTPError

import pytest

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
from worker.run_job import _record_worker_startup_failure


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

    def put_object(self, Bucket, Key, Body, ContentType):
        self.objects[Key] = (Body, ContentType)

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise FakeS3Error("404", 404)
        return {"Body": io.BytesIO(self.objects[Key][0])}

    def head_object(self, Bucket, Key):
        if Key not in self.objects:
            raise FakeS3Error("404", 404)
        return {"ContentLength": len(self.objects[Key][0])}


class FakeDispatcher(JobDispatcher):
    def __init__(self):
        self.dispatched_job_ids: list[str] = []

    def dispatch_pdf_job(self, job_id: str) -> None:
        self.dispatched_job_ids.append(job_id)

    def cancel_pdf_job(self, job_id: str) -> bool:
        return True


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


def _fake_pdf_bytes(size_bytes: int) -> bytes:
    header = b"%PDF-1.4\n"
    if size_bytes < len(header):
        raise ValueError("size_bytes is too small for the PDF header")
    return header + b"x" * (size_bytes - len(header))


def _age_job(app, job_id: str, minutes: int) -> None:
    updated_at = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).strftime(
        "%Y-%m-%d %H:%M:%S"
    )
    with app.app_context():
        cur = app.db_service.execute(
            "UPDATE pdf_jobs SET updated_at = ? WHERE job_id = ?",
            (updated_at, job_id),
        )
        cur.close()
        app.db_service.commit()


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


def test_github_actions_dispatcher_cancels_matching_pdf_workflow():
    requests = []

    class FakeResp:
        def __init__(self, status, body=b""):
            self.status = status
            self.body = body

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return self.body

    def fake_urlopen(req, timeout):
        requests.append((req, timeout))
        if req.get_method() == "GET":
            return FakeResp(200, json.dumps({
                "workflow_runs": [{
                    "id": 123,
                    "display_title": "PDF processing job job-123",
                    "status": "in_progress",
                }]
            }).encode("utf-8"))
        return FakeResp(202)

    dispatcher = GitHubActionsDispatcher(
        config_loader=lambda: GitHubActionsConfig(token="ghp_test", repo="owner/repo"),
        urlopen_fn=fake_urlopen,
    )

    assert dispatcher.cancel_pdf_job("job-123") is True
    assert [request.get_method() for request, _ in requests] == ["GET", "POST"]
    assert requests[0][0].full_url.endswith("/actions/workflows/process-pdf.yml/runs?branch=main&per_page=100")
    assert requests[1][0].full_url.endswith("/actions/runs/123/cancel")
    assert all(timeout == dispatcher.REQUEST_TIMEOUT_SECONDS for _, timeout in requests)


def test_worker_startup_failure_updates_job_status_and_cancellation(phase2_app):
    app, _, _ = phase2_app
    client = app.test_client()
    _login(client, "alice")

    failed_job_id = client.post(
        "/api/uploads/presign",
        json={"filename": "missing-groq.pdf", "file_size_bytes": 1024, "content_type": "application/pdf"},
    ).get_json()["job_id"]
    with app.app_context():
        app.pdf_job_repository.update_job(failed_job_id, status=JobStatus.QUEUED)
        _record_worker_startup_failure(
            app, failed_job_id, RuntimeError("Missing Groq API keys.")
        )
        failed_job = app.pdf_job_repository.get_job(failed_job_id)
        failed_events = app.pdf_job_repository.list_events(failed_job_id)

    cancelled_job_id = client.post(
        "/api/uploads/presign",
        json={"filename": "cancelled.pdf", "file_size_bytes": 1024, "content_type": "application/pdf"},
    ).get_json()["job_id"]
    with app.app_context():
        app.pdf_job_repository.update_job(cancelled_job_id, status=JobStatus.CANCELLING)
        _record_worker_startup_failure(
            app, cancelled_job_id, RuntimeError("Worker stopped during startup.")
        )
        cancelled_job = app.pdf_job_repository.get_job(cancelled_job_id)

    assert failed_job["status"] == JobStatus.FAILED
    assert failed_job["error_message"] == "Missing Groq API keys."
    assert failed_events[-1]["event_type"] == "job_failed"
    assert cancelled_job["status"] == JobStatus.CANCELLED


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
    assert b"Language-aware processing" in user_resp.data
    assert b"Amharic PDFs are cleaned in Amharic" in user_resp.data
    assert b"Private by default" in user_resp.data
    assert b"2 / 2" in user_resp.data


def test_account_menu_truncates_long_username_only_in_menu(phase2_app):
    app, _, _ = phase2_app
    username = "veryverylarge"
    with app.app_context():
        assert app.user_service.create_user(username, "pw") is True

    client = app.test_client()
    _login(client, username)
    response = client.get("/upload")

    assert response.status_code == 200
    assert response.data.count(b"veryv...") == 2
    assert username.encode() not in response.data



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


def test_pro_upload_policy_enforces_plan_limits_and_active_job(phase2_app):
    app, _, _ = phase2_app
    with app.app_context():
        assert app.pro_service.grant_pro("alice", granted_by="admin_user") is True

    client = app.test_client()
    _login(client, "alice")

    upload_page = client.get("/upload?lang=en").data
    assert b"Up to 50 MB and 400 pages" in upload_page
    assert b"10 / 10" in upload_page
    assert b'data-max-bytes="52428800"' in upload_page

    oversized = client.post(
        "/api/uploads/presign",
        json={
            "filename": "too-large.pdf",
            "file_size_bytes": PdfJobRepository.PRO_MAX_FILE_SIZE_BYTES + 1,
            "content_type": "application/pdf",
        },
    )
    assert oversized.status_code == 400

    for index in range(4):
        response = client.post(
            "/api/uploads/presign",
            json={
                "filename": f"large-{index}.pdf",
                "file_size_bytes": PdfJobRepository.PRO_MAX_FILE_SIZE_BYTES,
                "content_type": "application/pdf",
            },
        )
        assert response.status_code == 200
        assert response.get_json()["max_size_bytes"] == PdfJobRepository.PRO_MAX_FILE_SIZE_BYTES
        assert response.get_json()["max_pages"] == PdfJobRepository.PRO_MAX_PAGES
        with app.app_context():
            app.pdf_job_repository.update_job(
                response.get_json()["job_id"], status=JobStatus.COMPLETED
            )

    active = client.post(
        "/api/uploads/presign",
        json={
            "filename": "active.pdf",
            "file_size_bytes": 1024,
            "content_type": "application/pdf",
        },
    )
    assert active.status_code == 200
    still_active = client.post(
        "/api/uploads/presign",
        json={
            "filename": "blocked-concurrent.pdf",
            "file_size_bytes": 1024,
            "content_type": "application/pdf",
        },
    )
    assert still_active.status_code == 409


def test_pro_upload_daily_quota_is_ten_per_24_hours(phase2_app):
    app, _, _ = phase2_app
    with app.app_context():
        assert app.pro_service.grant_pro("alice", granted_by="admin_user") is True

    client = app.test_client()
    _login(client, "alice")

    for index in range(PdfJobRepository.PRO_DAILY_USER_LIMIT):
        response = client.post(
            "/api/uploads/presign",
            json={
                "filename": f"daily-{index}.pdf",
                "file_size_bytes": 1024,
                "content_type": "application/pdf",
            },
        )
        assert response.status_code == 200
        with app.app_context():
            app.pdf_job_repository.update_job(
                response.get_json()["job_id"], status=JobStatus.COMPLETED
            )

    exhausted = client.post(
        "/api/uploads/presign",
        json={
            "filename": "daily-over-limit.pdf",
            "file_size_bytes": 1024,
            "content_type": "application/pdf",
        },
    )
    assert exhausted.status_code == 429


def test_upload_url_can_be_refreshed_only_while_owned_job_is_uploading(phase2_app):
    app, fake_s3, _ = phase2_app
    alice = app.test_client()
    bob = app.test_client()
    _login(alice, "alice")
    _login(bob, "bob")

    created = alice.post(
        "/api/uploads/presign",
        json={
            "filename": "book.pdf",
            "file_size_bytes": 2048,
            "content_type": "application/pdf",
        },
    )
    assert created.status_code == 200
    job_id = created.get_json()["job_id"]
    object_key = created.get_json()["pdf_b2_key"]

    assert bob.post(f"/api/uploads/{job_id}/presign").status_code == 404
    refreshed = alice.post(f"/api/uploads/{job_id}/presign")
    assert refreshed.status_code == 200
    assert refreshed.get_json()["job_id"] == job_id
    assert refreshed.get_json()["pdf_b2_key"] == object_key
    assert refreshed.get_json()["upload_url"].startswith("https://s3.example/")

    fake_s3.objects[object_key] = (_fake_pdf_bytes(2048), "application/pdf")
    assert alice.post(
        f"/api/uploads/{job_id}/start",
        json={"filename": "book.pdf"},
    ).status_code == 202
    status = alice.get(f"/api/jobs/{job_id}?include_events=false").get_json()
    assert status["events"] == []
    assert alice.post(f"/api/uploads/{job_id}/presign").status_code == 409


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
    size_mismatch_resp = alice_client.post(f"/api/uploads/{job_id}/start")
    assert size_mismatch_resp.status_code == 400
    assert "does not match" in size_mismatch_resp.get_json()["error"]

    fake_s3.objects[b2_key] = (_fake_pdf_bytes(2048), "application/pdf")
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
    fake_s3.objects[presign2["pdf_b2_key"]] = (
        _fake_pdf_bytes(2048), "application/pdf"
    )
    fail_resp = alice_client.post(f"/api/uploads/{presign2['job_id']}/start")
    assert fail_resp.status_code == 503
    assert alice_client.get(f"/api/jobs/{presign2['job_id']}").get_json()["status"] == "failed"


def test_db_book_cover_and_asset_proxy_enforces_privacy_and_safe_paths(phase2_app):
    app, _, _ = phase2_app
    from PIL import Image

    image_output = io.BytesIO()
    Image.new("RGB", (900, 1200), "navy").save(image_output, format="WEBP")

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
        app.storage_service._get_client().objects[
            "books/alice-draft-book/cover.webp"
        ] = (image_output.getvalue(), "image/webp")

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

    # Alice (owner) & Admin receive optimized image bytes with private caching.
    for cl in (alice, admin):
        cover_resp = cl.get("/books/alice-draft-book/cover")
        assert cover_resp.status_code == 200
        assert cover_resp.mimetype == "image/webp"
        assert "private" in cover_resp.headers["Cache-Control"]

        asset_resp = cl.get("/api/books/alice-draft-book/assets/fig1.webp")
        assert asset_resp.status_code == 302
        assert "books/alice-draft-book/images/fig1.webp" in asset_resp.headers["Location"]
        assert "private" in asset_resp.headers["Cache-Control"]

    thumb_resp = alice.get("/books/alice-draft-book/cover?size=thumb")
    assert thumb_resp.status_code == 200
    assert thumb_resp.mimetype == "image/webp"
    assert "books/alice-draft-book/cover-thumb.webp" in app.storage_service._get_client().objects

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
    assert cancel_resp.status_code == 202
    assert cancel_resp.get_json()["status"] == "cancelled"

    # Cancelling again returns 409
    assert alice.post(f"/api/jobs/{job_id}/cancel").status_code == 409

    # Alice can immediately start a new upload
    next_resp = alice.post(
        "/api/uploads/presign",
        json={"filename": "next.pdf", "file_size_bytes": 1024, "content_type": "application/pdf"},
    )
    assert next_resp.status_code == 200


def test_cancel_retries_existing_cancelling_job(phase2_app):
    app, _, _ = phase2_app
    client = app.test_client()
    _login(client, "alice")
    job_id = client.post(
        "/api/uploads/presign",
        json={"filename": "stuck-cancel.pdf", "file_size_bytes": 1024, "content_type": "application/pdf"},
    ).get_json()["job_id"]

    with app.app_context():
        app.pdf_job_repository.update_job(
            job_id,
            status=JobStatus.CANCELLING,
            stage_message="Cancellation requested",
        )

    response = client.post(f"/api/jobs/{job_id}/cancel")

    assert response.status_code == 202
    assert response.get_json()["status"] == JobStatus.CANCELLED
    assert response.get_json()["cancellation_complete"] is True


def test_cancel_failure_is_reported_and_job_is_failed(phase2_app):
    app, _, _ = phase2_app
    client = app.test_client()
    _login(client, "alice")
    job_id = client.post(
        "/api/uploads/presign",
        json={"filename": "cancel-error.pdf", "file_size_bytes": 1024, "content_type": "application/pdf"},
    ).get_json()["job_id"]

    def fail_cancel(_job_id):
        raise DispatcherError("GitHub Actions cancellation failed with HTTP 403.")

    app.job_dispatcher.cancel_pdf_job = fail_cancel
    response = client.post(f"/api/jobs/{job_id}/cancel")

    assert response.status_code == 503
    assert "HTTP 403" in response.get_json()["error"]
    with app.app_context():
        job = app.pdf_job_repository.get_job(job_id)
    assert job["status"] == JobStatus.FAILED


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
    size_mismatch_retry = alice.post(f"/api/jobs/{job_id}/retry")
    assert size_mismatch_retry.status_code == 400
    assert "does not match" in size_mismatch_retry.get_json()["error"]

    fake_s3.objects[b2_key] = (_fake_pdf_bytes(1024), "application/pdf")
    retry_resp = alice.post(f"/api/jobs/{job_id}/retry")
    assert retry_resp.status_code == 202
    assert retry_resp.get_json()["status"] == "queued"
    assert job_id in fake_dispatcher.dispatched_job_ids


def test_job_notifications_endpoint_requires_auth_and_returns_user_jobs(phase2_app):
    app, _, _ = phase2_app
    guest = app.test_client()
    alice = app.test_client()
    _login(alice, "alice")

    guest_response = guest.get("/api/jobs/notifications")
    assert guest_response.status_code == 401
    assert guest_response.headers["Cache-Control"] == "no-store"

    alice.post(
        "/api/uploads/presign",
        json={"filename": "notify.pdf", "file_size_bytes": 1024, "content_type": "application/pdf"},
    )
    resp = alice.get("/api/jobs/notifications")
    assert resp.status_code == 200
    assert resp.headers["Cache-Control"] == "no-store"
    payload = resp.get_json()
    assert payload["has_active"] is True
    assert len(payload["jobs"]) == 1


def test_stale_worker_is_failed_on_status_page_api_and_notifications(phase2_app):
    app, _, _ = phase2_app
    alice = app.test_client()
    _login(alice, "alice")
    job_id = alice.post(
        "/api/uploads/presign",
        json={"filename": "timed-out.pdf", "file_size_bytes": 1024, "content_type": "application/pdf"},
    ).get_json()["job_id"]

    with app.app_context():
        app.pdf_job_repository.update_job(job_id, status=JobStatus.FORMATTING)
    _age_job(app, job_id, PdfJobRepository.STALE_ACTIVE_MINUTES + 1)

    # Worker-internal reads must stay side-effect-free; only user-facing status
    # requests reconcile stale jobs.
    with app.app_context():
        assert app.pdf_job_repository.get_job(job_id)["status"] == JobStatus.FORMATTING

    status_response = alice.get(f"/api/jobs/{job_id}")
    assert status_response.status_code == 200
    status_payload = status_response.get_json()
    assert status_payload["status"] == JobStatus.FAILED
    assert "not updated" in status_payload["error_message"]
    assert "Retry this job" in status_payload["error_message"]

    page_response = alice.get(f"/jobs/{job_id}")
    assert page_response.status_code == 200
    assert b'data-job-status="failed"' in page_response.data
    assert b"Worker status became stale" in page_response.data

    notifications = alice.get("/api/jobs/notifications")
    assert notifications.status_code == 200
    notification_payload = notifications.get_json()
    assert notification_payload["has_active"] is False
    assert notification_payload["jobs"][0]["status"] == JobStatus.FAILED
    assert "Retry this job" in notification_payload["jobs"][0]["error_message"]

    with app.app_context():
        failure_events = [
            event for event in app.pdf_job_repository.list_events(job_id)
            if event["event_type"] == "job_failed"
        ]
    assert len(failure_events) == 1
    assert failure_events[0]["stage"] == "worker_stale"


def test_fresh_worker_and_stale_upload_or_cancellation_are_not_reconciled(phase2_app):
    app, _, _ = phase2_app
    alice = app.test_client()
    _login(alice, "alice")
    fresh_job_id = alice.post(
        "/api/uploads/presign",
        json={"filename": "fresh.pdf", "file_size_bytes": 1024, "content_type": "application/pdf"},
    ).get_json()["job_id"]

    with app.app_context():
        app.pdf_job_repository.update_job(fresh_job_id, status=JobStatus.FORMATTING)
        uploading_job = app.pdf_job_repository.create_job(
            "alice", "uploads/alice/old-upload.pdf", 1024, is_admin=True
        )
        cancelling_job = app.pdf_job_repository.create_job(
            "alice", "uploads/alice/old-cancellation.pdf", 1024, is_admin=True
        )
        app.pdf_job_repository.update_job(
            cancelling_job["job_id"], status=JobStatus.CANCELLING
        )

    _age_job(app, uploading_job["job_id"], PdfJobRepository.STALE_ACTIVE_MINUTES + 1)
    _age_job(app, cancelling_job["job_id"], PdfJobRepository.STALE_ACTIVE_MINUTES + 1)

    fresh_response = alice.get(f"/api/jobs/{fresh_job_id}")
    assert fresh_response.status_code == 200
    assert fresh_response.get_json()["status"] == JobStatus.FORMATTING

    with app.app_context():
        assert app.pdf_job_repository.get_job(uploading_job["job_id"])["status"] == JobStatus.UPLOADING
        assert app.pdf_job_repository.get_job(cancelling_job["job_id"])["status"] == JobStatus.CANCELLING
        assert app.pdf_job_repository.list_events(uploading_job["job_id"]) == []
        assert app.pdf_job_repository.list_events(cancelling_job["job_id"]) == []


def test_admin_has_unlimited_upload_size_and_ui_reflects_it(phase2_app):
    app, _, _ = phase2_app
    admin = app.test_client()
    _login(admin, "admin_user")

    upload_page = admin.get("/upload?lang=en")
    assert upload_page.status_code == 200
    html = upload_page.data.decode("utf-8")
    assert 'data-max-bytes=""' in html
    assert "Unlimited size and pages" in html
    assert "25 MB" not in html

    presign = admin.post(
        "/api/uploads/presign",
        json={
            "filename": "large-book.pdf",
            "content_type": "application/pdf",
            "file_size_bytes": PdfJobRepository.MAX_FILE_SIZE_BYTES + 10_000_000,
        },
    )
    assert presign.status_code == 200
    payload = presign.get_json()
    assert payload["max_size_bytes"] is None
