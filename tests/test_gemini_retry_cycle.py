import io
import json
from urllib.error import HTTPError
import pytest

from worker.gemini_client import (
    MAX_RETRY_WINDOW_SECONDS,
    GeminiConfig,
    GeminiError,
    GeminiFormatter,
)


def _http_error(code: int, message: str) -> HTTPError:
    body = json.dumps({"error": {"message": message}}).encode("utf-8")
    return HTTPError(
        url="https://example.test",
        code=code,
        msg="err",
        hdrs=None,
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


def test_retry_cycle_stops_after_30_minute_deadline_and_raises_error():
    now = 0.0
    slept: list[float] = []

    def clock():
        return now

    def sleep(sec: float):
        nonlocal now
        slept.append(sec)
        now += sec

    def always_429(req, timeout=0):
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

    # Should have waited in 60s steps across cycles up to 1800s without exceeding deadline
    assert now <= 1800.0
    assert sum(slept) >= 1740.0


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
