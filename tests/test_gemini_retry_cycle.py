import io
import json
from email.message import Message
from urllib.error import HTTPError

import pytest

from worker.providers.gemini import (
    MAX_RETRY_WINDOW_SECONDS,
    GeminiConfig,
    GeminiError,
    GeminiFormatter,
    GeminiKeyPool,
)
from worker.providers.gemini.errors import MAX_QUOTA_COOLDOWN_SECONDS
from worker.providers.key_pool import key_fingerprint


def _http_error(
    code: int, message: str, retry_after: str | None = None
) -> HTTPError:
    body = json.dumps({"error": {"message": message}}).encode("utf-8")
    headers = Message()
    if retry_after is not None:
        headers["Retry-After"] = retry_after
    return HTTPError(
        url="https://example.test",
        code=code,
        msg="err",
        hdrs=headers,
        fp=io.BytesIO(body),
    )


def _ok_response(text: str):
    payload = json.dumps(
        {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": text}]}}]}
    ).encode("utf-8")

    class _Resp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return payload

    return _Resp()


def test_default_retry_window_is_30_minutes():
    cfg = GeminiConfig.from_env({"GEMINI_API_KEY": "k1"})
    assert cfg.max_retry_window_seconds == MAX_RETRY_WINDOW_SECONDS == 1800


def test_retry_cycle_waits_for_shortest_cooldown_and_recovers():
    now = 100.0
    slept: list[float] = []
    calls: list[str] = []

    def clock():
        return now

    def sleep(sec: float):
        nonlocal now
        slept.append(sec)
        now += sec

    def fake_urlopen(req, timeout=0):
        calls.append(req.full_url)
        # Cycle 1: 3.5 gets 429 (60s cooldown), 3.1 gets 503 (20s cooldown)
        if len(calls) == 1:
            assert "gemini-3.5-flash-lite" in req.full_url
            raise _http_error(429, "Quota exceeded")
        if len(calls) == 2:
            assert "gemini-3.1-flash-lite" in req.full_url
            raise _http_error(503, "Temporarily unavailable")
        # Cycle 2 (after waiting 20s): 3.5 is still in 60s cooldown, so 3.1 runs and succeeds
        assert "gemini-3.1-flash-lite" in req.full_url
        return _ok_response("recovered-after-cooldown")

    events: list[dict] = []
    fmt = GeminiFormatter(
        config=GeminiConfig(
            api_keys=("k1",),
            model="gemini-3.5-flash-lite",
            fallback_model="gemini-3.1-flash-lite",
        ),
        urlopen_fn=fake_urlopen,
        clock_fn=clock,
        sleep_fn=sleep,
    )
    fmt.set_retry_observer(events.append)

    out = fmt.generate_text("hello", request_label="chunk_1")
    assert out == "recovered-after-cooldown"
    assert sum(slept) == pytest.approx(20.0)
    assert any(e.get("event_type") == "gemini_cooldown_wait" for e in events)
    assert len(calls) == 3


def test_zero_retry_window_runs_one_primary_and_fallback_key_sweep():
    now = [0.0]
    calls: list[str] = []
    slept: list[float] = []

    def always_429(req, timeout=0):
        calls.append(req.full_url)
        now[0] += 1.0
        raise _http_error(429, "Quota exceeded")

    fmt = GeminiFormatter(
        config=GeminiConfig(
            api_keys=("k1", "k2"),
            model="gemini-primary",
            fallback_model="gemini-fallback",
            max_retry_window_seconds=0,
        ),
        urlopen_fn=always_429,
        clock_fn=lambda: now[0],
        shuffle_fn=lambda items: None,
        sleep_fn=slept.append,
    )

    with pytest.raises(GeminiError, match="over quota right now"):
        fmt.generate_text("hello")

    assert len(calls) == 4
    assert "gemini-primary" in calls[0] and "gemini-primary" in calls[1]
    assert "gemini-fallback" in calls[2] and "gemini-fallback" in calls[3]
    assert slept == []


def test_retry_cycle_stops_after_30_minute_deadline_and_raises_error():
    now = 0.0
    slept: list[float] = []
    call_times: list[float] = []

    def clock():
        return now

    def sleep(sec: float):
        nonlocal now
        slept.append(sec)
        now += sec

    def always_429(req, timeout=0):
        call_times.append(now)
        raise _http_error(429, "Quota exceeded")

    fmt = GeminiFormatter(
        config=GeminiConfig(
            api_keys=("k1",),
            model="gemini-3.5-flash-lite",
            fallback_model="gemini-3.1-flash-lite",
            max_retry_window_seconds=1800,
        ),
        urlopen_fn=always_429,
        clock_fn=clock,
        sleep_fn=sleep,
    )

    with pytest.raises(GeminiError, match="over quota right now"):
        fmt.generate_text("hello")

    # Wait up to the deadline, but do not start another request at/after it.
    assert now == pytest.approx(MAX_RETRY_WINDOW_SECONDS)
    assert sum(slept) == pytest.approx(MAX_RETRY_WINDOW_SECONDS)
    assert call_times
    assert all(at < MAX_RETRY_WINDOW_SECONDS for at in call_times)


def test_long_retry_after_waits_cancellably_until_remaining_retry_budget():
    now = 25.0
    slept: list[float] = []
    calls = 0

    def clock():
        return now

    def sleep(sec: float):
        nonlocal now
        slept.append(sec)
        now += sec

    def long_retry_after(req, timeout=0):
        nonlocal calls
        calls += 1
        raise _http_error(429, "Quota exceeded", retry_after="3600")

    fmt = GeminiFormatter(
        config=GeminiConfig(
            api_keys=("k1",),
            model="gemini-3.5-flash-lite",
            fallback_model=None,
        ),
        urlopen_fn=long_retry_after,
        clock_fn=clock,
        sleep_fn=sleep,
    )

    with pytest.raises(GeminiError, match="over quota right now") as exc_info:
        fmt.generate_text("hello")

    assert 3600 <= exc_info.value.retry_after_seconds <= 3630
    assert now == pytest.approx(25.0 + MAX_RETRY_WINDOW_SECONDS)
    assert sum(slept) == pytest.approx(MAX_RETRY_WINDOW_SECONDS)
    assert max(slept) <= 5.0
    assert calls == 1


def test_retry_deadline_caps_each_key_timeout_and_prevents_fallback():
    now = [0.0]
    attempts: list[tuple[float, float, str]] = []

    def fake_urlopen(req, timeout=0):
        attempts.append((now[0], timeout, req.full_url))
        if len(attempts) == 1:
            now[0] += 6.0
        elif len(attempts) == 2:
            now[0] += timeout
        else:
            raise AssertionError("request started after the retry deadline")
        raise _http_error(429, "Quota exceeded")

    fmt = GeminiFormatter(
        config=GeminiConfig(
            api_keys=("k1", "k2"),
            model="gemini-primary",
            fallback_model="gemini-fallback",
            timeout_seconds=30,
            max_retry_window_seconds=10,
        ),
        urlopen_fn=fake_urlopen,
        clock_fn=lambda: now[0],
        shuffle_fn=lambda items: None,
    )

    with pytest.raises(GeminiError, match="over quota right now"):
        fmt.generate_text("hello")

    assert [attempt[0] for attempt in attempts] == pytest.approx([0.0, 6.0])
    assert [attempt[1] for attempt in attempts] == pytest.approx([10.0, 4.0])
    assert all(start < 10.0 for start, _, _ in attempts)
    assert now[0] == pytest.approx(10.0)
    assert all("gemini-fallback" not in url for _, _, url in attempts)


def test_unsupported_model_cooldown_does_not_wait_for_retry_window():
    slept: list[float] = []
    calls: list[str] = []

    def unsupported(req, timeout=0):
        calls.append(req.full_url)
        raise _http_error(404, "Model not found")

    fmt = GeminiFormatter(
        config=GeminiConfig(
            api_keys=("k1",),
            model="gemini-unsupported",
            fallback_model="gemini-also-unsupported",
        ),
        urlopen_fn=unsupported,
        sleep_fn=slept.append,
    )

    with pytest.raises(GeminiError, match="unavailable"):
        fmt.generate_text("hello")

    assert len(calls) == 2
    assert slept == []


def test_repeated_429_backoff_is_bounded_respects_retry_after_and_resets():
    now = 0.0
    pool = GeminiKeyPool(
        ("k1",),
        clock_fn=lambda: now,
        shuffle_fn=lambda items: None,
        jitter_fn=lambda _low, high: high,
    )
    fingerprint = key_fingerprint("k1")

    first = pool.record_failure(
        key_index=1,
        api_key="k1",
        fingerprint=fingerprint,
        model_name="gemini-test",
        status_code=429,
        message="Quota exceeded",
        retry_after=30,
        elapsed_ms=0,
    )
    assert first["retry_after_seconds"] == 66

    now += 66
    pool.partition_keys("gemini-test")
    second = pool.record_failure(
        key_index=1,
        api_key="k1",
        fingerprint=fingerprint,
        model_name="gemini-test",
        status_code=429,
        message="Quota exceeded",
        retry_after=30,
        elapsed_ms=0,
    )
    assert second["retry_after_seconds"] == 132

    now += 132
    pool.partition_keys("gemini-test")
    provider_minimum = pool.record_failure(
        key_index=1,
        api_key="k1",
        fingerprint=fingerprint,
        model_name="gemini-test",
        status_code=429,
        message="Quota exceeded",
        retry_after=500,
        elapsed_ms=0,
    )
    assert provider_minimum["retry_after_seconds"] == 530

    now += 530
    pool.partition_keys("gemini-test")
    pool.record_success(fingerprint=fingerprint, model_name="gemini-test")
    after_success = pool.record_failure(
        key_index=1,
        api_key="k1",
        fingerprint=fingerprint,
        model_name="gemini-test",
        status_code=429,
        message="Quota exceeded",
        retry_after=30,
        elapsed_ms=0,
    )
    assert after_success["retry_after_seconds"] == 66

    capped_backoff = after_success
    for _ in range(11):
        capped_backoff = pool.record_failure(
            key_index=1,
            api_key="k1",
            fingerprint=fingerprint,
            model_name="gemini-test",
            status_code=429,
            message="Quota exceeded",
            retry_after=30,
            elapsed_ms=0,
        )
    assert capped_backoff["retry_after_seconds"] == MAX_QUOTA_COOLDOWN_SECONDS


def test_retry_cycle_does_not_wait_on_400_or_401_and_honors_cancel_check():
    now = 0.0
    slept: list[float] = []

    def clock():
        return now

    def sleep(sec: float):
        nonlocal now
        slept.append(sec)
        now += sec

    fmt_401 = GeminiFormatter(
        config=GeminiConfig(
            api_keys=("k1",),
            model="gemini-3.5-flash-lite",
            fallback_model="gemini-3.1-flash-lite",
        ),
        urlopen_fn=lambda req, timeout=0: (_ for _ in ()).throw(_http_error(401, "Invalid key")),
        clock_fn=clock,
        sleep_fn=sleep,
    )
    with pytest.raises(GeminiError, match="rejected"):
        fmt_401.generate_text("hello")
    assert slept == []

    # Cancel during cooldown sleep exits on the first sleep slice check
    cancel_calls = 0

    def cancel_on_sleep():
        nonlocal cancel_calls
        cancel_calls += 1
        if cancel_calls >= 3:
            raise RuntimeError("JOB_CANCELLED")

    fmt_cancel = GeminiFormatter(
        config=GeminiConfig(
            api_keys=("k1",),
            model="gemini-3.5-flash-lite",
            fallback_model="gemini-3.1-flash-lite",
        ),
        urlopen_fn=lambda req, timeout=0: (_ for _ in ()).throw(_http_error(429, "Quota exceeded")),
        clock_fn=clock,
        sleep_fn=sleep,
    )
    fmt_cancel.set_cancel_check(cancel_on_sleep)
    with pytest.raises(RuntimeError, match="JOB_CANCELLED"):
        fmt_cancel.generate_text("hello")
    assert sum(slept) <= 10.0
