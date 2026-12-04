from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


class RuntimeConfigurationError(RuntimeError):
    """Raised when local/remote runtime selection is invalid."""


@dataclass(frozen=True)
class RuntimeConfig:
    mode: str
    database_path: Path | None
    storage_root: Path | None

    @classmethod
    def from_env(cls) -> "RuntimeConfig":
        mode = os.environ.get("PDF_RUNTIME", "remote").strip().lower()
        if mode not in {"remote", "local"}:
            raise RuntimeConfigurationError(
                "PDF_RUNTIME must be either 'remote' or 'local'."
            )
        if mode == "remote":
            return cls(mode="remote", database_path=None, storage_root=None)

        database_path = cls._required_path("LOCAL_DATABASE_PATH")
        storage_root = cls._required_path("LOCAL_STORAGE_ROOT")
        if database_path == storage_root or storage_root in database_path.parents:
            raise RuntimeConfigurationError(
                "LOCAL_DATABASE_PATH must be outside LOCAL_STORAGE_ROOT."
            )
        return cls(mode="local", database_path=database_path, storage_root=storage_root)

    @staticmethod
    def _required_path(name: str) -> Path:
        raw = os.environ.get(name)
        if raw is None or not raw.strip():
            raise RuntimeConfigurationError(f"Missing required environment variable: {name}")
        return Path(raw.strip()).expanduser().resolve()
