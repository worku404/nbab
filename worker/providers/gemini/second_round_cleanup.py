"""Second-round Amharic foreign-script cleanup using gemini-3.1-flash-lite only."""

from __future__ import annotations

from dataclasses import replace
import json
import re
import logging
import os
import random
import time
from typing import TYPE_CHECKING, Any, Callable, Mapping, Optional, Sequence
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

if TYPE_CHECKING:
    from worker.providers.gemini.client import GeminiFormatter

from worker.prompts.amharic_cleanup import amharic_cleanup_messages
from worker.providers.gemini.amharic_regex import (
    DEFAULT_MAX_SENTENCE_CHARS,
    clean_chunk_sentences,
    has_foreign_chars,
)
from worker.providers.gemini.config import GeminiConfig
from worker.providers.gemini.errors import (
    GeminiError,
    GeminiMalformedResponseError,
    GeminiTruncatedResponseError,
    build_aggregated_failure,
    parse_error_response,
)
from worker.providers.gemini.key_pool import GeminiKeyPool
from worker.providers.json_utils import safe_log_text as _safe_log_text

SECOND_ROUND_CLEANUP_MODEL = "gemini-3.1-flash-lite"
SECOND_ROUND_MAX_OUTPUT_TOKENS = 2048
CANCEL_POLL_SLEEP_SLICE_SECONDS = 5.0

logger = logging.getLogger(__name__)


def _read_max_sentence_chars(env: Optional[Mapping[str, str]] = None) -> int:
    source = env if env is not None else os.environ
    raw = (source.get("AMHARIC_CLEANUP_MAX_SENTENCE_CHARS") or "").strip()
    if raw.isdigit() and int(raw) > 0:
        return int(raw)
    return DEFAULT_MAX_SENTENCE_CHARS


class AmharicSecondRoundCleaner:
    """Surgical second-pass cleaner pinned strictly to gemini-3.1-flash-lite."""

    provider = "google"
    model = SECOND_ROUND_CLEANUP_MODEL

    def __init__(
        self,
        config: Optional[GeminiConfig] = None,
        *,
        key_pool: Optional[GeminiKeyPool] = None,
        max_sentence_chars: Optional[int] = None,
        fail_open: bool = True,
        urlopen_fn: Callable[..., object] = urlopen,
        clock_fn: Callable[[], float] = time.monotonic,
        shuffle_fn: Callable[[list[Any]], None] = random.shuffle,
        sleep_fn: Callable[[float], None] = time.sleep,
        retry_observer: Optional[Callable[[dict[str, object]], None]] = None,
        cancel_check: Optional[Callable[[], None]] = None,
    ) -> None:
        base_config = config or GeminiConfig.from_env()
        # Pin strictly to gemini-3.1-flash-lite with no fallback model.
        self._config = replace(
            base_config,
            model=SECOND_ROUND_CLEANUP_MODEL,
            fallback_model=None,
            max_output_tokens=min(
                base_config.max_output_tokens, SECOND_ROUND_MAX_OUTPUT_TOKENS
            ),
        )
        self._pool = key_pool or GeminiKeyPool(
            self._config.api_keys,
            self._config.api_key_names,
            clock_fn=clock_fn,
            shuffle_fn=shuffle_fn,
        )
        self._max_sentence_chars = (
            max_sentence_chars
            if max_sentence_chars is not None and max_sentence_chars > 0
            else _read_max_sentence_chars()
        )
        self._fail_open = bool(fail_open)
        self._urlopen = urlopen_fn
        self._clock = clock_fn
        self._sleep = sleep_fn
        self._retry_observer = retry_observer
        self._cancel_check = cancel_check

    @classmethod
    def from_env(
        cls,
        env: Optional[Mapping[str, str]] = None,
        *,
        max_sentence_chars: Optional[int] = None,
        fail_open: bool = True,
    ) -> "AmharicSecondRoundCleaner":
        """Create a standalone cleaner from environment variables."""
        return cls(
            config=GeminiConfig.from_env(env),
            max_sentence_chars=(
                max_sentence_chars
                if max_sentence_chars is not None
                else _read_max_sentence_chars(env)
            ),
            fail_open=fail_open,
        )

    @classmethod
    def from_formatter(
        cls,
        formatter: "GeminiFormatter",
        *,
        max_sentence_chars: Optional[int] = None,
        fail_open: bool = True,
    ) -> "AmharicSecondRoundCleaner":
        """Create a cleaner sharing GeminiFormatter's key pool, clock, transport, and hooks."""
        return cls(
            config=formatter._config,
            key_pool=formatter._pool,
            max_sentence_chars=max_sentence_chars,
            fail_open=fail_open,
            urlopen_fn=formatter._urlopen,
            clock_fn=formatter._clock,
            sleep_fn=formatter._sleep,
            retry_observer=formatter._retry_observer,
            cancel_check=formatter._cancel_check,
        )

    def set_retry_observer(
        self, observer: Optional[Callable[[dict[str, object]], None]]
    ) -> None:
        self._retry_observer = observer

    def set_cancel_check(self, cancel_check: Optional[Callable[[], None]]) -> None:
        self._cancel_check = cancel_check

    def _build_generate_url(self) -> str:
        base = self._config.api_base_url.rstrip("/")
        if base.endswith("/v1beta"):
            return f"{base}/models/{self.model}:generateContent"
        return f"{base}/{self.model}:generateContent"

    def _emit_retry_event(
        self,
        *,
        request_label: str,
        api_attempt: int,
        max_api_attempts: int,
        failure: Mapping[str, Any],
        key_slot: str,
    ) -> None:
        if self._retry_observer is None:
            return
        self._retry_observer({
            "event_type": (
                "gemini_api_retry"
                if api_attempt < max_api_attempts
                else "gemini_api_failed"
            ),
            "provider": self.provider,
            "model": self.model,
            "request_label": request_label,
            "semantic_attempt": 1,
            "api_attempt": api_attempt,
            "max_api_attempts": max_api_attempts,
            "http_status": failure.get("status"),
            "key_slot": key_slot,
            "retry_after": failure.get("retry_after_seconds"),
            "provider_cause": _safe_log_text(failure.get("message") or "", 320),
        })

    def _wait_with_cancel_check(self, total_seconds: float) -> None:
        end_at = self._clock() + max(0.0, total_seconds)
        while True:
            if self._cancel_check is not None:
                self._cancel_check()
            remaining = end_at - self._clock()
            if remaining <= 0:
                return
            self._sleep(min(remaining, CANCEL_POLL_SLEEP_SLICE_SECONDS))

    def _parse_success_response(
        self,
        raw: str,
        *,
        request_label: str,
        api_attempt: int,
        elapsed_ms: int,
    ) -> str:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise GeminiMalformedResponseError(
                "Unexpected non-JSON Gemini API response during second-round cleanup."
            ) from exc

        candidates = data.get("candidates", []) if isinstance(data, dict) else []
        text = ""
        finish_reason = "unknown"
        if isinstance(candidates, list) and candidates and isinstance(candidates[0], dict):
            finish_reason = str(candidates[0].get("finishReason") or "unknown")
            candidate_content = candidates[0].get("content", {})
            parts = (
                candidate_content.get("parts", [])
                if isinstance(candidate_content, dict)
                else []
            )
            if isinstance(parts, list):
                text = "".join(
                    part.get("text", "")
                    for part in parts
                    if isinstance(part, dict)
                ).strip()

        if self._config.diagnostics_enabled:
            usage = data.get("usageMetadata") or {}
            logger.info(
                "Gemini second-round cleanup diagnostics: model=%s request=%s api_attempt=%d elapsed_ms=%d finish_reason=%s input_tokens=%s output_tokens=%s total_tokens=%s response_chars=%d",
                self.model,
                request_label,
                api_attempt,
                elapsed_ms,
                finish_reason,
                usage.get("promptTokenCount", "unavailable"),
                usage.get("candidatesTokenCount", "unavailable"),
                usage.get("totalTokenCount", "unavailable"),
                len(text),
            )

        if finish_reason == "MAX_TOKENS":
            raise GeminiTruncatedResponseError(
                f"Gemini cleanup response hit MAX_TOKENS on {request_label}."
            )
        if not text:
            raise GeminiMalformedResponseError(
                f"Gemini cleanup returned empty text (finishReason={finish_reason})."
            )
        return text

    def _run_model_attempts(
        self,
        *,
        body: bytes,
        healthy: Sequence[tuple[int, str, str]],
        cooled_down: Sequence[Mapping[str, Any]],
        request_label: str,
        deadline: Optional[float],
    ) -> tuple[Optional[str], list[dict[str, Any]]]:
        url = self._build_generate_url()
        failures: list[dict[str, Any]] = [dict(item) for item in cooled_down]
        max_attempts = len(healthy)

        for api_attempt, (key_index, api_key, fp) in enumerate(healthy, start=1):
            attempt_start = self._clock()
            if deadline is not None and deadline - attempt_start <= 0:
                break

            req = Request(
                url=url,
                data=body,
                method="POST",
                headers={
                    "Content-Type": "application/json",
                    "x-goog-api-key": api_key,
                },
            )
            remaining_budget = (
                deadline - self._clock() if deadline is not None else None
            )
            if remaining_budget is not None and remaining_budget <= 0:
                break
            timeout_seconds = (
                min(self._config.timeout_seconds, remaining_budget)
                if remaining_budget is not None
                else self._config.timeout_seconds
            )

            try:
                with self._urlopen(req, timeout=timeout_seconds) as resp:
                    raw = resp.read().decode("utf-8")
                text = self._parse_success_response(
                    raw,
                    request_label=request_label,
                    api_attempt=api_attempt,
                    elapsed_ms=round((self._clock() - attempt_start) * 1000),
                )
                if deadline is not None and self._clock() >= deadline:
                    raise TimeoutError("Gemini cleanup completed at the retry deadline")
                self._pool.record_success(fingerprint=fp, model_name=self.model)
                return text, failures
            except HTTPError as exc:
                elapsed_ms = int((self._clock() - attempt_start) * 1000)
                body_bytes = exc.read(64 * 1024)
                message, retry_after = parse_error_response(
                    exc.code, body_bytes, getattr(exc, "headers", None)
                )
                failure = self._pool.record_failure(
                    key_index=key_index,
                    api_key=api_key,
                    fingerprint=fp,
                    model_name=self.model,
                    status_code=exc.code,
                    message=message,
                    retry_after=retry_after,
                    elapsed_ms=elapsed_ms,
                )
                failures.append(failure)
                self._emit_retry_event(
                    request_label=request_label,
                    api_attempt=api_attempt,
                    max_api_attempts=max_attempts,
                    failure=failure,
                    key_slot=self._pool.label_for(api_key),
                )
                if exc.code == 400:
                    raise build_aggregated_failure(self.model, [failure]) from exc
            except (URLError, TimeoutError) as exc:
                elapsed_ms = int((self._clock() - attempt_start) * 1000)
                msg = getattr(exc, "reason", None) or str(exc) or "Network timeout"
                failure = self._pool.record_failure(
                    key_index=key_index,
                    api_key=api_key,
                    fingerprint=fp,
                    model_name=self.model,
                    status_code=None,
                    message=str(msg),
                    retry_after=None,
                    elapsed_ms=elapsed_ms,
                )
                failures.append(failure)
                self._emit_retry_event(
                    request_label=request_label,
                    api_attempt=api_attempt,
                    max_api_attempts=max_attempts,
                    failure=failure,
                    key_slot=self._pool.label_for(api_key),
                )

        return None, failures

    @staticmethod
    def _should_retry_after_cooldown(failures: Sequence[Mapping[str, Any]]) -> bool:
        return any(
            item.get("status") in {429, 500, 502, 503, 504, None}
            for item in failures
        )

    def _generate_cleanup_text(
        self,
        *,
        system_instruction: str,
        user_prompt: str,
        request_label: str,
    ) -> str:
        payload_obj: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "maxOutputTokens": self._config.max_output_tokens,
            },
            "systemInstruction": {
                "parts": [{"text": system_instruction.strip()}]
            },
        }
        body = json.dumps(payload_obj, ensure_ascii=False).encode("utf-8")

        retry_window_seconds = max(0.0, self._config.max_retry_window_seconds)
        deadline = self._clock() + retry_window_seconds
        zero_window_initial_pass = retry_window_seconds == 0
        initial_pass = True
        last_failures: list[dict[str, Any]] = []

        while True:
            if self._cancel_check is not None:
                self._cancel_check()

            attempt_deadline = (
                None if zero_window_initial_pass and initial_pass else deadline
            )
            if attempt_deadline is not None and attempt_deadline - self._clock() <= 0:
                raise build_aggregated_failure(self.model, last_failures)

            healthy, cooled_down = self._pool.partition_keys(self.model)
            if healthy:
                text, failures = self._run_model_attempts(
                    body=body,
                    healthy=healthy,
                    cooled_down=cooled_down,
                    request_label=request_label,
                    deadline=attempt_deadline,
                )
                if text is not None:
                    return text
            else:
                failures = list(cooled_down)

            last_failures = failures
            initial_pass = False

            if not self._should_retry_after_cooldown(failures):
                raise build_aggregated_failure(self.model, last_failures)

            remaining_budget = deadline - self._clock()
            wait_seconds = self._pool.seconds_until_next_available([self.model])
            if wait_seconds is None or remaining_budget <= 0:
                raise build_aggregated_failure(self.model, last_failures)
            wait_seconds = min(wait_seconds, remaining_budget)

            logger.warning(
                "All keys exhausted for %s; waiting %.1fs for shortest cooldown (remaining_budget=%.1fs, request=%s).",
                self.model,
                wait_seconds,
                remaining_budget,
                request_label,
            )
            if self._retry_observer is not None:
                self._retry_observer({
                    "event_type": "gemini_cooldown_wait",
                    "provider": self.provider,
                    "model": self.model,
                    "request_label": request_label,
                    "semantic_attempt": 1,
                    "wait_seconds": round(wait_seconds, 1),
                    "remaining_budget_seconds": round(remaining_budget, 1),
                })

            self._wait_with_cancel_check(wait_seconds)
            if deadline - self._clock() <= 0:
                raise build_aggregated_failure(self.model, last_failures)

    def clean_sentence(
        self,
        sentence: str,
        *,
        request_label: str = "amharic_second_round",
    ) -> str:
        """Send one broken sentence to gemini-3.1-flash-lite and accept the reply directly."""
        if not sentence or not has_foreign_chars(sentence):
            return sentence

        system_instruction, user_prompt = amharic_cleanup_messages(sentence)
        try:
            cleaned = self._generate_cleanup_text(
                system_instruction=system_instruction,
                user_prompt=user_prompt,
                request_label=request_label,
            )
            cleaned = re.sub(r"^\s*<{3,}\s*|\s*>{3,}\s*$", "", cleaned).strip()
            return cleaned or sentence
        except GeminiError as exc:
            if not self._fail_open:
                raise
            logger.warning(
                "Second-round cleanup failed on %s (%s); keeping original sentence.",
                request_label,
                exc.message,
            )
            return sentence
    def clean_text(
        self,
        text: str,
        *,
        request_label: str = "amharic_second_round",
        max_sentence_chars: Optional[int] = None,
    ) -> str:
        """Split a chunk losslessly, clean only broken sentences, and rejoin exactly."""
        if not text or not has_foreign_chars(text):
            return text

        limit = max_sentence_chars or self._max_sentence_chars
        sentence_num = 0

        def _clean_one(sentence: str) -> str:
            nonlocal sentence_num
            sentence_num += 1
            return self.clean_sentence(
                sentence,
                request_label=f"{request_label}:s{sentence_num}",
            )

        cleaned_text, cleaned_count = clean_chunk_sentences(
            text,
            _clean_one,
            max_chars=limit,
        )
        if cleaned_count > 0:
            logger.info(
                "Amharic second-round cleanup complete: request=%s model=%s sentences_cleaned=%d",
                request_label,
                self.model,
                cleaned_count,
            )
        return cleaned_text

    def clean_structured_chunk_result(
        self,
        parsed: dict[str, Any],
        *,
        chunk_label: str = "",
        clean_titles: bool = False,
    ) -> dict[str, Any]:
        """Surgically clean only segment['markdown'] (and optionally title) while preserving schema."""
        segments = parsed.get("segments")
        if not isinstance(segments, list):
            return parsed

        label_prefix = f"second_round_chunk={chunk_label}" if chunk_label else "second_round_chunk"
        for seg_idx, segment in enumerate(segments):
            if not isinstance(segment, dict):
                continue

            # Never touch chapter_index or source_start (needed verbatim for page mapping).
            markdown = segment.get("markdown")
            if isinstance(markdown, str) and has_foreign_chars(markdown):
                segment["markdown"] = self.clean_text(
                    markdown,
                    request_label=f"{label_prefix}:seg{seg_idx}:markdown",
                )

            if clean_titles:
                title = segment.get("title")
                if isinstance(title, str) and has_foreign_chars(title):
                    segment["title"] = self.clean_text(
                        title,
                        request_label=f"{label_prefix}:seg{seg_idx}:title",
                    )

        return parsed

    def clean_translated_chapter_part(
        self,
        parsed: dict[str, Any],
        *,
        part_id: str = "",
        clean_title: bool = True,
    ) -> dict[str, Any]:
        """Surgically clean parse_translated_chapter_part() output without changing dict shape."""
        if not isinstance(parsed, dict):
            return parsed

        label_prefix = (
            f"second_round_part={part_id}" if part_id else "second_round_part"
        )
        translation = parsed.get("translation")
        if isinstance(translation, str) and has_foreign_chars(translation):
            parsed["translation"] = self.clean_text(
                translation,
                request_label=f"{label_prefix}:translation",
            )

        if clean_title:
            title_am = parsed.get("title_am")
            if isinstance(title_am, str) and has_foreign_chars(title_am):
                cleaned_title = self.clean_text(
                    title_am,
                    request_label=f"{label_prefix}:title_am",
                )
                parsed["title_am"] = " ".join(cleaned_title.split())

        return parsed