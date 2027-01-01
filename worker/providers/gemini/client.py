"""Gemini API formatter client using cooldown key rotation and systemInstruction."""

from __future__ import annotations

import json
import logging
import random
import re
import time
from typing import TYPE_CHECKING, Any, Callable, Mapping, Optional, Sequence
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

if TYPE_CHECKING:
    from worker.toc_detector import TocEntry

from worker.chapters.chapter_contract import ChapterPart
from worker.formatters.formatter_settings import PAGE_HINT_SLACK_PAGES
from worker.formatters.segment_markers import parse_translated_chapter_part
from worker.language_detection import LANGUAGE_AMHARIC, SUPPORTED_LANGUAGE_MODES

from worker.prompts import (
    METADATA_SCHEMA,
    STRUCTURED_CHUNK_SCHEMA,
    TOC_EXTRACTION_SCHEMA,
    TRANSLATED_TOC_TITLES_SCHEMA,
    amharic_translation_part_messages,
    heading_selection_messages,
    metadata_messages,
    structured_chunk_messages,
    toc_messages,
    translate_toc_titles_messages,
)
from worker.providers.gemini.config import GeminiConfig
from worker.providers.gemini.errors import (
    GeminiMalformedResponseError,
    GeminiTruncatedResponseError,
    build_aggregated_failure,
    parse_error_response,
)
from worker.providers.gemini.second_round_cleanup import AmharicSecondRoundCleaner
from worker.providers.gemini.key_pool import GeminiKeyPool
from worker.providers.json_utils import (
    parse_json_payload,
    safe_log_text as _safe_log_text,
)

CANCEL_POLL_SLEEP_SLICE_SECONDS = 5.0

logger = logging.getLogger(__name__)


class GeminiFormatter:
    """Calls Gemini to extract metadata, detect/select chapters, translate, and structure OCR markdown."""

    provider = "google"

    def __init__(
        self,
        config: Optional[GeminiConfig] = None,
        urlopen_fn: Callable[..., object] = urlopen,
        clock_fn: Callable[[], float] = time.monotonic,
        shuffle_fn: Callable[[list[Any]], None] = random.shuffle,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._config = config or GeminiConfig.from_env()
        self._pool = GeminiKeyPool(
            self._config.api_keys,
            self._config.api_key_names,
            clock_fn=clock_fn,
            shuffle_fn=shuffle_fn,
        )
        self._urlopen = urlopen_fn
        self._clock = clock_fn
        self._sleep = sleep_fn
        self._retry_observer: Optional[Callable[[dict[str, object]], None]] = None
        self._cancel_check: Optional[Callable[[], None]] = None
        self._language_mode = LANGUAGE_AMHARIC
        self._source_mode = "mixed"
        self._translate_to_amharic = False
        self._processing_mode = "standard"
        self._second_round_cleaner = AmharicSecondRoundCleaner.from_formatter(self)

    @property
    def model(self) -> str:
        return self._config.model

    def set_retry_observer(
        self, observer: Optional[Callable[[dict[str, object]], None]]
    ) -> None:
        """Set an optional observer for transient retries; never receives prompts or API keys."""
        self._retry_observer = observer
        self._second_round_cleaner.set_retry_observer(observer)

    def set_cancel_check(self, cancel_check: Optional[Callable[[], None]]) -> None:
        """Set an optional callback invoked between cooldown slices to abort on user cancellation."""
        self._cancel_check = cancel_check
        self._second_round_cleaner.set_cancel_check(cancel_check)

    def set_prompt_context(
        self,
        language_mode: str,
        source_mode: str,
        *,
        translate_to_amharic: bool = False,
        processing_mode: str = "standard",
    ) -> None:
        """Set per-job prompt policy. Extraction itself is not affected."""
        from worker.prompts.summarization import validate_processing_mode

        if language_mode not in SUPPORTED_LANGUAGE_MODES:
            raise ValueError(f"Unsupported language mode: {language_mode!r}")
        self._language_mode = language_mode
        self._source_mode = source_mode if source_mode in {"ocr", "native", "mixed"} else "mixed"
        self._translate_to_amharic = bool(translate_to_amharic)
        self._processing_mode = validate_processing_mode(processing_mode)

    def _emit_retry_event(
        self,
        *,
        model_name: str,
        request_label: str,
        semantic_attempt: int,
        api_attempt: int,
        max_api_attempts: int,
        failure: Mapping[str, Any],
        key_slot: str,
    ) -> None:
        if self._retry_observer is None:
            return
        self._retry_observer({
            "event_type": "gemini_api_retry" if api_attempt < max_api_attempts else "gemini_api_failed",
            "provider": self.provider,
            "model": model_name,
            "request_label": request_label,
            "semantic_attempt": semantic_attempt,
            "api_attempt": api_attempt,
            "max_api_attempts": max_api_attempts,
            "http_status": failure.get("status"),
            "key_slot": key_slot,
            "retry_after": failure.get("retry_after_seconds"),
            "provider_cause": _safe_log_text(failure.get("message") or "", 320),
        })

    def _build_generate_url(self, model_name: str) -> str:
        base = self._config.api_base_url.rstrip("/")
        if base.endswith("/v1beta"):
            return f"{base}/models/{model_name}:generateContent"
        return f"{base}/{model_name}:generateContent"

    def _run_model_attempts(
        self,
        *,
        model_name: str,
        body: bytes,
        healthy: Sequence[tuple[int, str, str]],
        cooled_down: Sequence[Mapping[str, Any]],
        request_label: str,
        semantic_attempt: int,
        deadline: Optional[float],
    ) -> tuple[Optional[str], list[dict[str, Any]]]:
        """Attempt one request across healthy keys until the optional deadline."""
        url = self._build_generate_url(model_name)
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
                    model_name=model_name,
                    request_label=request_label,
                    semantic_attempt=semantic_attempt,
                    api_attempt=api_attempt,
                    elapsed_ms=round((self._clock() - attempt_start) * 1000),
                )
                if deadline is not None and self._clock() >= deadline:
                    raise TimeoutError("Gemini request completed at the retry deadline")
                self._pool.record_success(fingerprint=fp, model_name=model_name)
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
                    model_name=model_name,
                    status_code=exc.code,
                    message=message,
                    retry_after=retry_after,
                    elapsed_ms=elapsed_ms,
                )
                failures.append(failure)
                self._emit_retry_event(
                    model_name=model_name,
                    request_label=request_label,
                    semantic_attempt=semantic_attempt,
                    api_attempt=api_attempt,
                    max_api_attempts=max_attempts,
                    failure=failure,
                    key_slot=self._pool.label_for(api_key),
                )
                if exc.code == 400:
                    raise build_aggregated_failure(model_name, [failure]) from exc
            except (URLError, TimeoutError) as exc:
                elapsed_ms = int((self._clock() - attempt_start) * 1000)
                msg = getattr(exc, "reason", None) or str(exc) or "Network timeout"
                failure = self._pool.record_failure(
                    key_index=key_index,
                    api_key=api_key,
                    fingerprint=fp,
                    model_name=model_name,
                    status_code=None,
                    message=str(msg),
                    retry_after=None,
                    elapsed_ms=elapsed_ms,
                )
                failures.append(failure)
                self._emit_retry_event(
                    model_name=model_name,
                    request_label=request_label,
                    semantic_attempt=semantic_attempt,
                    api_attempt=api_attempt,
                    max_api_attempts=max_attempts,
                    failure=failure,
                    key_slot=self._pool.label_for(api_key),
                )

        return None, failures

    @staticmethod
    def _should_use_fallback(failures: Sequence[Mapping[str, Any]]) -> bool:
        return any(
            item.get("status") in {404, 429, 500, 502, 503, 504, None}
            for item in failures
        )

    @staticmethod
    def _should_retry_after_cooldown(failures: Sequence[Mapping[str, Any]]) -> bool:
        return any(
            item.get("status") in {429, 500, 502, 503, 504, None}
            for item in failures
        )

    def generate_text(
        self,
        prompt: str,
        response_schema: Optional[dict] = None,
        request_label: str = "unlabeled",
        semantic_attempt: int = 1,
        system_instruction: Optional[str] = None,
    ) -> str:
        """Send one prompt across all healthy primary keys, then optional fallback model if all primary keys fail."""
        if not prompt or not prompt.strip():
            raise ValueError("Prompt must not be empty.")

        gen_cfg: dict[str, Any] = {
            "maxOutputTokens": self._config.max_output_tokens,
        }
        if response_schema is not None:
            gen_cfg["responseMimeType"] = "application/json"
            gen_cfg["responseSchema"] = response_schema

        payload_obj: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": gen_cfg,
        }
        if system_instruction and system_instruction.strip():
            payload_obj["systemInstruction"] = {
                "parts": [{"text": system_instruction.strip()}]
            }
        body = json.dumps(payload_obj, ensure_ascii=False).encode("utf-8")

        primary_model = self._config.model
        fallback_model = self._config.fallback_model
        active_models = (
            [primary_model, fallback_model]
            if fallback_model and fallback_model != primary_model
            else [primary_model]
        )
        retry_window_seconds = max(0.0, self._config.max_retry_window_seconds)
        deadline = self._clock() + retry_window_seconds
        zero_window_initial_pass = retry_window_seconds == 0
        initial_pass = True
        last_model = primary_model
        last_failures: list[dict[str, Any]] = []

        while True:
            if self._cancel_check is not None:
                self._cancel_check()
            attempt_deadline = (
                None if zero_window_initial_pass and initial_pass else deadline
            )
            if attempt_deadline is not None and attempt_deadline - self._clock() <= 0:
                raise build_aggregated_failure(last_model, last_failures)

            healthy, cooled_down = self._pool.partition_keys(primary_model)
            if healthy:
                text, primary_failures = self._run_model_attempts(
                    model_name=primary_model,
                    body=body,
                    healthy=healthy,
                    cooled_down=cooled_down,
                    request_label=request_label,
                    semantic_attempt=semantic_attempt,
                    deadline=attempt_deadline,
                )
                if text is not None:
                    return text
                if (
                    attempt_deadline is not None
                    and attempt_deadline - self._clock() <= 0
                    and not primary_failures
                    and last_failures
                ):
                    raise build_aggregated_failure(last_model, last_failures)
            else:
                primary_failures = list(cooled_down)

            if not self._should_use_fallback(primary_failures):
                raise build_aggregated_failure(primary_model, primary_failures)

            last_model = primary_model
            last_failures = primary_failures
            cycle_failures = list(primary_failures)

            if fallback_model and fallback_model != primary_model:
                if (
                    attempt_deadline is not None
                    and attempt_deadline - self._clock() <= 0
                ):
                    raise build_aggregated_failure(primary_model, primary_failures)

                logger.warning(
                    "Primary model %s exhausted across all healthy keys (%d failures/cooldowns); switching to fallback model %s for request=%s.",
                    primary_model,
                    len(primary_failures),
                    fallback_model,
                    request_label,
                )
                if self._retry_observer is not None:
                    self._retry_observer({
                        "event_type": "gemini_model_fallback",
                        "provider": self.provider,
                        "model": fallback_model,
                        "primary_model": primary_model,
                        "fallback_model": fallback_model,
                        "request_label": request_label,
                        "semantic_attempt": semantic_attempt,
                        "primary_failures": len(primary_failures),
                    })

                fb_healthy, fb_cooled = self._pool.partition_keys(fallback_model)
                if fb_healthy:
                    fb_text, fb_failures = self._run_model_attempts(
                        model_name=fallback_model,
                        body=body,
                        healthy=fb_healthy,
                        cooled_down=fb_cooled,
                        request_label=request_label,
                        semantic_attempt=semantic_attempt,
                        deadline=attempt_deadline,
                    )
                    if fb_text is not None:
                        return fb_text
                else:
                    fb_failures = list(fb_cooled)

                if (
                    attempt_deadline is not None
                    and attempt_deadline - self._clock() <= 0
                    and len(fb_failures) == len(fb_cooled)
                ):
                    raise build_aggregated_failure(primary_model, primary_failures)

                if not self._should_use_fallback(fb_failures):
                    raise build_aggregated_failure(fallback_model, fb_failures)

                last_model = fallback_model
                last_failures = fb_failures
                cycle_failures.extend(fb_failures)

            initial_pass = False
            if not self._should_retry_after_cooldown(cycle_failures):
                raise build_aggregated_failure(last_model, last_failures)

            remaining_budget = deadline - self._clock()
            wait_seconds = self._pool.seconds_until_next_available(active_models)
            if wait_seconds is None or remaining_budget <= 0:
                raise build_aggregated_failure(last_model, last_failures)
            wait_seconds = min(wait_seconds, remaining_budget)

            logger.warning(
                "All keys exhausted across %s; waiting %.1fs for shortest cooldown before next cycle (remaining_budget=%.1fs, request=%s).",
                ", ".join(active_models),
                wait_seconds,
                remaining_budget,
                request_label,
            )
            if self._retry_observer is not None:
                self._retry_observer({
                    "event_type": "gemini_cooldown_wait",
                    "provider": self.provider,
                    "model": last_model,
                    "request_label": request_label,
                    "semantic_attempt": semantic_attempt,
                    "wait_seconds": round(wait_seconds, 1),
                    "remaining_budget_seconds": round(remaining_budget, 1),
                })

            self._wait_with_cancel_check(wait_seconds)
            if deadline - self._clock() <= 0:
                raise build_aggregated_failure(last_model, last_failures)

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
        model_name: str,
        request_label: str,
        semantic_attempt: int,
        api_attempt: int,
        elapsed_ms: int,
    ) -> str:
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise GeminiMalformedResponseError("Unexpected non-JSON Gemini API response.") from exc

        candidates = data.get("candidates", []) if isinstance(data, dict) else []
        text = ""
        finish_reason = "unknown"
        if isinstance(candidates, list) and candidates and isinstance(candidates[0], dict):
            finish_reason = str(candidates[0].get("finishReason") or "unknown")
            candidate_content = candidates[0].get("content", {})
            parts = candidate_content.get("parts", []) if isinstance(candidate_content, dict) else []
            if isinstance(parts, list):
                text = "".join(
                    part.get("text", "")
                    for part in parts
                    if isinstance(part, dict)
                ).strip()

        if self._config.diagnostics_enabled:
            usage = data.get("usageMetadata") or {}
            logger.info(
                "Gemini response diagnostics: model=%s request=%s semantic_attempt=%d api_attempt=%d elapsed_ms=%d finish_reason=%s candidates=%d input_tokens=%s output_tokens=%s thinking_tokens=%s total_tokens=%s response_chars=%d",
                model_name,
                request_label,
                semantic_attempt,
                api_attempt,
                elapsed_ms,
                finish_reason,
                len(candidates) if isinstance(candidates, list) else 0,
                usage.get("promptTokenCount", "unavailable"),
                usage.get("candidatesTokenCount", "unavailable"),
                usage.get("thoughtsTokenCount", "unavailable"),
                usage.get("totalTokenCount", "unavailable"),
                len(text),
            )

        if finish_reason == "MAX_TOKENS":
            raise GeminiTruncatedResponseError(
                f"Gemini response hit MAX_TOKENS on {request_label} (response_chars={len(text)})."
            )
        if not text:
            raise GeminiMalformedResponseError(
                f"Gemini returned an empty response (finishReason={finish_reason})."
            )
        return text

    def extract_metadata(self, opening_markdown: str, pdf_meta: dict) -> dict:
        """Infer bilingual book metadata using separated systemInstruction + content."""
        system_instruction, user_prompt = metadata_messages(
            opening_markdown,
            pdf_meta,
            language_mode=self._language_mode,
            source_mode=self._source_mode,
        )
        raw = self.generate_text(
            user_prompt,
            response_schema=METADATA_SCHEMA,
            request_label="metadata",
            system_instruction=system_instruction,
        )
        parsed = parse_json_payload(
            raw,
            error_cls=GeminiMalformedResponseError,
            provider_name="Gemini",
            label="metadata",
            expect_object=True,
        )

        fallback_title = str(pdf_meta.get("title") or "Untitled Book").strip() or "Untitled Book"
        parsed["title_en"] = str(parsed.get("title_en") or fallback_title).strip() or fallback_title
        parsed["title_am"] = str(parsed.get("title_am") or parsed["title_en"]).strip() or parsed["title_en"]
        langs = parsed.get("languages")
        if not isinstance(langs, list) or not [x for x in langs if str(x).strip()]:
            parsed["languages"] = ["en"]
        parsed["chapter_label_en"] = str(parsed.get("chapter_label_en") or "Chapter").strip() or "Chapter"
        parsed["chapter_label_am"] = str(parsed.get("chapter_label_am") or "ምዕራፍ").strip() or "ምዕራፍ"
        return parsed

    def extract_toc_from_pages(
        self,
        toc_pages_md: str,
        retry_reason: Optional[str] = None,
    ) -> list[dict]:
        """Extract printed TOC entries with language-aware, source-faithful prompts."""
        system_instruction, user_prompt = toc_messages(
            toc_pages_md,
            language_mode=self._language_mode,
            source_mode=self._source_mode,
            retry_reason=retry_reason,
        )
        raw = self.generate_text(
            user_prompt,
            response_schema=TOC_EXTRACTION_SCHEMA,
            request_label="toc_extraction",
            semantic_attempt=2 if retry_reason else 1,
            system_instruction=system_instruction,
        )
        return parse_json_payload(
            raw,
            error_cls=GeminiMalformedResponseError,
            provider_name="Gemini",
            label="TOC",
            expect_array=True,
        )

    def select_chapters_from_headings(
        self,
        candidates: Sequence[dict[str, Any]],
        total_pages: int,
    ) -> list[dict]:
        """Select true top-level headings using the detected language policy."""
        system_instruction, user_prompt = heading_selection_messages(
            candidates,
            total_pages,
            language_mode=self._language_mode,
            source_mode=self._source_mode,
        )
        raw = self.generate_text(
            user_prompt,
            response_schema=TOC_EXTRACTION_SCHEMA,
            request_label="toc_heading_inference",
            system_instruction=system_instruction,
        )
        return parse_json_payload(
            raw,
            error_cls=GeminiMalformedResponseError,
            provider_name="Gemini",
            label="heading-TOC",
            expect_array=True,
        )

    def translate_toc_titles(
        self,
        entries: Sequence["TocEntry"],
        *,
        retry_reason: Optional[str] = None,
    ) -> dict[int, str]:
        """Translate English TOC chapter titles into Amharic for sidebar display."""
        if not entries:
            return {}
        system_instruction, user_prompt = translate_toc_titles_messages(
            entries, retry_reason=retry_reason
        )
        raw = self.generate_text(
            user_prompt,
            response_schema=TRANSLATED_TOC_TITLES_SCHEMA,
            request_label="toc_title_translation",
            semantic_attempt=2 if retry_reason else 1,
            system_instruction=system_instruction,
        )
        parsed = parse_json_payload(
            raw,
            error_cls=GeminiMalformedResponseError,
            provider_name="Gemini",
            label="TOC translation",
            expect_array=True,
        )
        translated: dict[int, str] = {}
        for item in parsed:
            if not isinstance(item, dict):
                continue
            idx = item.get("index")
            title_am = item.get("title_am")
            if isinstance(idx, int) and not isinstance(idx, bool) and isinstance(title_am, str) and title_am.strip():
                translated[idx] = title_am.strip()
        expected = {entry.index for entry in entries}
        missing = sorted(expected - set(translated.keys()))
        if missing:
            raise GeminiMalformedResponseError(
                f"Gemini TOC translation omitted chapter indices: {missing}"
            )
        return translated

    def translate_chapter_part(
        self,
        part: ChapterPart,
        *,
        request_attempt: int = 1,
        retry_reason: Optional[str] = None,
    ) -> dict[str, Any]:
        system_instruction, user_prompt = amharic_translation_part_messages(
            part, retry_reason=retry_reason
        )
        raw = self.generate_text(
            user_prompt,
            response_schema=None,
            request_label=f"chapter_part_translation={part.part_id}",
            semantic_attempt=request_attempt,
            system_instruction=system_instruction,
        )
        parsed = parse_translated_chapter_part(
            raw,
            error_cls=GeminiMalformedResponseError,
            provider_name="Gemini",
        )
        return self._second_round_cleaner.clean_translated_chapter_part(
            parsed,
            part_id=part.part_id,
        )

    def process_structured_chunk(
        self,
        chunk_md: str,
        open_index: Optional[int],
        window_entries: Sequence["TocEntry"],
        chunk_index: int,
        total_chunks: int,
        retry_reason: Optional[str] = None,
        request_attempt: int = 1,
        text_only_scanned_pdf: bool = False,
        previous_tail: str = "",
    ) -> dict:
        """Clean one chunk under separated systemInstruction + chunk payload."""
        window_lines = [f"{entry.index}: {entry.title}" for entry in window_entries]
        system_instruction, user_prompt = structured_chunk_messages(
            chunk_md=chunk_md,
            open_index=open_index,
            window_entries=window_entries,
            chunk_index=chunk_index,
            total_chunks=total_chunks,
            language_mode=self._language_mode,
            source_mode=self._source_mode,
            retry_reason=retry_reason,
            text_only_scanned_pdf=text_only_scanned_pdf,
            previous_tail=previous_tail,
            page_hint_slack_pages=PAGE_HINT_SLACK_PAGES,
            translate_to_amharic=self._translate_to_amharic,
            processing_mode=self._processing_mode,
        )

        pages = [int(page) for page in re.findall(r"<!--\s*page\s+(\d+)\s*-->", chunk_md)]
        page_range = f"{min(pages)}-{max(pages)}" if pages else "not present"
        logger.info(
            "PDF Gemini input chunk=%d/%d pages=%s chars=%d open_index=%s toc_window_entries=%d language=%s source=%s translate_am=%s",
            chunk_index + 1,
            total_chunks,
            page_range,
            len(chunk_md),
            open_index,
            len(window_lines),
            self._language_mode,
            self._source_mode,
            self._translate_to_amharic,
        )
        raw = self.generate_text(
            user_prompt,
            response_schema=STRUCTURED_CHUNK_SCHEMA,
            request_label=f"structured_chunk={chunk_index + 1}/{total_chunks}",
            semantic_attempt=request_attempt,
            system_instruction=system_instruction,
        )
        parsed = parse_json_payload(
            raw,
            error_cls=GeminiMalformedResponseError,
            provider_name="Gemini",
            label="structured chunk",
            expect_object=True,
        )

        if not isinstance(parsed.get("segments"), list):
            raise GeminiMalformedResponseError("Gemini structured response missing 'segments' list.")

        logger.info(
            "PDF Gemini output chunk=%d/%d segments=%d",
            chunk_index + 1,
            total_chunks,
            len(parsed["segments"]),
        )
        if self._language_mode == LANGUAGE_AMHARIC or self._translate_to_amharic:
            parsed = self._second_round_cleaner.clean_structured_chunk_result(
                parsed,
                chunk_label=f"{chunk_index + 1}/{total_chunks}",
            )
        return parsed
