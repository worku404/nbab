from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from typing import Any, Optional
import uuid


class ProcessingMode:
    STANDARD = "standard"
    SUMMARIZE = "summarize"

    ALL = frozenset({STANDARD, SUMMARIZE})

    @classmethod
    def validate(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise PdfJobValidationError("processing_mode must be 'standard' or 'summarize'.")
        normalized = value.strip().lower()
        if normalized not in cls.ALL:
            raise PdfJobValidationError(
                f"Unsupported processing_mode '{value}'. Must be 'standard' or 'summarize'."
            )
        return normalized


class JobStatus:
    UPLOADING = "uploading"
    QUEUED = "queued"
    EXTRACTING = "extracting"
    FORMATTING = "formatting"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"
    COMPLETED = "completed"
    FAILED = "failed"

    ACTIVE = frozenset({UPLOADING, QUEUED, EXTRACTING, FORMATTING, CANCELLING})
    ALL = frozenset({UPLOADING, QUEUED, EXTRACTING, FORMATTING, CANCELLING, CANCELLED, COMPLETED, FAILED})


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
    STALE_UPLOAD_MINUTES = 20
    STALE_ACTIVE_MINUTES = 90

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
            "translate_to_amharic": bool(row["translate_to_amharic"]),
            "source_language": str(row["source_language"] or "auto"),
            "processing_mode": str(row["processing_mode"] or ProcessingMode.STANDARD),
            "book_deleted": bool(row["book_deleted"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def validate_upload_request(
        self,
        owner_username: str,
        file_size_bytes: int,
        is_admin: bool = False,
        is_pro: bool = False,
    ) -> None:
        if not owner_username or not owner_username.strip():
            raise PdfJobValidationError("Authentication required to upload PDFs.")
        if not isinstance(file_size_bytes, int) or file_size_bytes <= 0:
            raise PdfJobValidationError("file_size_bytes must be a positive integer.")

        if is_admin:
            return

        if not is_pro and file_size_bytes > self.MAX_FILE_SIZE_BYTES:
            raise PdfJobValidationError(
                f"PDF exceeds maximum allowed size of {self.MAX_FILE_SIZE_BYTES // (1024 * 1024)} MB."
            )

        if self.has_active_job(owner_username):
            raise ActiveJobExistsError(
                "You already have an active PDF processing job. Please wait for it to finish."
            )

        if is_pro:
            return

        recent_count = self.count_recent_jobs(owner_username, hours=24)
        if recent_count >= self.DAILY_USER_LIMIT:
            raise UploadQuotaExceededError(
                f"Daily upload limit reached ({self.DAILY_USER_LIMIT} PDFs per 24 hours)."
            )

    def has_active_job(self, owner_username: str) -> bool:
        """Return True if the user has a non-stale active PDF job."""
        self.reconcile_stale_jobs_for_owner(owner_username.strip())
        now = datetime.now(timezone.utc)
        upload_cutoff = (now - timedelta(minutes=self.STALE_UPLOAD_MINUTES)).strftime("%Y-%m-%d %H:%M:%S")
        active_cutoff = (now - timedelta(minutes=self.STALE_ACTIVE_MINUTES)).strftime("%Y-%m-%d %H:%M:%S")
        cur = self.db_service.execute(
            """
            SELECT 1 FROM pdf_jobs
            WHERE owner_username = ?
              AND (
                  (status = 'uploading' AND updated_at >= ?)
                  OR (status IN ('queued', 'extracting', 'formatting', 'cancelling') AND updated_at >= ?)
              )
            LIMIT 1
            """,
            (owner_username.strip(), upload_cutoff, active_cutoff),
        )
        row = cur.fetchone()
        cur.close()
        return row is not None

    def count_recent_jobs(self, owner_username: str, hours: int = 24) -> int:
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=hours)).strftime("%Y-%m-%d %H:%M:%S")
        cur = self.db_service.execute(
            """
            SELECT COUNT(*) AS cnt FROM pdf_jobs
            WHERE owner_username = ? AND created_at >= ?
              AND status != 'failed' AND book_deleted = 0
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
        is_pro: bool = False,
        translate_to_amharic: bool = False,
        source_language: str = "auto",
        processing_mode: str = ProcessingMode.STANDARD,
    ) -> dict[str, Any]:
        if not isinstance(translate_to_amharic, bool):
            raise PdfJobValidationError("translate_to_amharic must be a boolean.")
        if not isinstance(source_language, str) or source_language.strip().lower() not in {"auto", "en", "am"}:
            raise PdfJobValidationError("source_language must be 'auto', 'en', or 'am'.")
        source_language = source_language.strip().lower()
        processing_mode = ProcessingMode.validate(processing_mode)
        if source_language == "am" and translate_to_amharic:
            raise PdfJobValidationError(
                "An Amharic source cannot also request English-to-Amharic translation."
            )
        self.validate_upload_request(
            owner_username,
            file_size_bytes,
            is_admin=is_admin,
            is_pro=is_pro,
        )
        if not pdf_b2_key or not pdf_b2_key.strip():
            raise PdfJobValidationError("pdf_b2_key is required.")

        job_id = str(uuid.uuid4())
        try:
            cur = self.db_service.execute(
                """
                INSERT INTO pdf_jobs (
                    job_id, owner_username, pdf_b2_key, pdf_sha256,
                    file_size_bytes, status, stage_message, progress_percent,
                    translate_to_amharic, source_language, processing_mode
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    1 if translate_to_amharic else 0,
                    source_language,
                    processing_mode,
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

    def _reconcile_stale_job(self, job_id: str, cutoff: str) -> bool:
        """Fail a stale worker job and record its terminal event atomically."""
        error_message = (
            f"The worker has not updated this job for more than {self.STALE_ACTIVE_MINUTES} minutes. "
            "The GitHub Actions run may have timed out. Retry this job to resume from saved progress when available."
        )
        try:
            cur = self.db_service.execute(
                """
                UPDATE pdf_jobs
                SET status = 'failed',
                    stage_message = ?,
                    error_message = ?,
                    updated_at = CURRENT_TIMESTAMP
                WHERE job_id = ?
                  AND status IN ('queued', 'extracting', 'formatting')
                  AND updated_at < ?
                """,
                (
                    f"Worker status became stale after {self.STALE_ACTIVE_MINUTES} minutes",
                    error_message,
                    job_id,
                    cutoff,
                ),
            )
            updated = getattr(cur, "rowcount", 0) == 1
            cur.close()
            if not updated:
                self.db_service.rollback()
                return False

            event_cur = self.db_service.execute(
                """
                INSERT INTO pdf_job_events (
                    job_id, event_type, stage, message, details_json
                ) VALUES (?, 'job_failed', 'worker_stale', ?, ?)
                """,
                (
                    job_id,
                    error_message,
                    json.dumps(
                        {
                            "failure_kind": "stale_worker",
                            "stale_minutes": self.STALE_ACTIVE_MINUTES,
                        },
                        separators=(",", ":"),
                    ),
                ),
            )
            event_cur.close()
            self.db_service.commit()
            return True
        except Exception as exc:
            self.db_service.rollback()
            raise PdfJobError(
                f"Failed reconciling stale PDF job '{job_id}': {exc}"
            ) from exc

    def reconcile_stale_job(self, job_id: str) -> bool:
        """Reconcile one timed-out worker; callers should first authorize access."""
        clean_job_id = (job_id or "").strip()
        if not clean_job_id:
            return False
        cutoff = (
            datetime.now(timezone.utc) - timedelta(minutes=self.STALE_ACTIVE_MINUTES)
        ).strftime("%Y-%m-%d %H:%M:%S")
        cur = self.db_service.execute(
            """
            SELECT 1 FROM pdf_jobs
            WHERE job_id = ?
              AND status IN ('queued', 'extracting', 'formatting')
              AND updated_at < ?
            LIMIT 1
            """,
            (clean_job_id, cutoff),
        )
        is_stale = cur.fetchone() is not None
        cur.close()
        return self._reconcile_stale_job(clean_job_id, cutoff) if is_stale else False

    def reconcile_stale_jobs_for_owner(self, owner_username: str) -> None:
        if not owner_username:
            return
        cutoff = (
            datetime.now(timezone.utc) - timedelta(minutes=self.STALE_ACTIVE_MINUTES)
        ).strftime("%Y-%m-%d %H:%M:%S")
        cur = self.db_service.execute(
            """
            SELECT job_id FROM pdf_jobs
            WHERE owner_username = ?
              AND status IN ('queued', 'extracting', 'formatting')
              AND updated_at < ?
            """,
            (owner_username, cutoff),
        )
        stale_job_ids = [str(row["job_id"]) for row in cur.fetchall()]
        cur.close()
        for stale_job_id in stale_job_ids:
            self._reconcile_stale_job(stale_job_id, cutoff)

    def get_job(self, job_id: str) -> Optional[dict[str, Any]]:
        if not job_id or not job_id.strip():
            return None
        clean_job_id = job_id.strip()
        cur = self.db_service.execute(
            "SELECT * FROM pdf_jobs WHERE job_id = ?", (clean_job_id,)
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

    def get_latest_stage(self, job_id: str, default: str = "startup") -> str:
        """Return the most recent `stage_started` stage without hitting list_events() caps."""
        if not job_id or not job_id.strip():
            return default
        cur = self.db_service.execute(
            """
            SELECT stage FROM pdf_job_events
            WHERE job_id = ? AND event_type = 'stage_started'
            ORDER BY event_id DESC
            LIMIT 1
            """,
            (job_id.strip(),),
        )
        row = cur.fetchone()
        cur.close()
        return str(row["stage"]) if row and row["stage"] else default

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
        clean_owner = owner_username.strip()
        self.reconcile_stale_jobs_for_owner(clean_owner)
        cur = self.db_service.execute(
            """
            SELECT * FROM pdf_jobs
            WHERE owner_username = ? AND book_deleted = 0
            ORDER BY created_at DESC LIMIT ?
            """,
            (clean_owner, limit),
        )
        rows = cur.fetchall()
        cur.close()
        return [self._row_to_dict(row) for row in rows]

    def mark_book_deleted(self, book_slug: str) -> list[dict[str, Any]]:
        """Tombstone a book's jobs and cancel active workers before storage cleanup."""
        clean_slug = (book_slug or "").strip()
        if not clean_slug:
            raise PdfJobValidationError("book_slug is required.")
        try:
            cur = self.db_service.execute(
                "SELECT job_id, pdf_b2_key, status, error_message FROM pdf_jobs WHERE book_slug = ?",
                (clean_slug,),
            )
            rows = cur.fetchall()
            cur.close()
            self.db_service.execute(
                """
                UPDATE pdf_jobs
                SET book_deleted = 1,
                    status = CASE
                        WHEN status IN ('uploading', 'queued', 'extracting', 'formatting', 'cancelling')
                        THEN 'cancelled' ELSE status END,
                    stage_message = 'Book deleted',
                    error_message = CASE
                        WHEN status IN ('uploading', 'queued', 'extracting', 'formatting', 'cancelling')
                        THEN 'Associated book was deleted' ELSE error_message END,
                    updated_at = CURRENT_TIMESTAMP
                WHERE book_slug = ?
                """,
                (clean_slug,),
            ).close()
            self.db_service.commit()
            return [
                {
                    "job_id": str(row["job_id"]),
                    "pdf_b2_key": str(row["pdf_b2_key"]),
                    "needs_stop": row["status"] in JobStatus.ACTIVE
                    or (
                        row["status"] == JobStatus.CANCELLED
                        and row["error_message"] == "Associated book was deleted"
                    ),
                }
                for row in rows
            ]
        except Exception as exc:
            self.db_service.rollback()
            raise PdfJobError(f"Failed marking jobs for deleted book '{clean_slug}': {exc}") from exc

    def update_job(
        self,
        job_id: str,
        status: str,
        stage_message: Optional[str] = None,
        progress_percent: Optional[int] = None,
        book_slug: Optional[str] = None,
        page_count: Optional[int] = None,
        is_scanned: Optional[bool] = None,
        source_language: Optional[str] = None,
        error_message: Optional[str] = None,
        clear_error: bool = False,
        allow_from_failed: bool = False,
        allow_from_cancelling: bool = False,
        return_updated: bool = True,
    ) -> dict[str, Any]:
        if status not in JobStatus.ALL:
            raise PdfJobValidationError(f"Invalid job status '{status}'.")
        if progress_percent is not None and (progress_percent < 0 or progress_percent > 100):
            raise PdfJobValidationError("progress_percent must be between 0 and 100.")

        clean_job_id = job_id.strip()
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
        if source_language is not None:
            if not isinstance(source_language, str):
                raise PdfJobValidationError("source_language must be 'auto', 'en', or 'am'.")
            normalized_language = source_language.strip().lower()
            if normalized_language not in {"auto", "en", "am"}:
                raise PdfJobValidationError("source_language must be 'auto', 'en', or 'am'.")
            fields["source_language"] = normalized_language
        if error_message is not None:
            fields["error_message"] = error_message
        elif clear_error or status == JobStatus.COMPLETED:
            fields["error_message"] = None

        assignments = ", ".join(f"{col} = ?" for col in fields.keys())
        params = list(fields.values()) + [clean_job_id]
        if allow_from_cancelling:
            guard = " AND status = 'cancelling'"
        elif allow_from_failed:
            # Retry may only reopen a terminal job. Do not let the override
            # race with and overwrite a new cancellation request.
            guard = " AND status IN ('failed', 'cancelled')"
        elif status == JobStatus.CANCELLING:
            # Do not turn a job that completed between the route's read and
            # update into a permanently pending cancellation.
            guard = " AND status IN ('uploading', 'queued', 'extracting', 'formatting')"
        elif status == JobStatus.FAILED:
            guard = ""
        else:
            guard = " AND status NOT IN ('failed', 'cancelling', 'cancelled')"

        try:
            cur = self.db_service.execute(
                f"UPDATE pdf_jobs SET {assignments}, updated_at = CURRENT_TIMESTAMP WHERE job_id = ?{guard}",
                tuple(params),
            )
            affected = cur.rowcount
            cur.close()
            if affected == 0:
                self.db_service.rollback()
                existing = self.get_job(clean_job_id)
                if not existing:
                    raise PdfJobError(f"PDF job '{clean_job_id}' not found.", code="JOB_NOT_FOUND")
                if existing["status"] in {JobStatus.FAILED, JobStatus.CANCELLING, JobStatus.CANCELLED}:
                    raise PdfJobError(
                        existing.get("error_message") or "Job was cancelled.",
                        code="JOB_CANCELLED",
                    )
                raise PdfJobError(f"PDF job '{clean_job_id}' could not be updated.")
            self.db_service.commit()
        except PdfJobError:
            self.db_service.rollback()
            raise
        except Exception as exc:
            self.db_service.rollback()
            raise PdfJobError(f"Failed updating PDF job '{clean_job_id}': {exc}") from exc

        if not return_updated:
            return {"job_id": clean_job_id, **fields}

        updated = self.get_job(clean_job_id)
        assert updated is not None
        return updated
