from __future__ import annotations

import json
import sys
from types import ModuleType, SimpleNamespace
from typing import Any

from worker.chapter_accumulator import ChapterContinuationAccumulator
from worker.groq_client import (
    GroqConfig,
    GroqFormatter,
    GroqRateLimitError,
    GroqRequestTooLargeError,
    GroqStructuredOutputError,
    _classify_rate_limit,
    estimate_prompt_tokens,
)
from worker.groq_token_budget import (
    fit_completion_tokens_to_remaining_tpm,
    parse_groq_tpm_window,
)
from worker.pdf_job_resume import _process_chunk_with_recovery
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
    chapter_markdown = (
        "First Chapter\n\n"
        "This complete chapter text is retained in the structured response."
    )
    chunk_markdown = f"<!-- page 1 -->\n\n{chapter_markdown}"
    response = {
        "segments": [
            {
                "chapter_index": 1,
                "title": "First Chapter",
                "source_start": "First Chapter",
                "markdown": chapter_markdown,
            }
        ]
    }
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
        return json.dumps(response)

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
