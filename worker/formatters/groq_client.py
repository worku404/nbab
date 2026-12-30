"""English-only Groq chunk formatter with key rotation, TPM budgeting, and cancel support."""

from __future__ import annotations

import logging
import re
import time
from typing import TYPE_CHECKING, Any, Callable, Optional, Sequence

if TYPE_CHECKING:
    from worker.toc_detector import TocEntry

from worker.formatters.formatter_settings import PAGE_HINT_SLACK_PAGES
from worker.formatters.groq_config import (
    DEFAULT_MAX_RETRY_WINDOW_SECONDS,
    MIN_REQUEST_COMPLETION_TOKENS,
    MIN_STRUCTURED_COMPLETION_TOKENS,
    STRUCTURED_MAX_COMPLETION_TOKENS,
    GroqConfig,
)
from worker.formatters.groq_errors import (
    GroqConfigError,
    GroqDailyQuotaExceededError,
    GroqError,
    GroqKeyRejectedError,
    GroqMalformedResponseError,
    GroqPermissionError,
    GroqRateLimitError,
    GroqRecoverableBadRequestError,
    GroqRequestTooLargeError,
    GroqRetryWindowExceededError,
    GroqStructuredOutputError,
    GroqTruncatedResponseError,
    classify_rate_limit,
    failure_kind,
    provider_cause,
    retry_after_seconds,
    sdk_error_diagnostics,
)
from worker.formatters.groq_token_budget import (
    AdaptivePromptTokenEstimator,
    fit_completion_tokens_to_remaining_tpm,
    parse_groq_tpm_window,
)
from worker.formatters.segment_markers import parse_marked_segments
from worker.language_detection import LANGUAGE_ENGLISH
from worker.prompts import structured_chunk_messages
from worker.providers.json_utils import safe_log_text as _safe_text
from worker.providers.key_pool import RoundRobinKeyPool


DEFAULT_BACKOFF_SECONDS = (2.0, 4.0, 8.0, 16.0)
_REASONING_MODELS = frozenset({"openai/gpt-oss-20b", "openai/gpt-oss-120b"})
_CANCEL_POLL_SECONDS = 0.5

logger = logging.getLogger(__name__)


class _GroqKeyPool(RoundRobinKeyPool):
    """Thread-safe round-robin key pool that quarantines rejected credentials."""

    def __init__(self, keys: tuple[str, ...], names: tuple[str, ...]) -> None:
        super().__init__(
            keys=keys,
            names=names,
            exhausted_error_cls=GroqConfigError,
            exhausted_message="All configured Groq API keys were rejected.",
        )


class GroqFormatter:
    """Structure and summarize English book chunks via Groq Chat Completions."""

    provider = "groq"

    def __init__(
        self,
        config: Optional[GroqConfig] = None,
        sleep_fn: Callable[[float], None] = time.sleep,
        backoff_seconds: tuple[float, ...] = DEFAULT_BACKOFF_SECONDS,
        clock_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self._config = config or GroqConfig.from_env()
        self._pool = _GroqKeyPool(self._config.api_keys, self._config.api_key_names)
        try:
            import groq as groq_sdk
        except ImportError as exc:
            raise GroqConfigError(
                "The Groq Python SDK is missing. Install worker dependencies with "
                "`pip install -r worker/requirements.txt`."
            ) from exc
        self._groq_sdk = groq_sdk
        try:
            self._client = groq_sdk.Groq(
                api_key=self._config.api_keys[0],
                base_url=self._config.api_base_url,
                timeout=self._config.timeout_seconds,
                # Keep retries in this adapter so every attempt is observable and
                # key rotation stays coordinated with our bounded backoff policy.
                max_retries=0,
            )
        except Exception as exc:
            raise GroqConfigError(f"Could not initialize the Groq SDK: {_safe_text(exc)}") from exc
        self._sleep = sleep_fn
        self._backoff_seconds = backoff_seconds
        self._clock = clock_fn
        self._retry_observer: Optional[Callable[[dict[str, object]], None]] = None
        self._cancel_check: Optional[Callable[[], None]] = None
        self._prompt_token_estimator = AdaptivePromptTokenEstimator()
        self._language_mode = LANGUAGE_ENGLISH
        self._source_mode = "mixed"
        self._processing_mode = "standard"

    @property
    def model(self) -> str:
        return self._config.model

    def set_retry_observer(
        self, observer: Optional[Callable[[dict[str, object]], None]]
    ) -> None:
        self._retry_observer = observer

    def set_cancel_check(self, cancel_check: Optional[Callable[[], None]]) -> None:
        self._cancel_check = cancel_check

    def set_prompt_context(
        self,
        language_mode: str,
        source_mode: str,
        *,
        processing_mode: str = "standard",
    ) -> None:
        from worker.prompts.summarization import validate_processing_mode

        self._language_mode = (
            LANGUAGE_ENGLISH if language_mode == LANGUAGE_ENGLISH else language_mode
        )
        self._source_mode = source_mode if source_mode in {"ocr", "native", "mixed"} else "mixed"
        self._processing_mode = validate_processing_mode(processing_mode)

    def _wait_with_cancel_check(self, total_seconds: float) -> None:
        if total_seconds <= 0:
            return
        if self._cancel_check is None:
            self._sleep(total_seconds)
            return
        remaining = total_seconds
        while remaining > 0:
            self._cancel_check()
            step = min(_CANCEL_POLL_SECONDS, remaining)
            self._sleep(step)
            remaining -= step
        self._cancel_check()

    def _emit_retry_event(self, payload: dict[str, object]) -> None:
        if self._retry_observer is None:
            return
        try:
            self._retry_observer(payload)
        except Exception:
            logger.exception("AI retry observer failed; request handling continues.")

    def generate_text(
        self,
        prompt: str,
        temperature: float = 0.2,
        request_label: str = "unlabeled",
        semantic_attempt: int = 1,
        max_completion_tokens: Optional[int] = None,
        system_instruction: Optional[str] = None,
    ) -> str:
        """Call Groq with bounded key rotation, TPM fitting, and cancel checks."""
        if not prompt or not prompt.strip():
            raise ValueError("Prompt must not be empty.")
        if self._cancel_check is not None:
            self._cancel_check()

        estimate_input = f"{system_instruction}\n\n{prompt}" if system_instruction else prompt
        estimated_prompt_tokens = self._prompt_token_estimator.estimate(estimate_input)
        is_structured_chunk = request_label.startswith("structured_chunk=")
        stage_completion_cap = (
            STRUCTURED_MAX_COMPLETION_TOKENS
            if is_structured_chunk
            else min(2048, self._config.max_completion_tokens)
        )
        min_completion_tokens = (
            MIN_STRUCTURED_COMPLETION_TOKENS
            if is_structured_chunk
            else MIN_REQUEST_COMPLETION_TOKENS
        )
        requested_completion_cap = min(
            self._config.max_completion_tokens,
            max_completion_tokens if max_completion_tokens is not None else stage_completion_cap,
        )
        available_completion_tokens = (
            self._config.tpm_limit
            - self._config.tpm_safety_margin
            - estimated_prompt_tokens
        )
        if available_completion_tokens < min_completion_tokens:
            raise GroqRequestTooLargeError(
                f"Estimated Groq prompt is too large for the configured "
                f"{self._config.tpm_limit}-token TPM budget ({estimated_prompt_tokens} estimated input tokens; "
                f"need at least {min_completion_tokens} completion tokens).",
                {
                    "estimated_prompt_tokens": estimated_prompt_tokens,
                    "rate_limit_tokens": self._config.tpm_limit,
                },
            )
        request_completion_tokens = min(
            requested_completion_cap,
            available_completion_tokens,
        )

        rounds = len(self._backoff_seconds) + 1
        max_api_attempts = self._pool.size * rounds
        retry_window_seconds = self._config.max_retry_window_seconds
        retry_deadline = self._clock() + retry_window_seconds
        api_attempt = 0
        last_error: Optional[Exception] = None
        last_key_slot = "unknown_key_slot"
        retry_window_exhausted = False
        daily_quota_keys: set[str] = set()
        daily_quota_retry_after: list[float] = []
        daily_quota_exhausted = False

        for round_index in range(rounds):
            round_retry_after: Optional[float] = None
            if self._clock() >= retry_deadline:
                retry_window_exhausted = True
                break
            for _ in range(self._pool.size):
                if self._cancel_check is not None:
                    self._cancel_check()
                remaining_seconds = retry_deadline - self._clock()
                if remaining_seconds <= 0:
                    retry_window_exhausted = True
                    break
                api_key = self._pool.next_key()
                if api_key in daily_quota_keys:
                    continue
                key_slot = self._pool.label_for(api_key)
                last_key_slot = key_slot
                api_attempt += 1
                started_at = self._clock()
                request_timeout = min(float(self._config.timeout_seconds), remaining_seconds)
                try:
                    return self._call_api(
                        api_key,
                        prompt,
                        system_instruction=system_instruction,
                        temperature=temperature,
                        request_label=request_label,
                        semantic_attempt=semantic_attempt,
                        api_attempt=api_attempt,
                        started_at=started_at,
                        timeout_seconds=request_timeout,
                        max_completion_tokens=request_completion_tokens,
                    )
                except GroqKeyRejectedError as exc:
                    last_error = exc
                    self._pool.mark_dead(api_key)
                    cause = provider_cause(exc.diagnostics) if exc.diagnostics else _safe_text(exc)
                    if self._pool.size > 0:
                        self._emit_retry_event({
                            **exc.diagnostics,
                            "event_type": "ai_api_retry",
                            "provider": self.provider,
                            "model": self._config.model,
                            "request_label": request_label,
                            "semantic_attempt": semantic_attempt,
                            "api_attempt": api_attempt,
                            "max_api_attempts": max_api_attempts,
                            "failure_kind": failure_kind(exc),
                            "key_slot": key_slot,
                            "provider_cause": cause,
                        })
                    logger.warning(
                        "Groq key rejected: model=%s request=%s key_slot=%s http_status=%s "
                        "failure_kind=%s healthy_keys=%d cause=%s",
                        self._config.model,
                        request_label,
                        key_slot,
                        exc.diagnostics.get("http_status", "unavailable"),
                        failure_kind(exc),
                        self._pool.size,
                        cause,
                    )
                    if self._pool.size == 0:
                        break
                except GroqRateLimitError as exc:
                    last_error = exc
                    cause = provider_cause(exc.diagnostics) if exc.diagnostics else _safe_text(exc)
                    provider_retry_after = retry_after_seconds(exc.diagnostics)
                    if isinstance(exc, GroqDailyQuotaExceededError):
                        daily_quota_keys.add(api_key)
                        if provider_retry_after is not None:
                            daily_quota_retry_after.append(provider_retry_after)
                    else:
                        if provider_retry_after is not None:
                            round_retry_after = max(
                                round_retry_after or 0.0, provider_retry_after
                            )
                        request_completion_tokens = self._maybe_fit_tpm_budget(
                            exc=exc,
                            request_label=request_label,
                            key_slot=key_slot,
                            request_completion_tokens=request_completion_tokens,
                            estimated_prompt_tokens=estimated_prompt_tokens,
                            min_completion_tokens=min_completion_tokens,
                        )
                    self._emit_retry_event({
                        **exc.diagnostics,
                        "event_type": "ai_api_retry",
                        "provider": self.provider,
                        "model": self._config.model,
                        "request_label": request_label,
                        "semantic_attempt": semantic_attempt,
                        "api_attempt": api_attempt,
                        "max_api_attempts": max_api_attempts,
                        "failure_kind": failure_kind(exc),
                        "key_slot": key_slot,
                        "provider_cause": cause,
                        "retry_round": round_index + 1,
                        "total_rounds": rounds,
                    })
                    logger.warning(
                        "Groq request attempt failed: model=%s request=%s key_slot=%s "
                        "semantic_attempt=%d retry_round=%d/%d api_attempt=%d/%d "
                        "elapsed_ms=%d http_status=%s failure_kind=%s cause=%s",
                        self._config.model,
                        request_label,
                        key_slot,
                        semantic_attempt,
                        round_index + 1,
                        rounds,
                        api_attempt,
                        max_api_attempts,
                        round((self._clock() - started_at) * 1000),
                        exc.diagnostics.get("http_status", "unavailable"),
                        failure_kind(exc),
                        cause,
                    )
                except GroqError as exc:
                    if self._config.diagnostics_enabled:
                        logger.error(
                            "Groq request failed: model=%s request=%s semantic_attempt=%d "
                            "api_attempt=%d failure_kind=%s cause=%s",
                            self._config.model,
                            request_label,
                            semantic_attempt,
                            api_attempt,
                            failure_kind(exc),
                            _safe_text(exc),
                        )
                    raise

            if self._pool.size > 0 and len(daily_quota_keys) >= self._pool.size:
                daily_quota_exhausted = True
                break
            if retry_window_exhausted or self._pool.size == 0:
                break
            if round_index < len(self._backoff_seconds):
                delay = max(self._backoff_seconds[round_index], round_retry_after or 0.0)
                remaining_seconds = retry_deadline - self._clock()
                if remaining_seconds <= 0:
                    retry_window_exhausted = True
                    break
                self._wait_with_cancel_check(min(delay, remaining_seconds))

        self._raise_exhausted(
            last_error=last_error,
            last_key_slot=last_key_slot,
            request_label=request_label,
            semantic_attempt=semantic_attempt,
            api_attempt=api_attempt,
            retry_window_seconds=retry_window_seconds,
            retry_deadline=retry_deadline,
            retry_window_exhausted=retry_window_exhausted,
            daily_quota_exhausted=daily_quota_exhausted,
            daily_quota_keys=daily_quota_keys,
            daily_quota_retry_after=daily_quota_retry_after,
        )
        raise AssertionError("Unreachable")

    def _maybe_fit_tpm_budget(
        self,
        *,
        exc: GroqRateLimitError,
        request_label: str,
        key_slot: str,
        request_completion_tokens: int,
        estimated_prompt_tokens: int,
        min_completion_tokens: int,
    ) -> int:
        tpm_window = parse_groq_tpm_window(exc.diagnostics)
        if tpm_window is None or tpm_window.remaining_tokens is None:
            return request_completion_tokens
        adjusted_cap = fit_completion_tokens_to_remaining_tpm(
            current_completion_tokens=request_completion_tokens,
            estimated_prompt_tokens=estimated_prompt_tokens,
            remaining_tokens=tpm_window.remaining_tokens,
            safety_margin=self._config.tpm_safety_margin,
            minimum_completion_tokens=min_completion_tokens,
        )
        if adjusted_cap is not None and adjusted_cap < request_completion_tokens:
            logger.info(
                "Reducing Groq completion budget after live TPM feedback: "
                "request=%s key_slot=%s remaining_tokens=%d estimated_prompt_tokens=%d "
                "old_cap=%d new_cap=%d",
                request_label,
                key_slot,
                tpm_window.remaining_tokens,
                estimated_prompt_tokens,
                request_completion_tokens,
                adjusted_cap,
            )
            return adjusted_cap
        if adjusted_cap is None:
            logger.info(
                "Waiting for Groq TPM window reset instead of shrinking completion budget "
                "below floor: request=%s key_slot=%s remaining_tokens=%d "
                "estimated_prompt_tokens=%d floor=%d current_cap=%d",
                request_label,
                key_slot,
                tpm_window.remaining_tokens,
                estimated_prompt_tokens,
                min_completion_tokens,
                request_completion_tokens,
            )
        return request_completion_tokens

    def _raise_exhausted(
        self,
        *,
        last_error: Optional[Exception],
        last_key_slot: str,
        request_label: str,
        semantic_attempt: int,
        api_attempt: int,
        retry_window_seconds: int,
        retry_deadline: float,
        retry_window_exhausted: bool,
        daily_quota_exhausted: bool,
        daily_quota_keys: set[str],
        daily_quota_retry_after: list[float],
    ) -> None:
        if daily_quota_exhausted and isinstance(last_error, GroqDailyQuotaExceededError):
            diagnostics = {
                **last_error.diagnostics,
                "quota_period": "day",
                "exhausted_key_count": len(daily_quota_keys),
            }
            if daily_quota_retry_after:
                diagnostics["retry_after"] = min(daily_quota_retry_after)
            last_error = GroqDailyQuotaExceededError(
                "Groq's daily model token quota is exhausted for every configured key; "
                "retry after the provider's quota reset.",
                diagnostics,
            )
        if last_error is not None and self._clock() >= retry_deadline:
            retry_window_exhausted = True
        previous_error = last_error
        retry_window_error: Optional[GroqRetryWindowExceededError] = None
        if retry_window_exhausted:
            retry_window_error = GroqRetryWindowExceededError(
                f"Groq retry window of {retry_window_seconds} seconds expired for {request_label}.",
                {
                    "retry_window_seconds": retry_window_seconds,
                    "elapsed_seconds": round(
                        self._clock() - (retry_deadline - retry_window_seconds), 2
                    ),
                    "api_attempts": api_attempt,
                    "last_provider_error": _safe_text(previous_error) if previous_error else "",
                },
            )
            last_error = retry_window_error

        if last_error is not None:
            diagnostics = getattr(last_error, "diagnostics", {})
            if "http_status" not in diagnostics:
                status_match = re.search(r"HTTP\s+(\d{3})", str(last_error), re.IGNORECASE)
                if status_match:
                    diagnostics = {**diagnostics, "http_status": int(status_match.group(1))}
            self._emit_retry_event({
                **diagnostics,
                "event_type": "ai_api_failed",
                "provider": self.provider,
                "model": self._config.model,
                "request_label": request_label,
                "semantic_attempt": semantic_attempt,
                "api_attempt": api_attempt,
                "max_api_attempts": api_attempt,
                "failure_kind": failure_kind(last_error),
                "key_slot": last_key_slot,
                "provider_cause": (
                    provider_cause(diagnostics) if diagnostics else _safe_text(last_error)
                ),
            })
        if retry_window_error is not None:
            raise retry_window_error from previous_error
        if isinstance(last_error, GroqDailyQuotaExceededError):
            raise last_error
        raise GroqError(
            f"All Groq API keys failed or were rate-limited: {_safe_text(last_error)}"
        ) from last_error

    def _call_api(
        self,
        api_key: str,
        prompt: str,
        temperature: float,
        request_label: str,
        semantic_attempt: int,
        api_attempt: int,
        started_at: Optional[float],
        timeout_seconds: float,
        max_completion_tokens: Optional[int] = None,
        system_instruction: Optional[str] = None,
    ) -> str:
        messages: list[dict[str, str]] = []
        if system_instruction and system_instruction.strip():
            messages.append({"role": "system", "content": system_instruction})
        messages.append({"role": "user", "content": prompt})

        body: dict[str, Any] = {
            "model": self._config.model,
            "messages": messages,
            "temperature": temperature,
            "max_completion_tokens": (
                max_completion_tokens or self._config.max_completion_tokens
            ),
        }
        if self._config.model in _REASONING_MODELS:
            body["reasoning_effort"] = "low"
            body["include_reasoning"] = False

        client = self._client.with_options(api_key=api_key, timeout=timeout_seconds)
        try:
            raw_response = client.chat.completions.with_raw_response.create(**body)
            headers = raw_response.headers
            completion = raw_response.parse()
        except self._groq_sdk.RateLimitError as exc:
            diagnostics = sdk_error_diagnostics(exc)
            raise classify_rate_limit(diagnostics, provider_cause(diagnostics)) from exc
        except self._groq_sdk.AuthenticationError as exc:
            diagnostics = sdk_error_diagnostics(exc)
            raise GroqKeyRejectedError(
                f"Groq API key rejected with HTTP 401: {provider_cause(diagnostics)}",
                diagnostics,
            ) from exc
        except self._groq_sdk.PermissionDeniedError as exc:
            diagnostics = sdk_error_diagnostics(exc)
            raise GroqPermissionError(
                f"Groq request denied with HTTP 403: {provider_cause(diagnostics)}",
                diagnostics,
            ) from exc
        except self._groq_sdk.APITimeoutError as exc:
            message = "Groq API request timed out."
            raise GroqRateLimitError(message, {"provider_message": message}) from exc
        except self._groq_sdk.APIConnectionError as exc:
            reason = _safe_text(exc.__cause__ or exc)
            raise GroqRateLimitError(
                f"Groq network error: {reason}", {"provider_message": reason}
            ) from exc
        except self._groq_sdk.APIStatusError as exc:
            diagnostics = sdk_error_diagnostics(exc)
            status = int(exc.status_code)
            cause = provider_cause(diagnostics)
            if str(diagnostics.get("provider_code") or "").lower() == "rate_limit_exceeded":
                raise classify_rate_limit(diagnostics, cause) from exc
            if status in {408, 409} or status >= 500:
                raise GroqRateLimitError(
                    f"Groq API temporary HTTP {status}: {cause}", diagnostics
                ) from exc
            response_text = " ".join(
                str(diagnostics.get(field) or "").lower()
                for field in ("provider_message", "provider_code")
            )
            if status == 400 and any(
                term in response_text for term in ("api key", "api_key", "invalid_api_key")
            ):
                raise GroqKeyRejectedError(
                    f"Groq API key invalid (HTTP 400): {cause}", diagnostics
                ) from exc
            if status == 400:
                error_cls = (
                    GroqStructuredOutputError
                    if str(diagnostics.get("provider_code") or "").lower()
                    == "json_validate_failed"
                    else GroqRecoverableBadRequestError
                )
                raise error_cls(
                    f"Groq API returned a recoverable HTTP 400: {cause}", diagnostics
                ) from exc
            raise GroqError(f"Groq API failed with HTTP {status}: {cause}") from exc

        choices = completion.choices or []
        choice = choices[0] if choices else None
        content = getattr(getattr(choice, "message", None), "content", None)
        text = content.strip() if isinstance(content, str) else ""
        finish_reason = str(getattr(choice, "finish_reason", None) or "unknown")

        usage = getattr(completion, "usage", None)
        prompt_tokens = getattr(usage, "prompt_tokens", None)
        estimate_input = f"{system_instruction}\n\n{prompt}" if system_instruction else prompt
        if isinstance(prompt_tokens, int) and not isinstance(prompt_tokens, bool):
            calibration = self._prompt_token_estimator.observe(estimate_input, prompt_tokens)
            if calibration is not None:
                estimated_before, estimated_after, scale = calibration
                logger.info(
                    "Groq prompt token calibration: request=%s actual_prompt_tokens=%d "
                    "estimated_before=%d estimated_after=%d scale=%.3f",
                    request_label,
                    prompt_tokens,
                    estimated_before,
                    estimated_after,
                    scale,
                )
            else:
                logger.info(
                    "Groq prompt token usage: request=%s actual_prompt_tokens=%d "
                    "estimator_scale=%.3f",
                    request_label,
                    prompt_tokens,
                    self._prompt_token_estimator.scale,
                )

        if self._config.diagnostics_enabled:
            completion_details = getattr(usage, "completion_tokens_details", None)
            logger.info(
                "Groq response diagnostics: model=%s request=%s semantic_attempt=%d "
                "api_attempt=%d elapsed_ms=%d finish_reason=%s choices=%d input_tokens=%s "
                "output_tokens=%s reasoning_tokens=%s total_tokens=%s response_chars=%d "
                "rate_remaining_requests=%s rate_remaining_tokens=%s",
                self._config.model,
                request_label,
                semantic_attempt,
                api_attempt,
                round((self._clock() - started_at) * 1000) if started_at is not None else -1,
                finish_reason,
                len(choices) if isinstance(choices, list) else 0,
                getattr(usage, "prompt_tokens", "unavailable"),
                getattr(usage, "completion_tokens", "unavailable"),
                getattr(completion_details, "reasoning_tokens", "unavailable"),
                getattr(usage, "total_tokens", "unavailable"),
                len(text),
                headers.get("x-ratelimit-remaining-requests", "unavailable")
                if headers
                else "unavailable",
                headers.get("x-ratelimit-remaining-tokens", "unavailable")
                if headers
                else "unavailable",
            )
        if finish_reason == "length":
            raise GroqTruncatedResponseError(
                f"Groq response hit the completion-token limit on {request_label} "
                f"(response_chars={len(text)})."
            )
        if not text:
            raise GroqMalformedResponseError(
                f"Groq returned an empty response (finish_reason={finish_reason})."
            )
        return text

    def process_structured_chunk(
        self,
        chunk_md: str,
        open_index: Optional[int],
        window_entries: Sequence["TocEntry"],
        chunk_index: int,
        total_chunks: int,
        retry_reason: Optional[str] = None,
        temperature: float = 0.1,
        request_attempt: int = 1,
        text_only_scanned_pdf: bool = False,
        previous_tail: str = "",
    ) -> dict[str, Any]:
        """Clean or summarize one English book chunk using shared marker envelopes."""
        if self._language_mode != LANGUAGE_ENGLISH:
            raise ValueError(
                f"GroqFormatter only handles English content, got language_mode={self._language_mode!r}."
            )
        system_instruction, user_prompt = structured_chunk_messages(
            chunk_md=chunk_md,
            open_index=open_index,
            window_entries=window_entries,
            chunk_index=chunk_index,
            total_chunks=total_chunks,
            language_mode=LANGUAGE_ENGLISH,
            source_mode=self._source_mode,
            retry_reason=retry_reason,
            text_only_scanned_pdf=text_only_scanned_pdf,
            previous_tail=previous_tail,
            page_hint_slack_pages=PAGE_HINT_SLACK_PAGES,
            processing_mode=self._processing_mode,
            marker_delimited=True,
        )
        pages = [int(page) for page in re.findall(r"<!--\s*page\s+(\d+)\s*-->", chunk_md)]
        page_range = f"{min(pages)}-{max(pages)}" if pages else "not present"
        logger.info(
            "PDF Groq input chunk=%d/%d pages=%s chars=%d open_index=%s "
            "toc_window_entries=%d language=%s source=%s",
            chunk_index + 1,
            total_chunks,
            page_range,
            len(chunk_md),
            open_index,
            len(window_entries),
            self._language_mode,
            self._source_mode,
        )
        raw = self.generate_text(
            user_prompt,
            system_instruction=system_instruction,
            temperature=temperature,
            request_label=f"structured_chunk={chunk_index + 1}/{total_chunks}",
            semantic_attempt=request_attempt,
        )
        parsed = parse_marked_segments(
            raw,
            window_entries,
            open_index,
            error_cls=GroqMalformedResponseError,
            provider_name="Groq",
        )
        logger.info(
            "PDF Groq output chunk=%d/%d segments=%d",
            chunk_index + 1,
            total_chunks,
            len(parsed["segments"]),
        )
        return parsed


__all__ = [
    "DEFAULT_MAX_RETRY_WINDOW_SECONDS",
    "MIN_STRUCTURED_COMPLETION_TOKENS",
    "GroqConfig",
    "GroqConfigError",
    "GroqDailyQuotaExceededError",
    "GroqError",
    "GroqFormatter",
    "GroqKeyRejectedError",
    "GroqMalformedResponseError",
    "GroqPermissionError",
    "GroqRateLimitError",
    "GroqRecoverableBadRequestError",
    "GroqRequestTooLargeError",
    "GroqRetryWindowExceededError",
    "GroqStructuredOutputError",
    "GroqTruncatedResponseError",
    "classify_rate_limit",
    "retry_after_seconds",
]
