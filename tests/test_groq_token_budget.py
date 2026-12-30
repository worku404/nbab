from __future__ import annotations

import sys
from types import ModuleType, SimpleNamespace
from typing import Any

from worker.chapters.chapter_accumulator import ChapterContinuationAccumulator
from worker.formatters.groq_client import (
    MIN_STRUCTURED_COMPLETION_TOKENS,
    GroqConfig,
    GroqDailyQuotaExceededError,
    GroqFormatter,
    GroqMalformedResponseError,
    GroqRateLimitError,
    GroqRequestTooLargeError,
    GroqStructuredOutputError,
    classify_rate_limit as _classify_rate_limit,
)
from worker.formatters.groq_token_budget import (
    estimate_prompt_tokens,
    fit_completion_tokens_to_remaining_tpm,
    is_groq_tpd_limit,
    parse_groq_tpm_window,
)
from worker.formatters.segment_markers import (
    SEGMENT_END_MARKER,
    format_segment_open_marker,
    parse_marked_segments,
)
from worker.pdf_job_resume import _process_chunk_with_recovery
from worker.prompts import structured_chunk_messages
from worker.toc_detector import TocEntry


def _stub_groq_sdk(monkeypatch) -> None:
    sdk = ModuleType("groq")
    sdk.__dict__["Groq"] = lambda **_kwargs: SimpleNamespace()
    monkeypatch.setitem(sys.modules, "groq", sdk)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


def test_groq_tpm_diagnostics_detect_live_usage_and_fit_completion_budget() -> None:
    diagnostics = {
        "provider_code": "rate_limit_exceeded",
        "provider_message": (
            "Rate limit reached on tokens per minute (TPM): "
            "Limit 8,000, Used 1,968, Requested 6,139."
        ),
        "rate_remaining_tokens": "6,032",
    }

    window = parse_groq_tpm_window(diagnostics)
    assert window is not None
    assert window.limit_tokens == 8000
    assert window.used_tokens == 1968
    assert window.requested_tokens == 6139
    assert window.remaining_tokens == 6032
    assert isinstance(_classify_rate_limit(diagnostics, "TPM exhausted"), GroqRateLimitError)
    assert not isinstance(_classify_rate_limit(diagnostics, "TPM exhausted"), GroqRequestTooLargeError)

    fitted_cap = fit_completion_tokens_to_remaining_tpm(
        current_completion_tokens=4096,
        estimated_prompt_tokens=2100,
        remaining_tokens=window.remaining_tokens,
        safety_margin=512,
        minimum_completion_tokens=256,
    )
    assert fitted_cap == 3420


def test_groq_rate_limit_reduces_completion_cap_before_retry(monkeypatch) -> None:
    _stub_groq_sdk(monkeypatch)
    clock = FakeClock()
    formatter = GroqFormatter(
        config=GroqConfig(
            api_keys=("test-groq-key",),
            api_key_names=("GROQ_API_KEY",),
            max_retry_window_seconds=30,
        ),
        sleep_fn=clock.sleep,
        backoff_seconds=(1.0,),
        clock_fn=clock,
    )
    calls: list[dict[str, Any]] = []

    def fail_once_then_succeed(
        _api_key: str, prompt: str, **kwargs: Any
    ) -> str:
        calls.append({"prompt": prompt, **kwargs})
        if len(calls) == 1:
            raise GroqRateLimitError(
                "temporary TPM exhaustion",
                {
                    "provider_message": (
                        "tokens per minute (TPM): Limit 8000, Used 4000, Requested 6139"
                    ),
                    "rate_remaining_tokens": "4000",
                    "retry_after": "2",
                },
            )
        return "ok"

    monkeypatch.setattr(formatter, "_call_api", fail_once_then_succeed)

    assert formatter.generate_text(
        "short test prompt", request_label="structured_chunk=1/77"
    ) == "ok"

    assert len(calls) == 2
    assert calls[0]["max_completion_tokens"] == 4096
    assert calls[1]["max_completion_tokens"] < calls[0]["max_completion_tokens"]
    assert calls[1]["max_completion_tokens"] <= (
        4000 - estimate_prompt_tokens(calls[1]["prompt"]) - formatter._config.tpm_safety_margin
    )
    assert clock.sleeps == [2.0]


def test_groq_retry_wait_uses_maximum_retry_after_seen_for_all_keys(monkeypatch) -> None:
    _stub_groq_sdk(monkeypatch)
    clock = FakeClock()
    formatter = GroqFormatter(
        config=GroqConfig(
            api_keys=("test-groq-key-1", "test-groq-key-2"),
            api_key_names=("GROQ_API1_KEY", "GROQ_API2_KEY"),
            max_retry_window_seconds=30,
        ),
        sleep_fn=clock.sleep,
        backoff_seconds=(1.0,),
        clock_fn=clock,
    )
    calls = 0

    def fail_first_round_then_succeed(*_args: Any, **_kwargs: Any) -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise GroqRateLimitError("first key", {"retry_after": "8"})
        if calls == 2:
            raise GroqRateLimitError("second key", {"retry_after": "2"})
        return "ok"

    monkeypatch.setattr(formatter, "_call_api", fail_first_round_then_succeed)

    assert formatter.generate_text("small prompt") == "ok"
    assert calls == 3
    assert clock.sleeps == [8.0]


def test_structured_output_400_then_tpm_retry_recovers_without_source_fallback(
    monkeypatch,
) -> None:
    _stub_groq_sdk(monkeypatch)
    clock = FakeClock()
    formatter = GroqFormatter(
        config=GroqConfig(
            api_keys=("test-groq-key",),
            api_key_names=("GROQ_API_KEY",),
            max_retry_window_seconds=30,
        ),
        sleep_fn=clock.sleep,
        backoff_seconds=(1.0,),
        clock_fn=clock,
    )
    chapter_markdown = "This complete chapter text is retained in the response."
    chunk_markdown = f"<!-- page 1 -->\n\nFirst Chapter\n\n{chapter_markdown}"
    response = (
        "<<<SEGMENT chapter_index=1>>>\n"
        "<<<SOURCE_START>>>First Chapter<<<END_SOURCE_START>>>\n"
        f"{chapter_markdown}\n"
        "<<<END_SEGMENT>>>"
    )
    api_calls: list[dict[str, Any]] = []

    def scripted_api_call(_api_key: str, prompt: str, **kwargs: Any) -> str:
        api_calls.append({"prompt": prompt, **kwargs})
        if len(api_calls) == 1:
            raise GroqStructuredOutputError(
                "Groq API returned HTTP 400: code=json_validate_failed"
            )
        if len(api_calls) == 2:
            raise GroqRateLimitError(
                "temporary TPM exhaustion",
                {
                    "provider_message": (
                        "Rate limit on tokens per minute (TPM): "
                        "Limit 8000, Used 3000, Requested 6139"
                    ),
                    "rate_remaining_tokens": "5000",
                    "retry_after": "2",
                },
            )
        return response

    monkeypatch.setattr(formatter, "_call_api", scripted_api_call)
    accumulator = ChapterContinuationAccumulator(
        [TocEntry(1, "1", "First Chapter", 1)]
    )
    processor = SimpleNamespace(
        _formatter=formatter,
        _job_repo=SimpleNamespace(add_event=lambda *_args, **_kwargs: None),
    )

    closed, _tail, indices = _process_chunk_with_recovery(
        processor=processor,
        job_id="groq-recovery-test",
        accumulator=accumulator,
        chunk_md=chunk_markdown,
        chunk_index=0,
        total_chunks=1,
        is_scanned=False,
        text_only_scanned_pdf=False,
        is_final_chunk=True,
        previous_tail="",
        formatter=formatter,
    )

    assert len(api_calls) == 3
    assert [call["semantic_attempt"] for call in api_calls] == [1, 2, 2]
    assert api_calls[2]["max_completion_tokens"] < api_calls[1]["max_completion_tokens"]
    assert clock.sleeps == [2.0]
    assert indices == [1]
    assert len(closed) == 1
    assert closed[0].markdown == chapter_markdown
    assert "Raw source text was retained" not in closed[0].review_note


def test_groq_call_api_uses_system_and_user_messages_with_low_reasoning(monkeypatch) -> None:
    _stub_groq_sdk(monkeypatch)
    formatter = GroqFormatter(
        config=GroqConfig(
            api_keys=("test-groq-key",),
            api_key_names=("GROQ_API_KEY",),
        )
    )
    captured_body: dict[str, Any] = {}

    def fake_create(**kwargs: Any) -> Any:
        captured_body.update(kwargs)
        completion = SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content="<<<SEGMENT chapter_index=null>>>\n<<<END_SEGMENT>>>"),
                    finish_reason="stop",
                )
            ],
            usage=None,
        )
        return SimpleNamespace(headers={}, parse=lambda: completion)

    formatter._client = SimpleNamespace(
        with_options=lambda **_kwargs: SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(
                    with_raw_response=SimpleNamespace(create=fake_create)
                )
            )
        )
    )

    result = formatter._call_api(
        "test-groq-key",
        "user chunk prompt",
        system_instruction="system policy prompt",
        temperature=0.1,
        request_label="structured_chunk=1/1",
        semantic_attempt=1,
        api_attempt=1,
        started_at=0.0,
        timeout_seconds=30.0,
    )
    assert "<<<SEGMENT chapter_index=null>>>" in result
    assert captured_body["messages"] == [
        {"role": "system", "content": "system policy prompt"},
        {"role": "user", "content": "user chunk prompt"},
    ]
    assert "response_format" not in captured_body
    assert captured_body["reasoning_effort"] == "low"
    assert captured_body["include_reasoning"] is False


def test_prompt_marker_example_parses_verbatim() -> None:
    window = [TocEntry(1, "1", "First Chapter", 1)]
    system_instruction, _user_prompt = structured_chunk_messages(
        chunk_md="<!-- page 1 -->\nFirst Chapter\nBody text.",
        open_index=None,
        window_entries=window,
        chunk_index=0,
        total_chunks=1,
        language_mode="english",
        source_mode="native",
        marker_delimited=True,
    )
    sample_open = format_segment_open_marker(1)
    assert sample_open in system_instruction
    assert 'chapter_index="1"' not in system_instruction
    start_idx = system_instruction.index(sample_open)
    end_idx = system_instruction.index(SEGMENT_END_MARKER, start_idx) + len(SEGMENT_END_MARKER)
    example_envelope = system_instruction[start_idx:end_idx]

    parsed = parse_marked_segments(
        example_envelope,
        window,
        open_index=None,
        error_cls=GroqMalformedResponseError,
        provider_name="Groq",
    )
    assert parsed["segments"] == [
        {
            "chapter_index": 1,
            "title": "First Chapter",
            "source_start": "short exact source quote",
            "markdown": "Markdown body",
        }
    ]


def test_groq_cancel_check_interrupts_retry_wait(monkeypatch) -> None:
    _stub_groq_sdk(monkeypatch)
    clock = FakeClock()
    cancelled = False

    def cancel_check() -> None:
        if cancelled:
            raise RuntimeError("job cancelled")

    formatter = GroqFormatter(
        config=GroqConfig(
            api_keys=("test-groq-key",),
            api_key_names=("GROQ_API_KEY",),
            max_retry_window_seconds=30,
        ),
        sleep_fn=clock.sleep,
        backoff_seconds=(10.0,),
        clock_fn=clock,
    )
    formatter.set_cancel_check(cancel_check)

    def fail_once(*_args: Any, **_kwargs: Any) -> str:
        nonlocal cancelled
        cancelled = True
        raise GroqRateLimitError("temporary", {"retry_after": "10"})

    monkeypatch.setattr(formatter, "_call_api", fail_once)

    try:
        formatter.generate_text("short prompt", request_label="structured_chunk=1/1")
    except RuntimeError as exc:
        assert "cancelled" in str(exc)
    else:
        raise AssertionError("Expected cancellation during retry wait.")
    assert clock.sleeps == []


def test_groq_rejects_non_english_chunk_context(monkeypatch) -> None:
    _stub_groq_sdk(monkeypatch)
    formatter = GroqFormatter(
        config=GroqConfig(
            api_keys=("test-groq-key",),
            api_key_names=("GROQ_API_KEY",),
        )
    )
    formatter.set_prompt_context("amharic", "native")
    try:
        formatter.process_structured_chunk(
            chunk_md="<!-- page 1 -->\nሰላም",
            open_index=None,
            window_entries=[TocEntry(1, "1", "ምዕራፍ 1", 1)],
            chunk_index=0,
            total_chunks=1,
        )
    except ValueError as exc:
        assert "only handles English" in str(exc)
    else:
        raise AssertionError("Expected GroqFormatter to reject Amharic chunks.")


def test_groq_plain_text_chunk_protocol_parses_chapter_markers(monkeypatch) -> None:
    _stub_groq_sdk(monkeypatch)
    formatter = GroqFormatter(
        config=GroqConfig(
            api_keys=("test-groq-key",),
            api_key_names=("GROQ_API_KEY",),
        )
    )
    window = [
        TocEntry(1, "1", "First Chapter", 1),
        TocEntry(2, "2", "Second Chapter", 4),
    ]
    response = (
        "<<<SEGMENT chapter_index=1>>>\n"
        "Continuation of the first chapter.\n"
        "<<<END_SEGMENT>>>\n"
        "<<<SEGMENT chapter_index=2>>>\n"
        "<<<SOURCE_START>>>Second Chapter<<<END_SOURCE_START>>>\n"
        "The second chapter begins here.\n"
        "<<<END_SEGMENT>>>"
    )
    calls: list[dict[str, Any]] = []

    def fake_generate(prompt: str, **kwargs: Any) -> str:
        calls.append({"prompt": prompt, **kwargs})
        return response

    monkeypatch.setattr(formatter, "generate_text", fake_generate)

    parsed = formatter.process_structured_chunk(
        chunk_md="<!-- page 4 -->\nFirst and second chapter source.",
        open_index=1,
        window_entries=window,
        chunk_index=2,
        total_chunks=4,
    )

    assert [segment["chapter_index"] for segment in parsed["segments"]] == [1, 2]
    assert [segment["title"] for segment in parsed["segments"]] == [
        "First Chapter",
        "Second Chapter",
    ]
    assert parsed["segments"][0]["source_start"] == ""
    assert parsed["segments"][1]["source_start"] == "Second Chapter"
    assert parsed["segments"][1]["markdown"] == "The second chapter begins here."
    assert "<<<SEGMENT chapter_index=1>>>" in calls[0]["system_instruction"]
    assert 'chapter_index="1"' not in calls[0]["system_instruction"]
    assert "Return ONLY valid JSON" not in calls[0]["system_instruction"]


def test_groq_prompt_estimator_calibrates_from_provider_usage(monkeypatch) -> None:
    _stub_groq_sdk(monkeypatch)
    formatter = GroqFormatter(
        config=GroqConfig(
            api_keys=("test-groq-key",),
            api_key_names=("GROQ_API_KEY",),
        )
    )
    calls: list[dict[str, Any]] = []

    def fake_create(**kwargs: Any) -> Any:
        calls.append(kwargs)
        completion = SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content="ok"),
                    finish_reason="stop",
                )
            ],
            usage=SimpleNamespace(
                prompt_tokens=2000,
                completion_tokens=8,
                total_tokens=2008,
                completion_tokens_details=SimpleNamespace(reasoning_tokens=0),
            ),
        )
        return SimpleNamespace(headers={}, parse=lambda: completion)

    formatter._client = SimpleNamespace(
        with_options=lambda **_kwargs: SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(
                    with_raw_response=SimpleNamespace(create=fake_create)
                )
            )
        )
    )

    prompt = "x" * 10000
    assert formatter.generate_text(prompt, request_label="structured_chunk=1/2") == "ok"
    assert formatter.generate_text(prompt, request_label="structured_chunk=2/2") == "ok"

    assert calls[0]["max_completion_tokens"] < calls[1]["max_completion_tokens"]
    assert formatter._prompt_token_estimator.scale < 1.0


def test_groq_tpd_is_not_parsed_as_a_tpm_window_or_retried(monkeypatch) -> None:
    diagnostics = {
        "provider_code": "rate_limit_exceeded",
        "provider_message": (
            "Rate limit reached on tokens per day (TPD): Limit 200,000, "
            "Used 198,649, Requested 5,121."
        ),
        "rate_remaining_tokens": "8,000",
        "retry_after": "388",
    }
    assert is_groq_tpd_limit(diagnostics)
    assert parse_groq_tpm_window(diagnostics) is None
    assert isinstance(
        _classify_rate_limit(diagnostics, "daily quota"),
        GroqDailyQuotaExceededError,
    )

    _stub_groq_sdk(monkeypatch)
    clock = FakeClock()
    formatter = GroqFormatter(
        config=GroqConfig(
            api_keys=("test-groq-key-1", "test-groq-key-2"),
            api_key_names=("GROQ_API1_KEY", "GROQ_API2_KEY"),
            max_retry_window_seconds=30,
        ),
        sleep_fn=clock.sleep,
        backoff_seconds=(1.0,),
        clock_fn=clock,
    )
    calls: list[str] = []

    def always_daily_quota(api_key: str, _prompt: str, **_kwargs: Any) -> str:
        calls.append(api_key)
        raise _classify_rate_limit(diagnostics, "daily limit")

    monkeypatch.setattr(formatter, "_call_api", always_daily_quota)

    try:
        formatter.generate_text("small prompt")
    except GroqDailyQuotaExceededError as exc:
        assert "every configured key" in str(exc)
        assert exc.diagnostics["quota_period"] == "day"
        assert exc.diagnostics["retry_after"] == 388.0
    else:
        raise AssertionError("Expected daily quota exhaustion to stop the request.")

    assert len(calls) == 2
    assert clock.sleeps == []


def test_groq_structured_chunk_waits_instead_of_shrinking_below_floor(monkeypatch) -> None:
    _stub_groq_sdk(monkeypatch)
    clock = FakeClock()
    formatter = GroqFormatter(
        config=GroqConfig(
            api_keys=("test-groq-key",),
            api_key_names=("GROQ_API_KEY",),
            max_retry_window_seconds=30,
            tpm_limit=8000,
            tpm_safety_margin=512,
        ),
        sleep_fn=clock.sleep,
        backoff_seconds=(1.0,),
        clock_fn=clock,
    )
    prompt = "x" * 10000
    est_tokens = estimate_prompt_tokens(prompt)
    assert est_tokens < 8000 - 512 - MIN_STRUCTURED_COMPLETION_TOKENS

    calls: list[dict[str, Any]] = []

    def fail_low_tpm_then_succeed(_api_key: str, _prompt: str, **kwargs: Any) -> str:
        calls.append(kwargs)
        if len(calls) == 1:
            # Remaining tokens leave less than MIN_STRUCTURED_COMPLETION_TOKENS.
            remaining = est_tokens + 512 + (MIN_STRUCTURED_COMPLETION_TOKENS - 500)
            raise GroqRateLimitError(
                "temporary TPM exhaustion",
                {
                    "provider_message": f"tokens per minute (TPM): Limit 8000, Used {8000 - remaining}",
                    "rate_remaining_tokens": str(remaining),
                    "retry_after": "5",
                },
            )
        return "ok"

    monkeypatch.setattr(formatter, "_call_api", fail_low_tpm_then_succeed)

    assert formatter.generate_text(
        prompt, request_label="structured_chunk=8/77"
    ) == "ok"
    assert len(calls) == 2
    assert calls[0]["max_completion_tokens"] >= MIN_STRUCTURED_COMPLETION_TOKENS
    assert calls[1]["max_completion_tokens"] == calls[0]["max_completion_tokens"]
    assert clock.sleeps == [5.0]


def test_groq_structured_chunk_rejects_prompt_leaving_below_floor(monkeypatch) -> None:
    _stub_groq_sdk(monkeypatch)
    formatter = GroqFormatter(
        config=GroqConfig(
            api_keys=("test-groq-key",),
            api_key_names=("GROQ_API_KEY",),
            tpm_limit=8000,
            tpm_safety_margin=512,
        )
    )
    # Prompt fits >256 output tokens but leaves less than MIN_STRUCTURED_COMPLETION_TOKENS.
    prompt = "x" * 15000
    est_tokens = estimate_prompt_tokens(prompt)
    available = 8000 - 512 - est_tokens
    assert 256 <= available < MIN_STRUCTURED_COMPLETION_TOKENS

    try:
        formatter.generate_text(prompt, request_label="structured_chunk=8/77")
    except GroqRequestTooLargeError as exc:
        assert str(MIN_STRUCTURED_COMPLETION_TOKENS) in str(exc)
    else:
        raise AssertionError("Expected GroqRequestTooLargeError when below structured floor.")


def test_small_chunk_skips_validation_bisection() -> None:
    chunk_md = "<!-- page 15 -->\n\n" + ("Small Amharic chunk sentence. " * 25)
    assert 400 < len(chunk_md) < 1500

    class AlwaysBadRequestFormatter:
        def __init__(self) -> None:
            self.calls: list[dict[str, Any]] = []

        def process_structured_chunk(self, **kwargs: Any) -> dict[str, Any]:
            self.calls.append(kwargs)
            raise GroqStructuredOutputError(
                "Groq API returned a recoverable HTTP 400: code=json_validate_failed"
            )

    formatter = AlwaysBadRequestFormatter()
    processor = SimpleNamespace(
        _formatter=formatter,
        _job_repo=SimpleNamespace(add_event=lambda *_args, **_kwargs: None),
    )
    accumulator = ChapterContinuationAccumulator([TocEntry(1, "1", "First Chapter", 1)])

    closed, _tail, _indices = _process_chunk_with_recovery(
        processor=processor,
        job_id="small-chunk-no-bisect",
        accumulator=accumulator,
        chunk_md=chunk_md,
        chunk_index=7,
        total_chunks=77,
        is_scanned=True,
        text_only_scanned_pdf=True,
        is_final_chunk=True,
        previous_tail="",
        formatter=formatter,
    )

    assert len(formatter.calls) == 2
    assert len(closed) == 1
    assert "Raw source text was retained" in closed[0].review_note
