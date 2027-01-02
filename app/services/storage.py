from __future__ import annotations

import os
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Optional


class StorageError(RuntimeError):
    """Base error for object storage failures."""

    code: str = "STORAGE_ERROR"

    def __init__(self, message: str, code: Optional[str] = None):
        super().__init__(message)
        if code:
            self.code = code


class StorageConfigurationError(StorageError):
    """Raised when required S3 / Backblaze B2 configuration is missing or invalid."""

    code = "STORAGE_CONFIG_MISSING"


class StorageOperationError(StorageError):
    """Raised when an S3 / Backblaze B2 API operation fails."""

    code = "STORAGE_OP_FAILED"


@dataclass(frozen=True)
class B2S3Config:
    """Validated S3-compatible Backblaze B2 configuration."""

    bucket: str
    endpoint_url: str
    region: str
    access_key_id: str
    secret_access_key: str

    @classmethod
    def from_env(cls, env: Optional[dict[str, str]] = None) -> "B2S3Config":
        """
        Loads and validates required Backblaze B2 S3 settings from environment variables.
        Fails fast if any required key is missing or blank.
        """
        source = env if env is not None else os.environ
        required_map = {
            "S3_BUCKET": "bucket",
            "S3_ENDPOINT_URL": "endpoint_url",
            "S3_REGION": "region",
            "ACCESS_KEY_ID": "access_key_id",
            "SECRET_ACCESS_KEY": "secret_access_key",
        }
        missing: list[str] = []
        values: dict[str, str] = {}
        for env_name, field_name in required_map.items():
            raw = source.get(env_name)
            if not raw or not raw.strip():
                missing.append(env_name)
            else:
                values[field_name] = raw.strip()

        if missing:
            raise StorageConfigurationError(
                f"Missing required storage environment variable(s): {', '.join(missing)}"
            )

        if not values["endpoint_url"].startswith(("https://", "http://")):
            raise StorageConfigurationError(
                "S3_ENDPOINT_URL must start with https:// or http://"
            )

        return cls(**values)


class ObjectStorage(ABC):
    """Abstract object storage contract for PDFs, covers, and inline book images."""

    @abstractmethod
    def create_presigned_upload_url(
        self, object_key: str, content_type: str, expires_in: int = 900
    ) -> str:
        """Generates a pre-signed PUT URL for direct browser upload."""

    @abstractmethod
    def create_presigned_download_url(
        self, object_key: str, expires_in: int = 3600
    ) -> str:
        """Generates a pre-signed GET URL for reading private/protected objects."""

    @abstractmethod
    def upload_bytes(self, object_key: str, data: bytes, content_type: str) -> None:
        """Uploads raw bytes to the given object key."""

    @abstractmethod
    def download_bytes(self, object_key: str) -> bytes:
        """Downloads raw bytes for the given object key."""

    @abstractmethod
    def delete_object(self, object_key: str) -> None:
        """Deletes an object by key."""

    @abstractmethod
    def delete_prefix(self, prefix: str) -> int:
        """Deletes all objects matching `prefix` and returns the deleted count."""

    @abstractmethod
    def object_exists(self, object_key: str) -> bool:
        """Returns True if the object key exists in storage."""

    @abstractmethod
    def get_object_size(self, object_key: str) -> int | None:
        """Returns the object's size in bytes, or None when it does not exist."""

    def list_object_keys(self, prefix: str) -> set[str] | None:
        """List keys under a prefix when the backend supports efficient listing."""
        return None

    @abstractmethod
    def configure_cors(self, allowed_origins: list[str]) -> None:
        """Applies CORS rules allowing direct browser PUT/GET uploads."""


class B2StorageService(ObjectStorage):
    """Backblaze B2 S3-compatible ObjectStorage implementation using boto3."""

    def __init__(
        self,
        config: Optional[B2S3Config] = None,
        client_factory: Optional[Any] = None,
    ):
        self._config = config
        self._client_factory = client_factory
        self._client: Optional[Any] = None

    @property
    def config(self) -> B2S3Config:
        if self._config is None:
            self._config = B2S3Config.from_env()
        return self._config

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client

        cfg = self.config
        if self._client_factory is not None:
            self._client = self._client_factory(cfg)
            return self._client

        import boto3
        from botocore.config import Config

        self._client = boto3.client(
            "s3",
            endpoint_url=cfg.endpoint_url,
            region_name=cfg.region,
            aws_access_key_id=cfg.access_key_id,
            aws_secret_access_key=cfg.secret_access_key,
            config=Config(
                signature_version="s3v4",
                connect_timeout=5,
                read_timeout=15,
                retries={"max_attempts": 2, "mode": "standard"},
            ),
        )
        return self._client

    @staticmethod
    def _validate_key(object_key: str) -> str:
        if not object_key or not object_key.strip():
            raise StorageOperationError("Object key cannot be empty.", code="INVALID_KEY")
        clean = object_key.strip().lstrip("/")
        if ".." in clean.split("/"):
            raise StorageOperationError("Invalid object key traversal.", code="INVALID_KEY")
        return clean

    def create_presigned_upload_url(
        self, object_key: str, content_type: str, expires_in: int = 900
    ) -> str:
        key = self._validate_key(object_key)
        if not content_type or not content_type.strip():
            raise StorageOperationError("content_type is required.", code="INVALID_CONTENT_TYPE")
        if expires_in <= 0 or expires_in > 3600:
            raise StorageOperationError("expires_in must be between 1 and 3600 seconds.", code="INVALID_EXPIRY")

        client = self._get_client()
        try:
            return client.generate_presigned_url(
                "put_object",
                Params={
                    "Bucket": self.config.bucket,
                    "Key": key,
                    "ContentType": content_type.strip(),
                },
                ExpiresIn=expires_in,
            )
        except Exception as exc:
            raise StorageOperationError(
                f"Failed to generate upload URL for '{key}': {exc}"
            ) from exc

    def create_presigned_download_url(
        self, object_key: str, expires_in: int = 3600
    ) -> str:
        key = self._validate_key(object_key)
        if expires_in <= 0 or expires_in > 86400:
            raise StorageOperationError("expires_in must be between 1 and 86400 seconds.", code="INVALID_EXPIRY")

        client = self._get_client()
        try:
            return client.generate_presigned_url(
                "get_object",
                Params={"Bucket": self.config.bucket, "Key": key},
                ExpiresIn=expires_in,
            )
        except Exception as exc:
            raise StorageOperationError(
                f"Failed to generate download URL for '{key}': {exc}"
            ) from exc

    def upload_bytes(self, object_key: str, data: bytes, content_type: str) -> None:
        key = self._validate_key(object_key)
        if data is None:
            raise StorageOperationError("data cannot be None.", code="INVALID_DATA")
        if not content_type or not content_type.strip():
            raise StorageOperationError("content_type is required.", code="INVALID_CONTENT_TYPE")

        client = self._get_client()
        try:
            client.put_object(
                Bucket=self.config.bucket,
                Key=key,
                Body=data,
                ContentType=content_type.strip(),
            )
        except Exception as exc:
            raise StorageOperationError(
                f"Failed to upload '{key}': {exc}"
            ) from exc

    def download_bytes(self, object_key: str) -> bytes:
        key = self._validate_key(object_key)
        client = self._get_client()
        try:
            resp = client.get_object(Bucket=self.config.bucket, Key=key)
            return resp["Body"].read()
        except Exception as exc:
            raise StorageOperationError(
                f"Failed to download '{key}': {exc}"
            ) from exc

    def delete_object(self, object_key: str) -> None:
        key = self._validate_key(object_key)
        client = self._get_client()
        try:
            client.delete_object(Bucket=self.config.bucket, Key=key)
        except Exception as exc:
            raise StorageOperationError(
                f"Failed to delete '{key}': {exc}"
            ) from exc

    def delete_prefix(self, prefix: str) -> int:
        clean_prefix = self._validate_key(prefix)
        client = self._get_client()
        deleted = 0
        try:
            paginator = client.get_paginator("list_objects_v2")
            for page in paginator.paginate(Bucket=self.config.bucket, Prefix=clean_prefix):
                for obj in page.get("Contents", []):
                    obj_key = obj.get("Key")
                    if obj_key:
                        client.delete_object(Bucket=self.config.bucket, Key=obj_key)
                        deleted += 1
            return deleted
        except Exception as exc:
            raise StorageOperationError(
                f"Failed to delete objects under '{clean_prefix}': {exc}"
            ) from exc

    def object_exists(self, object_key: str) -> bool:
        key = self._validate_key(object_key)
        client = self._get_client()
        try:
            client.head_object(Bucket=self.config.bucket, Key=key)
            return True
        except Exception as exc:
            response = getattr(exc, "response", None)
            if isinstance(response, dict):
                status = response.get("ResponseMetadata", {}).get("HTTPStatusCode")
                code = str(response.get("Error", {}).get("Code", ""))
                if status == 404 or code in ("404", "NoSuchKey", "NotFound"):
                    return False
            raise StorageOperationError(
                f"Failed to check existence of '{key}': {exc}"
            ) from exc

    def get_object_size(self, object_key: str) -> int | None:
        key = self._validate_key(object_key)
        client = self._get_client()
        try:
            response = client.head_object(Bucket=self.config.bucket, Key=key)
            size_bytes = response.get("ContentLength")
            if isinstance(size_bytes, bool) or not isinstance(size_bytes, int) or size_bytes < 0:
                raise StorageOperationError(
                    f"Storage returned an invalid size for '{key}'.",
                    code="INVALID_OBJECT_SIZE",
                )
            return size_bytes
        except Exception as exc:
            response = getattr(exc, "response", None)
            if isinstance(response, dict):
                status = response.get("ResponseMetadata", {}).get("HTTPStatusCode")
                code = str(response.get("Error", {}).get("Code", ""))
                if status == 404 or code in ("404", "NoSuchKey", "NotFound"):
                    return None
            if isinstance(exc, StorageOperationError):
                raise
            raise StorageOperationError(
                f"Failed to get size of '{key}': {exc}"
            ) from exc

    def list_object_keys(self, prefix: str) -> set[str]:
        clean_prefix = self._validate_key(prefix)
        client = self._get_client()
        keys: set[str] = set()
        continuation_token: Optional[str] = None
        try:
            while True:
                params: dict[str, Any] = {
                    "Bucket": self.config.bucket,
                    "Prefix": clean_prefix,
                    "MaxKeys": 1000,
                }
                if continuation_token:
                    params["ContinuationToken"] = continuation_token
                response = client.list_objects_v2(**params)
                keys.update(
                    item["Key"]
                    for item in response.get("Contents", [])
                    if isinstance(item.get("Key"), str)
                )
                if not response.get("IsTruncated"):
                    return keys
                continuation_token = response.get("NextContinuationToken")
                if not continuation_token:
                    raise StorageOperationError(
                        f"B2 returned a truncated listing without a continuation token for '{clean_prefix}'."
                    )
        except StorageOperationError:
            raise
        except Exception as exc:
            raise StorageOperationError(
                f"Failed to list objects under '{clean_prefix}': {exc}"
            ) from exc

    def configure_cors(self, allowed_origins: list[str]) -> None:
        if not allowed_origins:
            raise StorageOperationError("allowed_origins cannot be empty.", code="INVALID_CORS")
        client = self._get_client()
        try:
            client.put_bucket_cors(
                Bucket=self.config.bucket,
                CORSConfiguration={
                    "CORSRules": [
                        {
                            "AllowedHeaders": ["*"],
                            "AllowedMethods": ["GET", "PUT", "HEAD"],
                            "AllowedOrigins": allowed_origins,
                            "ExposeHeaders": ["ETag"],
                            "MaxAgeSeconds": 3600,
                        }
                    ]
                },
            )
        except Exception as exc:
            raise StorageOperationError(
                f"Failed to configure bucket CORS: {exc}"
            ) from exc
