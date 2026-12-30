"""Validated environment configuration for the Gemini provider."""

from __future__ import annotations

from dataclasses import dataclass
import os
from typing import Mapping, Optional

from worker.formatters.formatter_settings import DEFAULT_API_TIMEOUT_SECONDS
from worker.providers.gemini.errors import GeminiConfigError

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
DEFAULT_GEMINI_FALLBACK_MODEL = "gemini-3.1-flash-lite"
DEFAULT_TIMEOUT_SECONDS = DEFAULT_API_TIMEOUT_SECONDS
DEFAULT_MAX_OUTPUT_TOKENS = 8192
MAX_RETRY_WINDOW_SECONDS = 30 * 60

KEY_ENV_NAMES = (
    "GEMINI_API_KEY",
    "API1_KEY",
    "API2_KEY",
    "API3_KEY",
    "API4_KEY",
    "API5_KEY",
    "API6_KEY",
    "API7_KEY",
    "API8_KEY",
    "API9_KEY",
    "API10_KEY",
    "API11_KEY",
    "API12_KEY",
)


@dataclass(frozen=True)
class GeminiConfig:
    """Validated Gemini API configuration."""

    api_keys: tuple[str, ...]
    model: str = DEFAULT_GEMINI_MODEL
    fallback_model: Optional[str] = None
    api_base_url: str = "https://generativelanguage.googleapis.com/v1beta/models"
    timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS
    max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS
    diagnostics_enabled: bool = False
    api_key_names: tuple[str, ...] = ()
    max_retry_window_seconds: float = MAX_RETRY_WINDOW_SECONDS

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "GeminiConfig":
        source = env if env is not None else os.environ
        keys: list[str] = []
        key_names: list[str] = []
        for name in KEY_ENV_NAMES:
            val = (source.get(name) or "").strip()
            if val and val not in keys:
                keys.append(val)
                key_names.append(name)

        if not keys:
            raise GeminiConfigError(
                "Missing Gemini API key. Set GEMINI_API_KEY (and optional API1_KEY..API12_KEY)."
            )

        model = (source.get("GEMINI_MODEL") or DEFAULT_GEMINI_MODEL).strip()
        if not model:
            raise GeminiConfigError("GEMINI_MODEL cannot be empty.")

        if "GEMINI_FALLBACK_MODEL" in source:
            raw_fb = (source.get("GEMINI_FALLBACK_MODEL") or "").strip()
            fallback_model = None if raw_fb.lower() in {"", "none", "off", "false"} else raw_fb
        else:
            fallback_model = DEFAULT_GEMINI_FALLBACK_MODEL
        if fallback_model == model:
            fallback_model = None

        timeout_raw = (source.get("GEMINI_TIMEOUT_SECONDS") or "").strip()
        if timeout_raw:
            if not timeout_raw.isdigit() or int(timeout_raw) <= 0:
                raise GeminiConfigError(f"Invalid GEMINI_TIMEOUT_SECONDS: {timeout_raw!r}")
            timeout_seconds = int(timeout_raw)
        else:
            timeout_seconds = DEFAULT_TIMEOUT_SECONDS

        max_tok_raw = (source.get("GEMINI_MAX_OUTPUT_TOKENS") or "").strip()
        if max_tok_raw:
            if not max_tok_raw.isdigit() or int(max_tok_raw) <= 0:
                raise GeminiConfigError(f"Invalid GEMINI_MAX_OUTPUT_TOKENS: {max_tok_raw!r}")
            max_output_tokens = int(max_tok_raw)
        else:
            max_output_tokens = DEFAULT_MAX_OUTPUT_TOKENS

        diagnostics_enabled = (
            (source.get("PDF_RUNTIME") or "").strip().lower() == "local"
            or (source.get("GEMINI_DIAGNOSTICS") or "").strip().lower()
            in {"1", "true", "yes", "on"}
        )
        return cls(
            api_keys=tuple(keys),
            api_key_names=tuple(key_names),
            model=model,
            fallback_model=fallback_model,
            timeout_seconds=timeout_seconds,
            max_output_tokens=max_output_tokens,
            diagnostics_enabled=diagnostics_enabled,
        )
