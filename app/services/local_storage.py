from __future__ import annotations

import shutil
from pathlib import Path
from flask import url_for

from app.services.storage import ObjectStorage, StorageOperationError


class LocalFileStorage(ObjectStorage):
    """Filesystem-backed object storage for explicitly selected local development."""

    def __init__(self, storage_root: Path):
        if not storage_root.is_absolute():
            raise ValueError("storage_root must be an absolute path.")
        self._storage_root = storage_root

    @staticmethod
    def _validate_key(object_key: str) -> str:
        if not isinstance(object_key, str) or not object_key.strip():
            raise StorageOperationError("Object key cannot be empty.", code="INVALID_KEY")
        clean = object_key.strip().lstrip("/")
        parts = clean.split("/")
        if any(part in {"", ".", ".."} for part in parts):
            raise StorageOperationError("Invalid object key traversal.", code="INVALID_KEY")
        return clean

    def path_for_key(self, object_key: str) -> Path:
        key = self._validate_key(object_key)
        path = (self._storage_root / Path(*key.split("/"))).resolve()
        try:
            path.relative_to(self._storage_root)
        except ValueError as exc:
            raise StorageOperationError("Invalid object key traversal.", code="INVALID_KEY") from exc
        return path

    def create_presigned_upload_url(
        self, object_key: str, content_type: str, expires_in: int = 900
    ) -> str:
        key = self._validate_key(object_key)
        if content_type.strip().lower() != "application/pdf":
            raise StorageOperationError("content_type must be application/pdf.", code="INVALID_CONTENT_TYPE")
        if expires_in <= 0:
            raise StorageOperationError("expires_in must be positive.", code="INVALID_EXPIRY")
        return url_for("main.local_pdf_upload", object_key=key)

    def create_presigned_download_url(self, object_key: str, expires_in: int = 3600) -> str:
        raise StorageOperationError(
            "Local storage files must be served through an authorized book route.",
            code="LOCAL_DOWNLOAD_ROUTE_REQUIRED",
        )

    def upload_bytes(self, object_key: str, data: bytes, content_type: str) -> None:
        if not isinstance(data, bytes):
            raise StorageOperationError("data must be bytes.", code="INVALID_DATA")
        if not content_type or not content_type.strip():
            raise StorageOperationError("content_type is required.", code="INVALID_CONTENT_TYPE")
        path = self.path_for_key(object_key)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        except OSError as exc:
            raise StorageOperationError(f"Failed to write local object '{object_key}': {exc}") from exc

    def download_bytes(self, object_key: str) -> bytes:
        path = self.path_for_key(object_key)
        if not path.is_file():
            raise StorageOperationError(f"Object '{object_key}' does not exist.", code="OBJECT_NOT_FOUND")
        try:
            return path.read_bytes()
        except OSError as exc:
            raise StorageOperationError(f"Failed to read local object '{object_key}': {exc}") from exc

    def delete_object(self, object_key: str) -> None:
        path = self.path_for_key(object_key)
        if not path.is_file():
            raise StorageOperationError(f"Object '{object_key}' does not exist.", code="OBJECT_NOT_FOUND")
        try:
            path.unlink()
        except OSError as exc:
            raise StorageOperationError(f"Failed to delete local object '{object_key}': {exc}") from exc

    def delete_prefix(self, prefix: str) -> int:
        if not isinstance(prefix, str):
            raise StorageOperationError("Object prefix must be a string.", code="INVALID_PREFIX")
        path = self.path_for_key(prefix.strip().rstrip("/"))
        if not path.exists():
            return 0
        if not path.is_dir():
            raise StorageOperationError(f"Object prefix '{prefix}' is not a directory.", code="INVALID_PREFIX")
        try:
            deleted = sum(1 for item in path.rglob("*") if item.is_file())
            shutil.rmtree(path)
            return deleted
        except OSError as exc:
            raise StorageOperationError(f"Failed to delete local prefix '{prefix}': {exc}") from exc

    def object_exists(self, object_key: str) -> bool:
        try:
            return self.path_for_key(object_key).is_file()
        except OSError as exc:
            raise StorageOperationError(
                f"Failed to check local object '{object_key}': {exc}"
            ) from exc

    def get_object_size(self, object_key: str) -> int | None:
        path = self.path_for_key(object_key)
        try:
            return path.stat().st_size if path.is_file() else None
        except OSError as exc:
            raise StorageOperationError(
                f"Failed to get size of local object '{object_key}': {exc}"
            ) from exc

    def configure_cors(self, allowed_origins: list[str]) -> None:
        raise StorageOperationError(
            "CORS configuration is only available for remote object storage.",
            code="LOCAL_CORS_UNSUPPORTED",
        )
