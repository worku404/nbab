"""Tests for per-chapter book summarization mode, prompts, routes, and API validation."""

from __future__ import annotations

import logging
import pytest

from app import create_app
from app.services.pdf_jobs import PdfJobValidationError, ProcessingMode
from worker.chapters.chapter_response_validation import validate_chunk_response
from worker.language_detection import LANGUAGE_ENGLISH
from worker.prompts import structured_chunk_messages
from worker.prompts.summarization import rich_formatting_policy, summarization_policy
from worker.toc_detector import TocEntry


class _FakeStorage:
    def create_presigned_upload_url(self, object_key: str, content_type: str, expires_in: int = 900) -> str:
        return f"https://example.invalid/upload/{object_key}"


def _sample_entries() -> list[TocEntry]:
    return [
        TocEntry(index=1, label="Chapter 1", title="Foundations", page_hint=1, skip=False, source_pdf_page=1),
        TocEntry(index=2, label="Chapter 2", title="Advanced Patterns", page_hint=12, skip=False, source_pdf_page=12),
    ]


def test_processing_mode_validation_accepts_supported_and_rejects_invalid():
    assert ProcessingMode.validate("standard") == "standard"
    assert ProcessingMode.validate("  SUMMARIZE ") == "summarize"
    for bad in ("", "unknown", "brief", None, 123, True):
        with pytest.raises(PdfJobValidationError):
            ProcessingMode.validate(bad)


def test_summarize_prompt_includes_callouts_and_excludes_latex():
    sys_standard, _ = structured_chunk_messages(
        chunk_md="<!-- page 1 -->\nSome chapter content.",
        open_index=1,
        window_entries=_sample_entries(),
        chunk_index=0,
        total_chunks=2,
        language_mode=LANGUAGE_ENGLISH,
        source_mode="native",
        processing_mode=ProcessingMode.STANDARD,
    )
    assert "CHAPTER SUMMARIZATION" not in sys_standard
    assert "[!WARNING]" not in sys_standard

    sys_summarize, _ = structured_chunk_messages(
        chunk_md="<!-- page 1 -->\nSome chapter content.",
        open_index=1,
        window_entries=_sample_entries(),
        chunk_index=0,
        total_chunks=2,
        language_mode=LANGUAGE_ENGLISH,
        source_mode="native",
        processing_mode=ProcessingMode.SUMMARIZE,
    )
    assert "CHAPTER SUMMARIZATION & REWRITING POLICY" in sys_summarize
    assert "NEVER summarize the whole book or multiple chapters into one chapter" in sys_summarize
    for marker in ("[!NOTE]", "[!TIP]", "[!IMPORTANT]", "[!WARNING]", "[!CAUTION]"):
        assert marker in sys_summarize
    assert "Do NOT force all formatting elements into every response" in sys_summarize
    assert "latex" not in rich_formatting_policy().lower()
    assert "latex" not in summarization_policy().lower()

    with pytest.raises(PdfJobValidationError):
        structured_chunk_messages(
            chunk_md="<!-- page 1 -->\nText",
            open_index=1,
            window_entries=_sample_entries(),
            chunk_index=0,
            total_chunks=1,
            language_mode=LANGUAGE_ENGLISH,
            source_mode="native",
            processing_mode="invalid",
        )


def test_validate_chunk_response_keeps_chapters_separate_without_coverage_warning_in_summarize(caplog):
    entries = _sample_entries()
    source_chunk = "<!-- page 1 -->\n" + ("word " * 120)
    response = {
        "segments": [
            {
                "chapter_index": 1,
                "title": "Foundations",
                "source_start": "word word",
                "markdown": "> [!TIP]\n> Core takeaway for chapter one.",
            },
            {
                "chapter_index": 2,
                "title": "Advanced Patterns",
                "source_start": "word word",
                "markdown": "> [!IMPORTANT]\n> Core takeaway for chapter two.",
            },
        ]
    }
    with caplog.at_level(logging.WARNING, logger="worker.chapters.chapter_response_validation"):
        segments = validate_chunk_response(
            result=response,
            chunk_md=source_chunk,
            open_index=1,
            window_entries=entries,
            all_toc_entries=entries,
            seen_indices=set(),
            processing_mode=ProcessingMode.SUMMARIZE,
        )
    assert [s.chapter_index for s in segments] == [1, 2]
    assert not any("coverage outside advisory range" in rec.message for rec in caplog.records)


def test_upload_and_summarize_routes_and_presign_api(tmp_path, monkeypatch):
    db_path = tmp_path / "summarize.db"
    monkeypatch.setenv("PDF_RUNTIME", "local")
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    monkeypatch.setenv("LOCAL_DATABASE_PATH", str(db_path))
    monkeypatch.setenv("LOCAL_STORAGE_ROOT", str(tmp_path / "storage"))
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "DATABASE_PATH": str(db_path),
            "DATABASE_URL": "",
        }
    )
    app.storage_service = _FakeStorage()
    with app.app_context():
        app.user_service.create_user("reader", "secret")

    client = app.test_client()
    with client.session_transaction() as sess:
        sess["username"] = "reader"

    upload_html = client.get("/upload?lang=en").data.decode("utf-8")
    assert 'data-processing-mode="standard"' in upload_html
    assert 'id="upload-alternate-mode-btn"' in upload_html
    assert 'data-processing-mode="summarize"' in upload_html
    assert 'href="/summarize"' not in upload_html

    summarize_html = client.get("/summarize?lang=en").data.decode("utf-8")
    assert 'data-processing-mode="summarize"' in summarize_html
    assert 'id="upload-alternate-mode-btn"' in summarize_html
    assert 'data-processing-mode="standard"' in summarize_html
    assert 'href="/upload"' not in summarize_html

    bad_resp = client.post(
        "/api/uploads/presign",
        json={
            "filename": "book.pdf",
            "content_type": "application/pdf",
            "file_size_bytes": 1024,
            "processing_mode": "invalid",
        },
    )
    assert bad_resp.status_code == 400

    ok_resp = client.post(
        "/api/uploads/presign",
        json={
            "filename": "book.pdf",
            "content_type": "application/pdf",
            "file_size_bytes": 1024,
            "processing_mode": "summarize",
        },
    )
    assert ok_resp.status_code == 200
    job_id = ok_resp.get_json()["job_id"]
    with app.app_context():
        job = app.pdf_job_repository.get_job(job_id)
        assert job["processing_mode"] == "summarize"
