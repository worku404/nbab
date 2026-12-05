from __future__ import annotations

import uuid
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Optional


class JobStatus:
    UPLOADING = "uploading"
    QUEUED = "queued"
    EXTRACTING = "extracting"
    FORMATTING = "formatting"
    COMPLETED = "completed"
    FAILED = "failed"

    ACTIVE = frozenset({UPLOADING, QUEUED, EXTRACTING, FORMATTING})
    ALL = frozenset({UPLOADING, QUEUED, EXTRACTING, FORMATTING, COMPLETED, FAILED})


class PdfJobError(RuntimeError):
    code: str = "PDF_JOB_ERROR"

    def __init__(self, message: str, code: Optional[str] = None):
        super().__init__(message)
        if code:
            self.code = code


class PdfJobValidationError(PdfJobError):
    code = "INVALID_JOB_INPUT"


class UploadQuotaExceededError(PdfJobError):
    code = "QUOTA_EXCEEDED"


class ActiveJobExistsError(PdfJobError):
    code = "ACTIVE_JOB_EXISTS"


class PdfJobRepository:
    """Repository and quota policy for async PDF processing jobs."""

    MAX_FILE_SIZE_BYTES = 25 * 1024 * 1024  # 25 MB
    MAX_PAGES = 250
    DAILY_USER_LIMIT = 2

    def __init__(self, db_service: Any):
        if db_service is None:
            raise ValueError("db_service is required for PdfJobRepository.")
        self.db_service = db_service

    @staticmethod
    def _row_to_dict(row: Any) -> dict[str, Any]:
        return {
            "job_id": row["job_id"],
            "owner_username": row["owner_username"],
            "book_slug": row["book_slug"],
            "pdf_b2_key": row["pdf_b2_key"],
            "pdf_sha256": row["pdf_sha256"],
            "file_size_bytes": int(row["file_size_bytes"]),
            "page_count": int(row["page_count"]) if row["page_count"] is not None else None,
            "is_scanned": bool(row["is_scanned"]) if row["is_scanned"] is not None else None,
            "status": row["status"],
            "stage_message": row["stage_message"],
            "progress_percent": int(row["progress_percent"]),
            "error_message": row["error_message"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def validate_upload_request(
        self, owner_username: str, file_size_bytes: int, is_admin: bool = False
    ) -> None:
        if not owner_username or not owner_username.strip():
            raise PdfJobValidationError("Authentication required to upload PDFs.")
        if not isinstance(file_size_bytes, int) or file_size_bytes <= 0:
            raise PdfJobValidationError("file_size_bytes must be a positive integer.")
        if file_size_bytes > self.MAX_FILE_SIZE_BYTES:
            raise PdfJobValidationError(
                f"PDF exceeds maximum allowed size of {self.MAX_FILE_SIZE_BYTES // (1024 * 1024)} MB."
            )

        if is_admin:
            return

        if self.has_active_job(owner_username):
            raise ActiveJobExistsError(
                "You already have an active PDF processing job. Please wait for it to finish."
            )

        recent_count = self.count_recent_jobs(owner_username, hours=24)
        if recent_count >= self.DAILY_USER_LIMIT:
            raise UploadQuotaExceededError(
                f"Daily upload limit reached ({self.DAILY_USER_LIMIT} PDFs per 24 hours)."
            )

    def has_active_job(self, owner_username: str) -> bool:
        cur = self.db_service.execute(
            """
            SELECT 1 FROM pdf_jobs
            WHERE owner_username = ? AND status IN ('uploading', 'queued', 'extracting', 'formatting')
            LIMIT 1
            """,
            (owner_username.strip(),),
        )
        row = cur.fetchone()
        cur.close()
        return row is not None

    def count_recent_jobs(self, owner_username: str, hours: int = 24) -> int:
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")
        cur = self.db_service.execute(
            """
            SELECT COUNT(*) AS cnt FROM pdf_jobs
            WHERE owner_username = ? AND created_at >= ? AND status != 'failed'
            """,
            (owner_username.strip(), cutoff),
        )
        row = cur.fetchone()
        cur.close()
        return int(row["cnt"]) if row else 0

    def create_job(
        self,
        owner_username: str,
        pdf_b2_key: str,
        file_size_bytes: int,
        pdf_sha256: Optional[str] = None,
        is_admin: bool = False,
    ) -> dict[str, Any]:
        self.validate_upload_request(owner_username, file_size_bytes, is_admin=is_admin)
        if not pdf_b2_key or not pdf_b2_key.strip():
            raise PdfJobValidationError("pdf_b2_key is required.")

        job_id = str(uuid.uuid4())
        try:
            cur = self.db_service.execute(
                """
                INSERT INTO pdf_jobs (
                    job_id, owner_username, pdf_b2_key, pdf_sha256,
                    file_size_bytes, status, stage_message, progress_percent
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    owner_username.strip(),
                    pdf_b2_key.strip(),
                    pdf_sha256,
                    file_size_bytes,
                    JobStatus.UPLOADING,
                    "Waiting for PDF upload",
                    0,
                ),
            )
            cur.close()
            self.db_service.commit()
        except Exception as exc:
            self.db_service.rollback()
            raise PdfJobError(f"Failed creating PDF job: {exc}") from exc

        job = self.get_job(job_id)
        assert job is not None
        return job

    def get_job(self, job_id: str) -> Optional[dict[str, Any]]:
        if not job_id or not job_id.strip():
            return None
        cur = self.db_service.execute(
            "SELECT * FROM pdf_jobs WHERE job_id = ?", (job_id.strip(),)
        )
        row = cur.fetchone()
        cur.close()
        return self._row_to_dict(row) if row else None

    def add_event(
        self,
        job_id: str,
        event_type: str,
        stage: str,
        message: str,
        details: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        if not job_id or not job_id.strip():
            raise PdfJobValidationError("job_id is required for a job event.")
        if not event_type or not stage or not message:
            raise PdfJobValidationError("event_type, stage, and message are required.")
        try:
            encoded_details = json.dumps(details or {}, ensure_ascii=False, separators=(",", ":"))
            insert_sql = """
                INSERT INTO pdf_job_events (job_id, event_type, stage, message, details_json)
                VALUES (?, ?, ?, ?, ?)
            """
            if self.db_service.is_postgres():
                insert_sql += " RETURNING event_id"
            cur = self.db_service.execute(
                insert_sql,
                (job_id.strip(), event_type.strip(), stage.strip(), message.strip(), encoded_details),
            )
            if self.db_service.is_postgres():
                inserted = cur.fetchone()
                event_id = inserted["event_id"] if inserted else 0
            else:
                event_id = cur.lastrowid
            cur.close()
            self.db_service.commit()
        except Exception as exc:
            self.db_service.rollback()
            raise PdfJobError(f"Failed recording event for PDF job '{job_id}': {exc}") from exc
        return {
            "event_id": int(event_id),
            "job_id": job_id.strip(),
            "event_type": event_type.strip(),
            "stage": stage.strip(),
            "message": message.strip(),
            "details": details or {},
        }

    def list_events(
        self, job_id: str, after_event_id: int = 0, limit: int = 300
    ) -> list[dict[str, Any]]:
        safe_after = max(0, int(after_event_id))
        safe_limit = min(500, max(1, int(limit)))
        cur = self.db_service.execute(
            """
            SELECT event_id, job_id, event_type, stage, message, details_json, created_at
            FROM pdf_job_events
            WHERE job_id = ? AND event_id > ?
            ORDER BY event_id ASC
            LIMIT ?
            """,
            (job_id.strip(), safe_after, safe_limit),
        )
        rows = cur.fetchall()
        cur.close()
        events: list[dict[str, Any]] = []
        for row in rows:
            try:
                details = json.loads(row["details_json"] or "{}")
            except (TypeError, json.JSONDecodeError):
                details = {}
            events.append({
                "event_id": int(row["event_id"]),
                "job_id": row["job_id"],
                "event_type": row["event_type"],
                "stage": row["stage"],
                "message": row["message"],
                "details": details if isinstance(details, dict) else {},
                "created_at": str(row["created_at"]),
            })
        return events

    def get_job_by_storage_key(self, storage_key: str) -> Optional[dict[str, Any]]:
        if not storage_key or not storage_key.strip():
            raise PdfJobValidationError("storage_key is required.")
        cur = self.db_service.execute(
            "SELECT * FROM pdf_jobs WHERE pdf_b2_key = ?",
            (storage_key.strip(),),
        )
        row = cur.fetchone()
        cur.close()
        return self._row_to_dict(row) if row else None

    def list_user_jobs(self, owner_username: str, limit: int = 10) -> list[dict[str, Any]]:
        if not owner_username or not owner_username.strip():
            return []
        cur = self.db_service.execute(
            "SELECT * FROM pdf_jobs WHERE owner_username = ? ORDER BY created_at DESC LIMIT ?",
            (owner_username.strip(), limit),
        )
        rows = cur.fetchall()
        cur.close()
        return [self._row_to_dict(row) for row in rows]

    def update_job(
        self,
        job_id: str,
        status: str,
        stage_message: Optional[str] = None,
        progress_percent: Optional[int] = None,
        book_slug: Optional[str] = None,
        page_count: Optional[int] = None,
        is_scanned: Optional[bool] = None,
        error_message: Optional[str] = None,
    ) -> dict[str, Any]:
        if status not in JobStatus.ALL:
            raise PdfJobValidationError(f"Invalid job status '{status}'.")
        if progress_percent is not None and (progress_percent < 0 or progress_percent > 100):
            raise PdfJobValidationError("progress_percent must be between 0 and 100.")

        fields: dict[str, Any] = {"status": status}
        if stage_message is not None:
            fields["stage_message"] = stage_message
        if progress_percent is not None:
            fields["progress_percent"] = progress_percent
        if book_slug is not None:
            fields["book_slug"] = book_slug
        if page_count is not None:
            fields["page_count"] = page_count
        if is_scanned is not None:
            fields["is_scanned"] = 1 if is_scanned else 0
        if error_message is not None:
            fields["error_message"] = error_message

        assignments = ", ".join(f"{col} = ?" for col in fields.keys())
        params = list(fields.values()) + [job_id.strip()]

        try:
            cur = self.db_service.execute(
                f"UPDATE pdf_jobs SET {assignments}, updated_at = CURRENT_TIMESTAMP WHERE job_id = ?",
                tuple(params),
            )
            if cur.rowcount == 0:
                cur.close()
                raise PdfJobError(f"PDF job '{job_id}' not found.", code="JOB_NOT_FOUND")
            cur.close()
            self.db_service.commit()
        except PdfJobError:
            self.db_service.rollback()
            raise
        except Exception as exc:
            self.db_service.rollback()
            raise PdfJobError(f"Failed updating PDF job '{job_id}': {exc}") from exc

        updated = self.get_job(job_id)
        assert updated is not None
        return updated
