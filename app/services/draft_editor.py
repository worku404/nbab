"""Draft editing, cover replacement, review submission, and cascading book deletion."""

from __future__ import annotations

import logging
import os
from typing import Any, Optional
import uuid

from app.services.book_access import (
    BookAccessError,
    BookAccessPolicy,
    BookNotFoundError,
    BookRepositoryError,
)
from app.services.dispatcher import DispatcherConfigError, DispatcherError
from app.services.image_optimizer import ImageOptimizationError, optimize_cover_variants
from app.services.pdf_jobs import PdfJobError
from app.services.storage import StorageConfigurationError, StorageOperationError


logger = logging.getLogger(__name__)


def _cover_variant_key(cover_key: str, size: str) -> str:
    directory, filename = os.path.split(cover_key)
    stem, _ = os.path.splitext(filename)
    if stem.endswith('-display'):
        stem = stem[:-len('-display')]
    variant_name = f'{stem}-{size}.webp'
    return f'{directory}/{variant_name}' if directory else variant_name


class DraftEditorError(RuntimeError):
    """Structured error raised by DraftEditorService with an HTTP status code."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


class DraftEditorService:
    """Coordinates draft mutations, cover asset updates, and book deletion."""

    MAX_COVER_BYTES = 5 * 1024 * 1024

    def __init__(
        self,
        *,
        book_repository: Any,
        pdf_job_repository: Any,
        storage_service: Any,
        job_dispatcher: Any,
    ):
        if book_repository is None:
            raise ValueError("book_repository is required for DraftEditorService.")
        if pdf_job_repository is None:
            raise ValueError("pdf_job_repository is required for DraftEditorService.")
        self.book_repository = book_repository
        self.pdf_job_repository = pdf_job_repository
        self.storage_service = storage_service
        self.job_dispatcher = job_dispatcher

    def update_metadata(
        self,
        slug: str,
        *,
        actor_username: str,
        is_admin: bool = False,
        **updates: Any,
    ) -> dict[str, Any]:
        return self.book_repository.update_book_metadata(
            slug,
            actor_username=actor_username,
            is_admin=is_admin,
            **updates,
        )

    def update_chapter(
        self,
        slug: str,
        chapter_id: int,
        *,
        actor_username: str,
        title: str,
        body_markdown: Optional[str] = None,
        is_admin: bool = False,
        language: Optional[str] = None,
    ) -> dict[str, Any]:
        if body_markdown is None:
            return self.book_repository.update_chapter_title(
                slug,
                chapter_id,
                actor_username=actor_username,
                title=title,
                is_admin=is_admin,
                language=language,
            )
        return self.book_repository.update_chapter(
            slug,
            chapter_id,
            actor_username=actor_username,
            title=title,
            body_markdown=body_markdown,
            is_admin=is_admin,
            language=language,
        )

    def delete_chapter(
        self,
        slug: str,
        chapter_id: int,
        *,
        actor_username: str,
        is_admin: bool = False,
    ) -> None:
        self.book_repository.delete_chapter(
            slug,
            chapter_id,
            actor_username=actor_username,
            is_admin=is_admin,
        )

    def submit_for_review(
        self,
        slug: str,
        *,
        actor_username: str,
        is_admin: bool = False,
    ) -> dict[str, Any]:
        return self.book_repository.request_public_review(
            slug,
            actor_username=actor_username,
            is_admin=is_admin,
        )

    def replace_cover(
        self,
        slug: str,
        *,
        actor_username: str,
        image_bytes: bytes,
        is_admin: bool = False,
        storage_service: Any = None,
    ) -> dict[str, Any]:
        storage = storage_service if storage_service is not None else self.storage_service
        book = self.book_repository.get_book(slug)
        if not book:
            raise BookNotFoundError(f"Book '{slug}' not found.")
        if not BookAccessPolicy.can_edit(book, actor_username, is_admin=is_admin):
            raise BookAccessError("You do not have permission to edit this book.")

        if len(image_bytes) > self.MAX_COVER_BYTES:
            raise DraftEditorError("Cover images must be 5 MB or smaller.", status_code=413)

        image_formats = (
            (b"\x89PNG\r\n\x1a\n", "png", "image/png"),
            (b"\xff\xd8\xff", "jpg", "image/jpeg"),
        )
        image_type = next(
            (item for item in image_formats if image_bytes.startswith(item[0])),
            None,
        )
        if (
            image_type is None
            and len(image_bytes) >= 12
            and image_bytes[:4] == b"RIFF"
            and image_bytes[8:12] == b"WEBP"
        ):
            image_type = ("", "webp", "image/webp")
        if image_type is None:
            raise DraftEditorError("Use a valid PNG, JPEG, or WebP image.", status_code=400)

        try:
            variants = optimize_cover_variants(image_bytes)
        except ImageOptimizationError as exc:
            raise DraftEditorError(str(exc), status_code=400) from exc

        cover_base = f"books/{slug}/cover-{uuid.uuid4().hex}"
        new_key = f"{cover_base}-display.webp"
        thumb_key = f"{cover_base}-thumb.webp"
        uploaded_keys: list[str] = []
        try:
            storage.upload_bytes(new_key, variants["display"], "image/webp")
            uploaded_keys.append(new_key)
            storage.upload_bytes(thumb_key, variants["thumb"], "image/webp")
            uploaded_keys.append(thumb_key)
            updated = self.book_repository.update_book_metadata(
                slug,
                actor_username=actor_username,
                is_admin=is_admin,
                cover_key=new_key,
            )
        except (BookNotFoundError, BookAccessError, BookRepositoryError):
            self._rollback_keys(storage, uploaded_keys)
            raise
        except (StorageConfigurationError, StorageOperationError) as exc:
            self._rollback_keys(storage, uploaded_keys)
            raise DraftEditorError(str(exc), status_code=503) from exc

        old_key = book.get("cover_key")
        if old_key and old_key != new_key:
            old_variant_keys = {
                str(old_key),
                _cover_variant_key(str(old_key), "display"),
                _cover_variant_key(str(old_key), "thumb"),
            }
            for key in old_variant_keys:
                try:
                    if storage.object_exists(key):
                        storage.delete_object(key)
                except (StorageConfigurationError, StorageOperationError):
                    logger.warning("Could not remove replaced cover asset: slug=%s key=%s", slug, key)

        return updated

    def delete_book(
        self,
        slug: str,
        *,
        actor_username: str,
        is_admin: bool = False,
        storage_service: Any = None,
        job_dispatcher: Any = None,
    ) -> None:
        storage = storage_service if storage_service is not None else self.storage_service
        dispatcher = job_dispatcher if job_dispatcher is not None else self.job_dispatcher
        book = self.book_repository.get_book(slug)
        if not book:
            raise BookNotFoundError(f"Book '{slug}' not found.")
        if not BookAccessPolicy.can_edit(book, actor_username, is_admin=is_admin):
            raise BookAccessError("You do not have permission to delete this book.")

        try:
            jobs = self.pdf_job_repository.mark_book_deleted(slug)
        except PdfJobError as exc:
            logger.exception("Could not mark jobs for deleted book %s", slug)
            raise DraftEditorError(str(exc), status_code=503) from exc

        for job in jobs:
            if job["needs_stop"]:
                try:
                    dispatcher.cancel_pdf_job(job["job_id"])
                except (DispatcherConfigError, DispatcherError) as exc:
                    logger.exception(
                        "Could not stop PDF worker %s for deleted book %s", job["job_id"], slug
                    )
                    raise DraftEditorError(
                        f"Could not confirm the PDF worker stopped. Retry deletion to finish cleanup: {exc}",
                        status_code=503,
                    ) from exc

        try:
            asset_slug = book.get("asset_storage_slug") or slug
            storage.delete_prefix(f"books/{asset_slug}/")
            if asset_slug != slug:
                storage.delete_prefix(f"books/{slug}/")
            for job in jobs:
                pdf_key = job["pdf_b2_key"]
                if storage.object_exists(pdf_key):
                    storage.delete_object(pdf_key)
                storage.delete_prefix(f"pdf-jobs/{job['job_id']}/")
        except (StorageConfigurationError, StorageOperationError) as exc:
            logger.exception("Storage cleanup failed for deleted book %s", slug)
            raise DraftEditorError(
                f"Book storage cleanup is incomplete. Retry deletion to finish cleanup: {exc}",
                status_code=503,
            ) from exc

        self.book_repository.delete_book(
            slug,
            actor_username=actor_username,
            is_admin=is_admin,
        )

    @staticmethod
    def _rollback_keys(storage: Any, keys: list[str]) -> None:
        for key in keys:
            try:
                storage.delete_object(key)
            except (StorageConfigurationError, StorageOperationError):
                logger.warning("Could not roll back cover upload: key=%s", key)
