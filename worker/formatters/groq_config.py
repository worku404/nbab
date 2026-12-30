"""Validated environment configuration for the English-only Groq formatter."""

from __future__ import annotations

from dataclasses import dataclass
import os
from typing import Mapping, Optional

from worker.formatters.formatter_settings import DEFAULT_API_TIMEOUT_SECONDS
from worker.formatters.groq_errors import GroqConfigError


DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
DEFAULT_GROQ_API_BASE_URL = "https://api.groq.com"
DEFAULT_TIMEOUT_SECONDS = DEFAULT_API_TIMEOUT_SECONDS
DEFAULT_MAX_COMPLETION_TOKENS = 8192
DEFAULT_TPM_LIMIT = 8000
DEFAULT_TPM_SAFETY_MARGIN = 512
MIN_REQUEST_COMPLETION_TOKENS = 256
MIN_STRUCTURED_COMPLETION_TOKENS = 1536
STRUCTURED_MAX_COMPLETION_TOKENS = 4096
DEFAULT_MAX_RETRY_WINDOW_SECONDS = 10 * 60

KEY_ENV_NAMES = (
    "GROQ_API_KEY",
    "GROQ_API1_KEY",
    "GROQ_API2_KEY",
    "GROQ_API3_KEY",
    "GROQ_API4_KEY",
    "GROQ_API5_KEY",
    "GROQ_API6_KEY",
    "GROQ_API7_KEY",
    "GROQ_API8_KEY",
    "GROQ_API9_KEY",
    "GROQ_API10_KEY",
)


def _parse_int_env(
    source: Mapping[str, str],
    name: str,
    default: int,
    *,
    min_value: int | None = None,
    min_error: str | None = None,
) -> int:
    raw = (source.get(name) or "").strip()
    if not raw:
        return default
    if not raw.isdigit():
        raise GroqConfigError(f"Invalid {name}: {raw!r}. Expected a non-negative integer.")
    value = int(raw)
    if min_value is not None and value < min_value:
        raise GroqConfigError(min_error or f"{name} must be at least {min_value}.")
    return value


@dataclass(frozen=True)
class GroqConfig:
    """Validated Groq configuration loaded from environment variables."""

    api_keys: tuple[str, ...]
    api_key_names: tuple[str, ...]
    model: str = DEFAULT_GROQ_MODEL
    api_base_url: str = DEFAULT_GROQ_API_BASE_URL
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS
    max_retry_window_seconds: int = DEFAULT_MAX_RETRY_WINDOW_SECONDS
    max_completion_tokens: int = DEFAULT_MAX_COMPLETION_TOKENS
    tpm_limit: int = DEFAULT_TPM_LIMIT
    tpm_safety_margin: int = DEFAULT_TPM_SAFETY_MARGIN
    diagnostics_enabled: bool = False

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "GroqConfig":
        source = env if env is not None else os.environ
        keys: list[str] = []
        names: list[str] = []
        for name in KEY_ENV_NAMES:
            value = (source.get(name) or "").strip()
            if value and value not in keys:
                keys.append(value)
                names.append(name)
        if not keys:
            expected = ", ".join(KEY_ENV_NAMES)
            raise GroqConfigError(
                f"Missing Groq API keys. Configure at least one of: {expected}."
            )

        model = (source.get("GROQ_MODEL") or DEFAULT_GROQ_MODEL).strip()
        if not model:
            raise GroqConfigError("GROQ_MODEL cannot be empty.")

        timeout = _parse_int_env(
            source, "GROQ_TIMEOUT_SECONDS", DEFAULT_TIMEOUT_SECONDS, min_value=15
        )
        max_retry_window = _parse_int_env(
            source,
            "GROQ_MAX_RETRY_WINDOW_SECONDS",
            DEFAULT_MAX_RETRY_WINDOW_SECONDS,
            min_value=1,
            min_error="Invalid GROQ_MAX_RETRY_WINDOW_SECONDS: must be a positive integer.",
        )
        max_tokens = _parse_int_env(
            source,
            "GROQ_MAX_COMPLETION_TOKENS",
            DEFAULT_MAX_COMPLETION_TOKENS,
            min_value=1024,
        )
        tpm_limit = _parse_int_env(
            source,
            "GROQ_TPM_LIMIT",
            DEFAULT_TPM_LIMIT,
            min_value=MIN_REQUEST_COMPLETION_TOKENS + 1,
            min_error="GROQ_TPM_LIMIT must exceed 256 tokens.",
        )
        tpm_safety_margin = _parse_int_env(
            source, "GROQ_TPM_SAFETY_MARGIN", DEFAULT_TPM_SAFETY_MARGIN, min_value=0
        )
        if tpm_safety_margin >= tpm_limit:
            raise GroqConfigError("GROQ_TPM_SAFETY_MARGIN must be below GROQ_TPM_LIMIT.")

        api_base_url = (
            source.get("GROQ_API_BASE_URL") or DEFAULT_GROQ_API_BASE_URL
        ).strip().rstrip("/")
        # Normalize legacy /openai/v1 values because the Groq SDK appends it automatically.
        if api_base_url.lower().endswith("/openai/v1"):
            api_base_url = api_base_url[: -len("/openai/v1")]
        if not api_base_url:
            raise GroqConfigError("GROQ_API_BASE_URL cannot be empty.")

        diagnostics = (
            (source.get("PDF_RUNTIME") or "").strip().lower() == "local"
            or (source.get("GROQ_DIAGNOSTICS") or "").strip().lower()
            in {"1", "true", "yes", "on"}
        )
        return cls(
            api_keys=tuple(keys),
            api_key_names=tuple(names),
            model=model,
            api_base_url=api_base_url,
            timeout_seconds=timeout,
            max_retry_window_seconds=max_retry_window,
            max_completion_tokens=max_tokens,
            tpm_limit=tpm_limit,
            tpm_safety_margin=tpm_safety_margin,
            diagnostics_enabled=diagnostics,
        )
