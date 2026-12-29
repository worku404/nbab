import io
import json
import logging
import re
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.error import HTTPError
import pytest

from app import create_app
from app.services.book_repository import BookStatus
from app.services.pdf_jobs import JobStatus
from app.services.storage import B2S3Config, B2StorageService
from worker.chapters.chapter_accumulator import ChapterContinuationAccumulator, ClosedChapter, smart_join_parts
from worker.chapters.chapter_builder import ChapterBuilder
from worker.chapters.chapter_errors import ChunkValidationError
from worker.chapters.chapter_response_validation import validate_chunk_response
from worker.formatters.gemini_client import (
    DEFAULT_GEMINI_MODEL,
    DEFAULT_TIMEOUT_SECONDS,
    GeminiConfig,
    GeminiConfigError,
    GeminiError,
    GeminiFormatter,
    GeminiKeyPool,
    GeminiTruncatedResponseError,
)
from worker.pdf_pipeline import (
    ExtractedBook,
    ExtractedImage,
    PdfExtractionError,
    PdfExtractor,
    PdfJobProcessor,
)
from worker.prompts import METADATA_SCHEMA
from worker.stages.s6_format_chunks import apply_structured_chunk_result
from worker.toc_detector import (
    TocEntry,
    TocDetectionResult,
    apply_skip_filter,
    calibrate_page_hints,
    detect_toc,
)


def _tiny_webp_cover() -> bytes:
    from PIL import Image

    output = io.BytesIO()
    Image.new("RGB", (2, 3), "navy").save(output, format="WEBP")
    return output.getvalue()


class FakeS3Client:
    def __init__(self):
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.head_object_calls = 0
        self.list_objects_calls = 0

    def put_object(self, Bucket, Key, Body, ContentType):
        self.objects[Key] = (Body, ContentType)

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise KeyError(Key)
        return {"Body": io.BytesIO(self.objects[Key][0])}

    def head_object(self, Bucket, Key):
        self.head_object_calls += 1
        if Key not in self.objects:
            error = RuntimeError(f"No such key: {Key}")
            error.response = {
                "ResponseMetadata": {"HTTPStatusCode": 404},
                "Error": {"Code": "NoSuchKey"},
            }
            raise error
        return {}

    def list_objects_v2(self, Bucket, Prefix, MaxKeys=1000, ContinuationToken=None):
        self.list_objects_calls += 1
        keys = sorted(key for key in self.objects if key.startswith(Prefix))
        start = int(ContinuationToken or 0)
        page = keys[start : start + MaxKeys]
        truncated = start + MaxKeys < len(keys)
        return {
            "Contents": [{"Key": key} for key in page],
            "IsTruncated": truncated,
            "NextContinuationToken": str(start + MaxKeys) if truncated else None,
        }

    def delete_object(self, Bucket, Key):
        self.objects.pop(Key, None)


class FakeExtractor(PdfExtractor):
    def __init__(self, result: ExtractedBook | Exception):
        self._result = result

    def extract(
        self,
        pdf_path: Path,
        work_dir: Path,
        progress_callback: Optional[Callable[[int, int], None]] = None,
    ) -> ExtractedBook:
        if isinstance(self._result, Exception):
            raise self._result
        if progress_callback is not None:
            for completed_pages in range(1, self._result.page_count + 1):
                progress_callback(completed_pages, self._result.page_count)
        return self._result

    def detect_toc(
        self,
        pdf_path: Path,
        work_dir: Path,
        formatter: GeminiFormatter,
        language_callback: Optional[Callable[[str, str], None]] = None,
        preview_progress_callback: Optional[Callable[[int, int], None]] = None,
        require_english_only: bool = False,
        allow_amharic_native: bool = False,
    ) -> TocDetectionResult:
        if isinstance(self._result, Exception):
            raise self._result
        return detect_toc(
            raw_markdown=self._result.raw_markdown,
            pdf_toc=self._result.pdf_toc,
            formatter=formatter,
        )


def test_gemini_config_defaults_and_fails_fast():
    with pytest.raises(GeminiConfigError, match="GEMINI_API_KEY"):
        GeminiConfig.from_env({})

    with pytest.raises(GeminiConfigError, match="GEMINI_TIMEOUT_SECONDS"):
        GeminiConfig.from_env({"GEMINI_API_KEY": "k1", "GEMINI_TIMEOUT_SECONDS": "abc"})

    with pytest.raises(GeminiConfigError, match="GEMINI_MAX_OUTPUT_TOKENS"):
        GeminiConfig.from_env({"GEMINI_API_KEY": "k1", "GEMINI_MAX_OUTPUT_TOKENS": "0"})

    cfg = GeminiConfig.from_env(
        {
            "GEMINI_API_KEY": "k1",
            "API2_KEY": "k2",
            "API3_KEY": "k1",  # duplicate ignored
        }
    )
    assert cfg.model == DEFAULT_GEMINI_MODEL == "gemini-3.5-flash-lite"
    assert cfg.fallback_model == "gemini-3.1-flash-lite"
    assert cfg.api_keys == ("k1", "k2")

    disabled = GeminiConfig.from_env({"GEMINI_API_KEY": "k1", "GEMINI_FALLBACK_MODEL": "none"})
    assert disabled.fallback_model is None


def test_gemini_formatter_rotates_keys_on_429_and_fails_loudly():
    calls: list[tuple[str, int, str, dict]] = []

    class FakeResp:
        def __init__(self, text: str):
            self._payload = json.dumps(
                {"candidates": [{"content": {"parts": [{"text": text}]}}]}
            ).encode("utf-8")

        def read(self):
            return self._payload

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(req, timeout):
        api_key = req.headers.get("X-goog-api-key", "")
        payload = json.loads(req.data.decode("utf-8"))
        calls.append((req.full_url, timeout, api_key, payload))
        if api_key == "k1":
            raise HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(b""))
        return FakeResp("Cleaned text")

    cfg = GeminiConfig(api_keys=("k1", "k2"), model="gemini-3.1-flash-lite")
    formatter = GeminiFormatter(
        config=cfg,
        urlopen_fn=fake_urlopen,
        shuffle_fn=lambda items: None,
    )

    result = formatter.generate_text("Clean this", system_instruction="Be strict.")
    assert result == "Cleaned text"
    assert len(calls) == 2
    assert all(timeout == DEFAULT_TIMEOUT_SECONDS for _, timeout, _, _ in calls)
    assert "gemini-3.1-flash-lite:generateContent" in calls[0][0]
    assert "key=" not in calls[0][0]
    assert calls[0][3]["systemInstruction"] == {"parts": [{"text": "Be strict."}]}
    assert "thinkingConfig" not in calls[0][3]["generationConfig"]

    def always_429(req, timeout):
        raise HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(b""))

    retry_clock = [0.0]
    failing = GeminiFormatter(
        config=cfg,
        urlopen_fn=always_429,
        clock_fn=lambda: retry_clock[0],
        shuffle_fn=lambda items: None,
        sleep_fn=lambda seconds: retry_clock.__setitem__(
            0, retry_clock[0] + seconds
        ),
    )
    with pytest.raises(GeminiError, match="over quota") as exc_info:
        failing.generate_text("Clean this")
    assert exc_info.value.http_status == 429
    assert exc_info.value.retry_after_seconds is not None
    assert exc_info.value.retry_after_seconds > 60


def test_gemini_cooldown_skips_429_keys_honors_retry_delay_and_expires():
    now = [100.0]
    seen_keys: list[str] = []

    class FakeResp:
        def __init__(self, text: str):
            self._payload = json.dumps(
                {"candidates": [{"content": {"parts": [{"text": text}]}}]}
            ).encode("utf-8")

        def read(self):
            return self._payload

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    retry_429_body = json.dumps(
        {
            "error": {
                "code": 429,
                "status": "RESOURCE_EXHAUSTED",
                "message": "Quota exceeded.",
                "details": [
                    {
                        "@type": "type.googleapis.com/google.rpc.RetryInfo",
                        "retryDelay": "65s",
                    }
                ],
            }
        }
    ).encode("utf-8")

    def urlopen_with_cooldown(req, timeout):
        api_key = req.headers.get("X-goog-api-key", "")
        seen_keys.append(api_key)
        if api_key == "k1" and now[0] < 165.0:
            raise HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(retry_429_body))
        return FakeResp("OK")

    cfg = GeminiConfig(api_keys=("k1", "k2"), model="gemini-3.5-flash-lite")
    formatter = GeminiFormatter(
        config=cfg,
        urlopen_fn=urlopen_with_cooldown,
        clock_fn=lambda: now[0],
        shuffle_fn=lambda items: None,
    )

    assert formatter.generate_text("First") == "OK"
    assert seen_keys == ["k1", "k2"]

    # Second call at t=110s skips cooled k1 completely and hits k2 directly
    now[0] = 110.0
    assert formatter.generate_text("Second") == "OK"
    assert seen_keys == ["k1", "k2", "k2"]

    # Third call at t=170s (past 65s cooldown) sees k1 healthy again
    now[0] = 170.0
    assert formatter.generate_text("Third") == "OK"
    assert seen_keys == ["k1", "k2", "k2", "k1"]

    # All healthy keys (no MAX_KEY_ATTEMPTS cap or 35s startup cutoff) are tried
    attempt_keys: list[str] = []

    def all_429_urlopen(req, timeout):
        attempt_keys.append(req.headers.get("X-goog-api-key", ""))
        now[0] += 15.0  # > 35s total elapsed across attempts
        raise HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(retry_429_body))

    many_fmt = GeminiFormatter(
        config=GeminiConfig(
            api_keys=("k1", "k2", "k3", "k4", "k5", "k6"),
            model="gemini-3.5-flash-lite",
            max_retry_window_seconds=0,
        ),
        urlopen_fn=all_429_urlopen,
        clock_fn=lambda: now[0],
        shuffle_fn=lambda items: None,
    )
    with pytest.raises(GeminiError, match="over quota right now") as exc_info:
        many_fmt.generate_text("Cap check")
    assert attempt_keys == ["k1", "k2", "k3", "k4", "k5", "k6"]
    assert exc_info.value.retry_after_seconds >= 65


def test_gemini_400_payload_401_auth_overload_and_404_isolation():
    now = [0.0]

    # 1. 400 non-key payload error fails fast without trying k2
    payload_calls = []

    def bad_payload_urlopen(req, timeout):
        payload_calls.append(req.headers.get("X-goog-api-key"))
        body = json.dumps({"error": {"code": 400, "message": "Request payload too large"}}).encode("utf-8")
        raise HTTPError(req.full_url, 400, "Bad Request", {}, io.BytesIO(body))

    payload_fmt = GeminiFormatter(
        config=GeminiConfig(api_keys=("k1", "k2"), model="gemini-3.1-flash-lite"),
        urlopen_fn=bad_payload_urlopen,
        shuffle_fn=lambda items: None,
    )
    with pytest.raises(GeminiError, match="prompt is too long") as exc_info:
        payload_fmt.generate_text("Huge")
    assert exc_info.value.http_status == 400
    assert payload_calls == ["k1"]

    # 2. 429 high-demand message maps cleanly to 503 overloaded
    overload_body = json.dumps(
        {"error": {"code": 429, "message": "Model experiencing high demand; temporarily unavailable"}}
    ).encode("utf-8")
    overload_fmt = GeminiFormatter(
        config=GeminiConfig(
            api_keys=("k1",),
            model="gemini-3.5-flash-lite",
            max_retry_window_seconds=0,
        ),
        urlopen_fn=lambda req, timeout: (_ for _ in ()).throw(
            HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(overload_body))
        ),
    )
    with pytest.raises(GeminiError, match="temporarily overloaded") as ov_exc:
        overload_fmt.generate_text("Hi")
    assert ov_exc.value.http_status == 503
    assert 60 <= ov_exc.value.retry_after_seconds <= 66

    # 2b. HTTP 503 uses shortened TRANSIENT_COOLDOWN_SECONDS (20s)
    err_503_fmt = GeminiFormatter(
        config=GeminiConfig(
            api_keys=("k1",),
            model="gemini-3.5-flash-lite",
            max_retry_window_seconds=0,
        ),
        urlopen_fn=lambda req, timeout: (_ for _ in ()).throw(
            HTTPError(req.full_url, 503, "Service Unavailable", {}, io.BytesIO(overload_body))
        ),
    )
    with pytest.raises(GeminiError, match="temporarily overloaded") as ov_503:
        err_503_fmt.generate_text("Hi")
    assert ov_503.value.http_status == 503
    assert ov_503.value.retry_after_seconds == 20

    # 3. 401/403 disables key globally across all models; 404 disables only (key, model)
    pool = GeminiKeyPool(("k1", "k2"), ("API1_KEY", "API2_KEY"), clock_fn=lambda: now[0], shuffle_fn=lambda items: None)
    pool.record_failure(
        key_index=1,
        api_key="k1",
        fingerprint=pool._fingerprints["k1"],
        model_name="gemini-3.5-flash-lite",
        status_code=403,
        message="Invalid key",
        retry_after=None,
        elapsed_ms=10,
    )
    pool.record_failure(
        key_index=2,
        api_key="k2",
        fingerprint=pool._fingerprints["k2"],
        model_name="missing-model",
        status_code=404,
        message="Not found",
        retry_after=None,
        elapsed_ms=10,
    )
    h_missing, _ = pool.partition_keys("missing-model")
    h_good, _ = pool.partition_keys("gemini-3.1-flash-lite")
    assert h_missing == []
    assert [k for _, k, _ in h_good] == ["k2"]


def test_gemini_structured_chunk_system_instruction_and_max_tokens():
    captured_payloads: list[dict] = []

    class FakeResp:
        def __init__(self, body: dict):
            self._payload = json.dumps(body).encode("utf-8")

        def read(self):
            return self._payload

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def fake_urlopen(req, timeout):
        body = json.loads(req.data.decode("utf-8"))
        captured_payloads.append(body)
        if len(captured_payloads) == 1:
            return FakeResp(
                {
                    "candidates": [
                        {
                            "finishReason": "STOP",
                            "content": {
                                "parts": [
                                    {
                                        "text": json.dumps(
                                            {
                                                "segments": [
                                                    {
                                                        "chapter_index": 1,
                                                        "title": "First",
                                                        "source_start": "Opening",
                                                        "markdown": "Cleaned text.",
                                                    }
                                                ]
                                            }
                                        )
                                    }
                                ]
                            },
                        }
                    ]
                }
            )
        return FakeResp(
            {
                "candidates": [
                    {
                        "finishReason": "MAX_TOKENS",
                        "content": {"parts": [{"text": '{"segments":[{"chapter_index":1'}]},
                    }
                ]
            }
        )

    fmt = GeminiFormatter(
        config=GeminiConfig(api_keys=("k1",), model="gemini-3.1-flash-lite"),
        urlopen_fn=fake_urlopen,
    )
    toc = [TocEntry(1, "Chapter 1", "First", 1)]
    out = fmt.process_structured_chunk(
        chunk_md="<!-- page 1 -->\nOpening prose.",
        open_index=None,
        window_entries=toc,
        chunk_index=0,
        total_chunks=1,
    )
    assert out["segments"][0]["chapter_index"] == 1
    sys_txt = captured_payloads[0]["systemInstruction"]["parts"][0]["text"]
    user_txt = captured_payloads[0]["contents"][0]["parts"][0]["text"]
    assert "CHAPTER MAPPING & OUTPUT SCHEMA" in sys_txt
    assert "Source Chunk:" in user_txt and "CHAPTER MAPPING & OUTPUT SCHEMA" not in user_txt

    with pytest.raises(GeminiTruncatedResponseError, match="MAX_TOKENS"):
        fmt.process_structured_chunk(
            chunk_md="<!-- page 1 -->\nOpening prose.",
            open_index=None,
            window_entries=toc,
            chunk_index=0,
            total_chunks=1,
        )


def test_gemini_fallback_model_only_after_all_primary_keys_exhausted():
    class FakeResp:
        def __init__(self, text: str):
            self._payload = json.dumps(
                {"candidates": [{"content": {"parts": [{"text": text}]}}]}
            ).encode("utf-8")

        def read(self):
            return self._payload

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    # 1. Partial failure (k1 503, k2 200) stays on primary and never touches fallback
    calls_1: list[tuple[str, str]] = []

    def partial_primary_urlopen(req, timeout):
        model = req.full_url.split("/models/")[1].split(":")[0]
        api_key = req.headers.get("X-goog-api-key", "")
        calls_1.append((model, api_key))
        if model == "gemini-3.5-flash-lite" and api_key == "k1":
            raise HTTPError(req.full_url, 503, "Unavailable", {}, io.BytesIO(b""))
        return FakeResp("Primary k2 succeeded")

    fmt1 = GeminiFormatter(
        config=GeminiConfig(
            api_keys=("k1", "k2"),
            model="gemini-3.5-flash-lite",
            fallback_model="gemini-3.1-flash-lite",
        ),
        urlopen_fn=partial_primary_urlopen,
        shuffle_fn=lambda items: None,
    )
    assert fmt1.generate_text("Hi") == "Primary k2 succeeded"
    assert calls_1 == [("gemini-3.5-flash-lite", "k1"), ("gemini-3.5-flash-lite", "k2")]

    # 2. All primary keys fail (429/503) -> visibly switches to fallback model and succeeds
    calls_2: list[tuple[str, str]] = []
    events_2: list[dict] = []

    def exhaust_primary_then_fallback(req, timeout):
        model = req.full_url.split("/models/")[1].split(":")[0]
        api_key = req.headers.get("X-goog-api-key", "")
        calls_2.append((model, api_key))
        if model == "gemini-3.5-flash-lite":
            raise HTTPError(req.full_url, 429, "Quota", {}, io.BytesIO(b""))
        return FakeResp("Fallback 3.1 succeeded")

    fmt2 = GeminiFormatter(
        config=GeminiConfig(
            api_keys=("k1", "k2"),
            model="gemini-3.5-flash-lite",
            fallback_model="gemini-3.1-flash-lite",
        ),
        urlopen_fn=exhaust_primary_then_fallback,
        shuffle_fn=lambda items: None,
    )
    fmt2.set_retry_observer(events_2.append)
    assert fmt2.generate_text("Hi") == "Fallback 3.1 succeeded"
    assert calls_2 == [
        ("gemini-3.5-flash-lite", "k1"),
        ("gemini-3.5-flash-lite", "k2"),
        ("gemini-3.1-flash-lite", "k1"),
    ]
    assert any(
        ev.get("event_type") == "gemini_model_fallback"
        and ev.get("fallback_model") == "gemini-3.1-flash-lite"
        for ev in events_2
    )

    # 3. Pure 403 auth errors do NOT fall back to secondary model
    auth_calls: list[str] = []

    def all_403(req, timeout):
        auth_calls.append(req.full_url.split("/models/")[1].split(":")[0])
        raise HTTPError(req.full_url, 403, "Forbidden", {}, io.BytesIO(b""))

    fmt3 = GeminiFormatter(
        config=GeminiConfig(
            api_keys=("k1", "k2"),
            model="gemini-3.5-flash-lite",
            fallback_model="gemini-3.1-flash-lite",
        ),
        urlopen_fn=all_403,
        shuffle_fn=lambda items: None,
    )
    with pytest.raises(GeminiError, match="rejected"):
        fmt3.generate_text("Hi")
    assert auth_calls == ["gemini-3.5-flash-lite", "gemini-3.5-flash-lite"]

    # 4. 400 payload error fails fast and never falls back
    bad_calls: list[str] = []

    def bad_400(req, timeout):
        bad_calls.append(req.full_url.split("/models/")[1].split(":")[0])
        raise HTTPError(req.full_url, 400, "Bad Request", {}, io.BytesIO(b""))

    fmt4 = GeminiFormatter(
        config=GeminiConfig(
            api_keys=("k1", "k2"),
            model="gemini-3.5-flash-lite",
            fallback_model="gemini-3.1-flash-lite",
        ),
        urlopen_fn=bad_400,
        shuffle_fn=lambda items: None,
    )
    with pytest.raises(GeminiError) as exc_400:
        fmt4.generate_text("Hi")
    assert exc_400.value.http_status == 400
    assert bad_calls == ["gemini-3.5-flash-lite"]


def test_gemini_metadata_validation():
    def bad_json_urlopen(req, timeout):
        class R:
            def read(self):
                return json.dumps(
                    {"candidates": [{"content": {"parts": [{"text": "not json"}]}}]}
                ).encode("utf-8")

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        return R()

    cfg = GeminiConfig(api_keys=("k1",))
    formatter = GeminiFormatter(config=cfg, urlopen_fn=bad_json_urlopen)
    with pytest.raises(GeminiError, match="invalid metadata JSON"):
        formatter.extract_metadata("front matter", {})


def test_gemini_metadata_sends_at_most_12000_opening_characters(monkeypatch):
    formatter = GeminiFormatter(config=GeminiConfig(api_keys=("k1",)))
    captured: dict[str, Any] = {}

    def capture_prompt(prompt: str, **kwargs: Any) -> str:
        captured.update(prompt=prompt, **kwargs)
        return json.dumps({"title_en": "Test book", "title_am": "የሙከራ መጽሐፍ"})

    monkeypatch.setattr(formatter, "generate_text", capture_prompt)
    formatter.extract_metadata("x" * 12_000 + "OVER_LIMIT_SENTINEL", {})

    assert captured["prompt"].endswith("x" * 12_000)
    assert "OVER_LIMIT_SENTINEL" not in captured["prompt"]
    assert captured["response_schema"] == METADATA_SCHEMA
    assert captured["system_instruction"]


def test_chapter_builder_trims_slug_after_truncation():
    slug = ChapterBuilder.build_slug("a" * 47 + " b", lambda _candidate: False)

    assert slug == "a" * 47
    assert re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug)


def test_chapter_builder_trims_slug_before_collision_suffix():
    original_slug = "a" * 39 + "-b"
    slug = ChapterBuilder.build_slug(
        "a" * 39 + " b",
        lambda candidate: candidate == original_slug,
    )

    assert re.fullmatch(r"a{39}-[0-9a-f]{6}", slug)


def test_chunk_markdown_excludes_whitespace_from_limit_and_preserves_text():
    markdown = "alpha \n beta"

    chunks = ChapterBuilder.chunk_markdown(markdown, max_chars=9)

    assert chunks == [markdown]
    assert ChapterBuilder._counted_chars(chunks[0]) == 9


def test_chunk_markdown_applies_non_whitespace_limit_to_oversized_blocks():
    markdown = " ".join(["ab"] * 4500)

    chunks = ChapterBuilder.chunk_markdown(markdown)

    assert len(chunks) > 1
    assert all(
        ChapterBuilder._counted_chars(chunk) <= ChapterBuilder.MAX_CHUNK_CHARS
        for chunk in chunks
    )
    assert "".join(chunks).replace(" ", "") == markdown.replace(" ", "")


def test_chapter_builder_rewrites_assets_and_estimates_read_time():
    md = (
        "## First Topic\n\n"
        "Paragraph one.\n\n"
        "![Diagram](images/fig1.png)\n\n"
        "![Hallucinated](image_path.jpg)\n\n"
        "## Second Topic\n\n"
        "Paragraph two with more details."
    )
    rewritten = ChapterBuilder.rewrite_asset_urls(
        md,
        slug="sample-book",
        filename_map={"fig1.png": "fig1.webp"},
    )
    assert "![Diagram](/api/books/sample-book/assets/fig1.webp)" in rewritten
    assert "image_path.jpg" not in rewritten
    assert ChapterBuilder.estimate_read_time_seconds(rewritten) >= 30


def test_strip_recurring_margin_lines_removes_running_headers_and_page_nums():
    raw = "\n".join(
        [
            "<!-- page 1 -->",
            "Book Title   Author Name",
            "Real first paragraph of chapter one.",
            "1",
            "<!-- page 2 -->",
            "Book Title   Author Name",
            "Real continuation on page two.",
            "2",
            "<!-- page 3 -->",
            "Book Title   Author Name",
            "Real conclusion on page three.",
            "3",
        ]
    )
    cleaned = ChapterBuilder.strip_recurring_margin_lines(raw)
    assert "Book Title   Author Name" not in cleaned
    assert "\n1\n" not in cleaned
    assert "Real first paragraph of chapter one." in cleaned
    assert "Real continuation on page two." in cleaned
    assert "Real conclusion on page three." in cleaned


def test_toc_detection_uses_level1_bookmarks_without_fallback():
    class NoCallFormatter:
        def extract_toc_from_pages(self, first_pages_md):
            raise AssertionError("Gemini TOC fallback should not run when bookmarks exist.")

    body = "<!-- page 1 -->\nChapter 1\n<!-- page 2 -->\nChapter 2\n"
    res1 = detect_toc(
        raw_markdown=body,
        pdf_toc=((1, "Chapter 1: Opening Doors", 2), (1, "Chapter 2: Closing Loops", 5)),
        formatter=NoCallFormatter(),
    )
    assert res1.source == "bookmarks"
    assert [(e.index, e.title, e.page_hint) for e in res1.entries] == [
        (1, "Opening Doors", 2),
        (2, "Closing Loops", 5),
    ]

    class EmptyFormatter:
        def extract_toc_from_pages(self, first_pages_md):
            return []

    result = detect_toc(
        raw_markdown=body,
        pdf_toc=(
            (1, "Book Title", 1),
            (2, "Introduction", 2),
            (2, "Chapter 1: First Law", 4),
        ),
        formatter=EmptyFormatter(),
    )
    assert result.source == "bookmarks"
    assert [(entry.title, entry.page_hint) for entry in result.entries] == [
        ("Introduction", 2),
        ("First Law", 4),
    ]


def test_toc_detection_english_regex_newline_and_dotted_leaders():
    class ContentsFormatter:
        def extract_toc_from_pages(self, first_pages_md):
            if "See Things for What They Are" in first_pages_md:
                return [
                    {
                        "label": "Chapter 1",
                        "title": "See Things for What They Are",
                        "page": None,
                        "source_pdf_page": 1,
                        "source_text": "Chapter 1 See Things for What They Are",
                    },
                    {
                        "label": "Chapter 2",
                        "title": "Master Your Temper",
                        "page": None,
                        "source_pdf_page": 1,
                        "source_text": "Chapter 2 Lesson 1 Master Your Temper",
                    },
                ]
            return [
                {
                    "label": "",
                    "title": "The Human Ego",
                    "page": 5,
                    "source_pdf_page": 1,
                    "source_text": "The Human Ego ........ 5",
                },
                {
                    "label": "",
                    "title": "Subdue Your Anger",
                    "page": 19,
                    "source_pdf_page": 1,
                    "source_text": "Subdue Your Anger ........ 19",
                },
            ]

    raw_newline = (
        "<!-- page 1 -->\n"
        "Contents\n"
        "Preface .... 1\n"
        "Chapter 1\n"
        "See Things for What They Are\n"
        "Chapter 2\n"
        "Lesson 1\n"
        "Master Your Temper\n"
        "<!-- page 2 -->\n"
        "Preface\nForeword notes.\n"
        "<!-- page 3 -->\n"
        "Chapter 1: See Things for What They Are\nBody text starts here.\n"
        "<!-- page 5 -->\n"
        "Chapter 2: Master Your Temper\nMore text starts here.\n"
    )
    res = detect_toc(raw_markdown=raw_newline, pdf_toc=(), formatter=ContentsFormatter())
    assert res.source == "gemini"
    assert [e.title for e in res.entries] == [
        "See Things for What They Are",
        "Master Your Temper",
    ]

    raw_dotted = (
        "<!-- page 1 -->\n"
        "Table of Contents\n"
        "The Human Ego ........ 5\n"
        "Subdue Your Anger ........ 19\n"
        "<!-- page 5 -->\n"
        "The Human Ego\nChapter one prose.\n"
        "<!-- page 19 -->\n"
        "Subdue Your Anger\nChapter two prose.\n"
    )
    res_dot = detect_toc(raw_markdown=raw_dotted, pdf_toc=(), formatter=ContentsFormatter())
    assert res_dot.source == "gemini"
    assert [(e.title, e.page_hint) for e in res_dot.entries] == [
        ("The Human Ego", 5),
        ("Subdue Your Anger", 19),
    ]


def test_toc_detection_amharic_regex_words_numerals_and_ocr_noise():
    class RegexGroundedFormatter:
        def extract_toc_from_pages(self, first_pages_md):
            from worker.toc_detector import parse_toc_regex

            return [
                {
                    "label": entry.label,
                    "title": entry.title,
                    "page": entry.page_hint,
                    "source_pdf_page": entry.source_pdf_page,
                    "source_text": entry.title,
                }
                for entry in parse_toc_regex(first_pages_md)
                if entry.source_pdf_page == 1 and entry.page_hint in {5, 18, 30}
            ]

    raw_am = (
        "<!-- page 1 -->\n"
        "ማውጫ\n"
        "መቅድም ........ 2\n"
        "ምዕራፍ አንድ\n"
        "ትምህርት አንድ\n"
        "ሀብታሞች ለገንዘብ አይሠሩም .... 5\n"
        "ምእራፍ ፪: ስለ ገንዘብ መማር .... 18\n"
        "ምዕራፍ አሥር: መጀመሪያ ለራስህ ክፈል .... 30\n"
        "<!-- page 2 -->\n"
        "መቅድም\nየመጽሐፉ መቅድም።\n"
        "<!-- page 5 -->\n"
        "ምዕራፍ አንድ\nሀብታሞች ለገንዘብ አይሠሩም\nዋና ጽሑፍ።\n"
        "<!-- page 18 -->\n"
        "ስለ ገንዘብ መማር\nሁለተኛ ክፍል።\n"
        "<!-- page 30 -->\n"
        "መጀመሪያ ለራስህ ክፈል\nአሥረኛ ክፍል።\n"
    )
    res = detect_toc(raw_markdown=raw_am, pdf_toc=(), formatter=RegexGroundedFormatter())
    assert res.source == "gemini"
    assert [e.title for e in res.entries] == [
        "ሀብታሞች ለገንዘብ አይሠሩም",
        "ስለ ገንዘብ መማር",
        "መጀመሪያ ለራስህ ክፈል",
    ]
    assert [e.page_hint for e in res.entries] == [5, 18, 30]


def test_toc_detection_gemini_fallback_drops_hallucinated_and_rejects_invented():
    raw_book = (
        "<!-- page 1 -->\n"
        "Contents\n"
        "First Principle .... 2\n"
        "Second Principle .... 4\n"
        "<!-- page 2 -->\n"
        "First Principle\nOpening arguments about strategy.\n"
        "<!-- page 4 -->\n"
        "Second Principle\nClosing arguments about patience.\n"
        "<!-- page 6 -->\n"
        "Third Principle\nFurther reflections.\n"
    )

    class SourceGroundedFormatter:
        def extract_toc_from_pages(self, first_pages_md):
            return [
                {
                    "label": "",
                    "title": "First Principle",
                    "page": 2,
                    "source_pdf_page": 1,
                    "source_text": "First Principle .... 2",
                },
                {
                    "label": "",
                    "title": "Second Principle",
                    "page": 4,
                    "source_pdf_page": 1,
                    "source_text": "Second Principle .... 4",
                },
            ]

    res = detect_toc(raw_markdown=raw_book, pdf_toc=(), formatter=SourceGroundedFormatter())
    assert res.source == "gemini"
    assert [e.title for e in res.entries] == [
        "First Principle",
        "Second Principle",
    ]

    class MostlyHallucinatedFormatter:
        def extract_toc_from_pages(self, first_pages_md):
            return [
                {
                    "label": "",
                    "title": "First Principle",
                    "page": 2,
                    "source_pdf_page": 1,
                    "source_text": "First Principle .... 2",
                },
                {
                    "label": "",
                    "title": "Fake Ghost One",
                    "page": 10,
                    "source_pdf_page": 1,
                    "source_text": "Fake Ghost One .... 10",
                },
                {
                    "label": "",
                    "title": "Fake Ghost Two",
                    "page": 20,
                    "source_pdf_page": 1,
                    "source_text": "Fake Ghost Two .... 20",
                },
            ]

    recovered = detect_toc(
        raw_markdown=raw_book,
        pdf_toc=(),
        formatter=MostlyHallucinatedFormatter(),
    )
    assert recovered.source == "regex"
    assert [entry.title for entry in recovered.entries] == [
        "First Principle",
        "Second Principle",
    ]


def test_ambiguous_language_fails_before_create_book_and_uploads(tmp_path, monkeypatch):
    monkeypatch.delenv("NEON_DB", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "DATABASE_PATH": str(tmp_path / "notoc.db"),
        }
    )
    fake_s3 = FakeS3Client()
    storage = B2StorageService(
        config=B2S3Config(
            bucket="bucket",
            endpoint_url="https://s3.us-east-005.backblazeb2.com",
            region="us-east-005",
            access_key_id="k",
            secret_access_key="s",
        ),
        client_factory=lambda _cfg: fake_s3,
    )

    class EmptyTocFormatter(GeminiFormatter):
        def __init__(self):
            super().__init__(config=GeminiConfig(api_keys=("k1",)))
            self.metadata_called = False
            self.chunk_called = False

        def extract_toc_from_pages(self, first_pages_md):
            return []

        def extract_metadata(self, front_matter_md, pdf_meta):
            self.metadata_called = True
            return {}

        def process_structured_chunk(self, *args, **kwargs):
            self.chunk_called = True
            return {}

    formatter = EmptyTocFormatter()
    with app.app_context():
        job = app.pdf_job_repository.create_job("alice", "uploads/alice/no_toc.pdf", 2048)
        fake_s3.objects["uploads/alice/no_toc.pdf"] = (b"%PDF-1.4\n...", "application/pdf")
        extracted = ExtractedBook(
            page_count=4,
            is_scanned=True,
            raw_markdown="<!-- page 1 -->\nJust unstructured essay lines with no contents list.",
            pdf_meta={},
            cover_webp=_tiny_webp_cover(),
            images=(ExtractedImage(filename="fig1.webp", data=b"RIFFWEBPFIG"),),
            filename_map={"fig1.png": "fig1.webp"},
            pdf_toc=(),
        )
        processor = PdfJobProcessor(
            job_repo=app.pdf_job_repository,
            book_repo=app.book_repository,
            storage=storage,
            extractor=FakeExtractor(extracted),
            formatter=formatter,
        )

        with pytest.raises(
            PdfExtractionError,
            match=r"Could not confidently identify this PDF as English or Amharic",
        ):
            processor.process_job(job["job_id"])

        failed = app.pdf_job_repository.get_job(job["job_id"])
        assert failed["status"] == JobStatus.FAILED
        assert "Choose the source language" in failed["error_message"]
        assert failed["book_slug"] is None
        assert not formatter.metadata_called
        assert not formatter.chunk_called
        assert app.book_repository.list_books() == []
        # The durable raw extraction is retained for retry; no book assets are uploaded.
        assert set(fake_s3.objects.keys()) == {
            "uploads/alice/no_toc.pdf",
            processor._raw_extraction_key(job["job_id"]),
        }


def test_page_offset_calibration_and_skip_filter():
    raw_entries = [
        TocEntry(1, "", "Cover", 1),
        TocEntry(2, "", "Title Page", 2),
        TocEntry(3, "", "Copyright", 3),
        TocEntry(4, "", "Dedication", 4),
        TocEntry(5, "", "መቅድም", 5),
        TocEntry(6, "", "Foreword", 6),
        TocEntry(7, "", "ማውጫ", 7),
        TocEntry(8, "", "Introduction", 1),
        TocEntry(9, "Chapter 1", "First Chapter", 10),
        TocEntry(10, "Chapter 2", "Second Chapter", 20),
        TocEntry(11, "", "Acknowledgments", 30),
        TocEntry(12, "", "መግቢያ", 2),
    ]
    active, marked = apply_skip_filter(raw_entries)
    assert [e.skip for e in marked[:7]] == [True] * 7
    assert [e.title for e in active] == [
        "Introduction",
        "First Chapter",
        "Second Chapter",
        "መግቢያ",
    ]
    assert marked[10].skip is True
    assert [e.index for e in active] == [1, 2, 3, 4]

    # Consistent +4 printed -> PDF page offset
    consistent_entries = [
        TocEntry(1, "1", "Alpha Dawn", 1),
        TocEntry(2, "2", "Beta Dusk", 5),
        TocEntry(3, "3", "Gamma Night", 10),
    ]
    consistent_md = (
        "<!-- page 5 -->\nAlpha Dawn\n<!-- page 9 -->\nBeta Dusk\n<!-- page 14 -->\nGamma Night\n"
    )
    calibrated, offset = calibrate_page_hints(consistent_entries, consistent_md)
    assert offset == 4
    assert [e.page_hint for e in calibrated] == [5, 9, 14]

    # Inconsistent offsets across sample -> discard ALL page hints
    inconsistent_md = (
        "<!-- page 3 -->\nAlpha Dawn\n<!-- page 10 -->\nBeta Dusk\n<!-- page 22 -->\nGamma Night\n"
    )
    discarded, bad_offset = calibrate_page_hints(consistent_entries, inconsistent_md)
    assert bad_offset is None
    assert [e.page_hint for e in discarded] == [None, None, None]


def test_accumulator_index_logic_smart_join_and_page_computation():
    assert smart_join_parts("Consider it war and keep your eyes", "wide open today.") == (
        "Consider it war and keep your eyes wide open today."
    )
    assert smart_join_parts("Ends properly.", "Starts next paragraph.") == (
        "Ends properly.\n\nStarts next paragraph."
    )
    assert smart_join_parts("በዚህ ምክንያት", "ሁሉም ነገር ተለወጠ።") == (
        "በዚህ ምክንያት ሁሉም ነገር ተለወጠ።"
    )
    assert smart_join_parts("ይህም እውነት ነው።", "በሚቀጥለው ቀን") == (
        "ይህም እውነት ነው።\n\nበሚቀጥለው ቀን"
    )
    assert smart_join_parts("Trailing incomplete clause", "### New Subheading") == (
        "Trailing incomplete clause\n\n### New Subheading"
    )

    toc = [
        TocEntry(1, "Chapter 1", "See Things Clearly", 2),
        TocEntry(2, "Chapter 2", "Master Emotion", 4),
    ]
    acc = ChapterContinuationAccumulator(toc)

    chunk0 = (
        "<!-- page 1 -->\n"
        "Published by Press. All rights reserved to the copyright holder everywhere.\n"
        "<!-- page 2 -->\n"
        "Chapter 1: See Things Clearly\n"
        "First chapter begins with clear observation of reality in every domain\n"
    )
    c0, _ = apply_structured_chunk_result(
        acc,
        {
            "segments": [
                {
                    "chapter_index": None,
                    "title": "",
                    "source_start": "",
                    "markdown": "Published by Press. All rights reserved to the copyright holder everywhere.",
                },
                {
                    "chapter_index": 1,
                    "title": "CHAPTER 1 WRONG ECHO",
                    "source_start": "First chapter begins with clear observation",
                    "markdown": "First chapter begins with clear observation of reality in every domain",
                },
            ]
        },
        chunk_md=chunk0,
        window_entries=acc.get_prompt_window(
            chunk_pages=ChapterBuilder.extract_page_range(chunk0)
        ),
        is_scanned=False,
        text_only_scanned_pdf=False,
        is_final_chunk=False,
    )
    assert c0 == []
    assert acc.open_index == 1

    chunk1 = (
        "<!-- page 3 -->\n"
        "that surrounds us daily.\n"
        "<!-- page 4 -->\n"
        "Chapter 2: Master Emotion\n"
        "Second chapter opens right here cleanly for readers.\n"
        "<!-- page 5 -->\n"
        "About the author biographical note at the end of the edition.\n"
    )
    c1, _ = apply_structured_chunk_result(
        acc,
        {
            "segments": [
                {
                    "chapter_index": 1,
                    "title": "",
                    "source_start": "",
                    "markdown": "that surrounds us daily.",
                },
                {
                    "chapter_index": 2,
                    "title": "Master Emotion",
                    "source_start": "Second chapter opens right here cleanly for readers.",
                    "markdown": "Second chapter opens right here cleanly for readers.",
                },
                {
                    "chapter_index": None,
                    "title": "",
                    "source_start": "",
                    "markdown": "About the author biographical note at the end of the edition.",
                },
            ]
        },
        chunk_md=chunk1,
        window_entries=acc.get_prompt_window(
            chunk_pages=ChapterBuilder.extract_page_range(chunk1)
        ),
        is_scanned=False,
        text_only_scanned_pdf=False,
        is_final_chunk=True,
    )
    assert [c.title for c in c1] == ["See Things Clearly", "Master Emotion"]
    assert "in every domain that surrounds us daily." in c1[0].markdown
    assert c1[0].start_page == 2 and c1[0].end_page == 3
    assert c1[1].start_page == 4 and c1[1].end_page == 5
    assert "About the author" not in c1[1].markdown


def test_validation_failure_modes_and_retry_behavior(tmp_path, monkeypatch, caplog):
    toc = [
        TocEntry(1, "1", "First Law", 1),
        TocEntry(2, "2", "Second Law", 2),
        TocEntry(3, "3", "Third Law", 3),
    ]
    chunk_md = (
        "<!-- page 1 -->\n"
        "First Law\n"
        "Opening body sentences that explain the principle clearly across several words.\n"
        "![Fig](images/fig1.png)\n"
        "<!-- page 2 -->\n"
        "Second Law\n"
        "Continuing into the second principle with equal clarity and plenty of text.\n"
    )
    window = toc[:3]

    # 1. Empty segments: safely skip known front matter, but recover readable body text.
    preface_toc = [
        TocEntry(1, "1", "First Law", 3),
        TocEntry(2, "2", "Second Law", 9),
    ]
    assert validate_chunk_response(
        {"segments": []},
        "<!-- page 1 -->\nPreface text before the first chapter.",
        None,
        preface_toc,
        preface_toc,
        set(),
    ) == []
    with pytest.raises(ChunkValidationError, match="non-empty 'segments'"):
        validate_chunk_response(
            {"segments": []},
            "<!-- page 3 -->\nReadable chapter body without a detected title, which must be retained.",
            None,
            preface_toc,
            preface_toc,
            set(),
        )
    with pytest.raises(ChunkValidationError, match="non-empty 'segments'"):
        validate_chunk_response({"segments": []}, chunk_md, None, window, toc, set())

    # 2. Out-of-window index (3 allowed, 4 not in window)
    with pytest.raises(ChunkValidationError, match="outside allowed window"):
        validate_chunk_response(
            {"segments": [{"chapter_index": 4, "title": "X", "source_start": "Opening", "markdown": "text"}]},
            chunk_md,
            1,
            window,
            toc,
            {1},
        )

    # 3. Preserve returned segments even if the formatter skips a TOC index.
    skipped_chapter = validate_chunk_response(
        {
            "segments": [
                {"chapter_index": 1, "title": "", "source_start": "", "markdown": "Opening body sentences."},
                {"chapter_index": 3, "title": "Third Law", "source_start": "Second", "markdown": "Continuing ![Fig](images/fig1.png)"},
            ]
        },
        chunk_md,
        1,
        window,
        toc,
        {1},
    )
    assert [segment.chapter_index for segment in skipped_chapter] == [1, 3]

    # 4. Unassigned mid-book text remains attached to the open chapter.
    mid_book = validate_chunk_response(
        {
            "segments": [
                {"chapter_index": None, "title": "", "source_start": "", "markdown": "Opening body sentences ![Fig](images/fig1.png)"},
            ]
        },
        chunk_md,
        1,
        window,
        toc,
        {1},
    )
    assert len(mid_book) == 1
    assert mid_book[0].chapter_index == 1
    assert "Opening body sentences" in mid_book[0].markdown
    assert "![Fig](images/fig1.png)" in mid_book[0].markdown

    # 5. Low coverage is advisory; the validated content is still returned.
    low_coverage = validate_chunk_response(
        {
            "segments": [
                {"chapter_index": 1, "title": "", "source_start": "", "markdown": "Too short ![Fig](images/fig1.png)"},
            ]
        },
        chunk_md,
        1,
        window,
        toc,
        {1},
    )
    assert len(low_coverage) == 1
    assert "Too short" in low_coverage[0].markdown

    # 6. A valid image omitted by the formatter is restored from source.
    image_chunk = (
        "<!-- page 1 -->\n"
        "First Law\n"
        "Opening body sentences that explain the principle clearly across several words.\n"
        "![Fig](images/fig1.png)\n"
    )
    image_repaired = validate_chunk_response(
        {
            "segments": [
                {
                    "chapter_index": 1,
                    "title": "First Law",
                    "source_start": "Opening body sentences that explain the principle clearly across several words.",
                    "markdown": "First Law\nOpening body sentences that explain the principle clearly across several words.",
                }
            ]
        },
        image_chunk,
        1,
        window,
        toc,
        {1},
    )
    assert len(image_repaired) == 1
    assert "![Fig](images/fig1.png)" in image_repaired[0].markdown

    # 7. An unlocatable boundary uses the chunk-page default and retains both segments.
    boundary_response = {
        "segments": [
            {
                "chapter_index": 1,
                "title": "",
                "source_start": "",
                "markdown": "Opening body sentences that explain the principle clearly across several words. ![Fig](images/fig1.png)",
            },
            {
                "chapter_index": 2,
                "title": "Second Law",
                "source_start": "Invented sentence never printed anywhere",
                "markdown": "Continuing into the second principle with equal clarity and plenty of text.",
            },
        ]
    }
    caplog.clear()
    accumulator = ChapterContinuationAccumulator(toc)
    with caplog.at_level(logging.WARNING, logger="worker.chapters.chapter_page_mapping"):
        closed_first, _ = apply_structured_chunk_result(
            accumulator,
            boundary_response,
            chunk_md=chunk_md,
            window_entries=window,
            is_scanned=False,
            text_only_scanned_pdf=False,
            is_final_chunk=False,
        )
    assert "using page 1 as the start-page fallback" in caplog.text
    assert len(closed_first) == 1
    assert closed_first[0].chapter_index == 1
    assert "Opening body sentences" in closed_first[0].markdown
    closed_last = accumulator.finalize()
    assert len(closed_last) == 1
    assert closed_last[0].chapter_index == 2
    assert "Continuing into the second principle" in closed_last[0].markdown
    assert closed_last[0].start_page == 1

    # 8. After retry and bisection, retain the raw chunk instead of failing the job.
    monkeypatch.delenv("NEON_DB", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "DATABASE_PATH": str(tmp_path / "retry.db"),
        }
    )
    fake_s3 = FakeS3Client()
    storage = B2StorageService(
        config=B2S3Config(
            bucket="bucket",
            endpoint_url="https://s3.us-east-005.backblazeb2.com",
            region="us-east-005",
            access_key_id="k",
            secret_access_key="s",
        ),
        client_factory=lambda _cfg: fake_s3,
    )

    class AlwaysBadChunkFormatter(GeminiFormatter):
        def __init__(self):
            super().__init__(config=GeminiConfig(api_keys=("k1",)))
            self.calls = []

        def extract_metadata(self, front_matter_md, pdf_meta):
            return {
                "title_en": "Retry Test",
                "title_am": "ሙከራ",
                "languages": ["en"],
            }

        def process_structured_chunk(
            self,
            chunk_md,
            open_index,
            window_entries,
            chunk_index,
            total_chunks,
            retry_reason=None,
            temperature=0.1,
            request_attempt=1,
            text_only_scanned_pdf=False,
            previous_tail="",
        ):
            self.calls.append((retry_reason, temperature))
            return {"segments": []}

    formatter = AlwaysBadChunkFormatter()
    with app.app_context():
        job = app.pdf_job_repository.create_job("alice", "uploads/alice/retry.pdf", 1024)
        fake_s3.objects["uploads/alice/retry.pdf"] = (b"%PDF-1.4\n...", "application/pdf")
        extracted = ExtractedBook(
            page_count=2,
            is_scanned=False,
            raw_markdown=chunk_md,
            pdf_meta={},
            cover_webp=None,
            images=(ExtractedImage(filename="fig1.webp", data=b"RIFF"),),
            filename_map={"fig1.png": "fig1.webp"},
            pdf_toc=((1, "1. First Law", 1), (1, "2. Second Law", 2)),
        )
        processor = PdfJobProcessor(
            job_repo=app.pdf_job_repository,
            book_repo=app.book_repository,
            storage=storage,
            extractor=FakeExtractor(extracted),
            formatter=formatter,
        )
        processor.process_job(job["job_id"])

        assert len(formatter.calls) == 2
        assert formatter.calls[0][0] is None
        assert formatter.calls[1][0] is not None and formatter.calls[1][1] == 0.0
        recovered_job = app.pdf_job_repository.get_job(job["job_id"])
        assert recovered_job["status"] == JobStatus.COMPLETED
        recovered_chapter = app.book_repository.get_chapter(
            recovered_job["book_slug"], 1, language="en"
        )
        assert recovered_chapter is not None
        assert "First Law" in recovered_chapter["body"]
        assert "Second Law" in recovered_chapter["body"]
        assert "Raw source text was retained" in recovered_chapter["review_note"]

        # 9. A valid retry completes even when a TOC entry remains unplaced.
        class FlakyThenValidFormatter(GeminiFormatter):
            def __init__(self):
                super().__init__(config=GeminiConfig(api_keys=("k1",)))
                self.calls = []

            def extract_metadata(self, front_matter_md, pdf_meta):
                return {"title_en": "Missing End", "title_am": "ጎደሎ", "languages": ["en"]}

            def process_structured_chunk(
                self,
                chunk_md,
                open_index,
                window_entries,
                chunk_index,
                total_chunks,
                retry_reason=None,
                temperature=0.1,
                request_attempt=1,
                text_only_scanned_pdf=False,
                previous_tail="",
            ):
                self.calls.append((retry_reason, temperature))
                if retry_reason is None:
                    return {"segments": []}
                # Valid for chapter 1 ONLY, omitting chapter 2!
                return {
                    "segments": [
                        {
                            "chapter_index": 1,
                            "title": "First Law",
                            "source_start": "Opening body sentences that explain the principle",
                            "markdown": (
                                "Opening body sentences that explain the principle clearly across several words.\n\n"
                                "![Fig](images/fig1.png)\n\n"
                                "Continuing into the second principle with equal clarity and plenty of text."
                            ),
                        }
                    ]
                }

        job_missing = app.pdf_job_repository.create_job("alice", "uploads/alice/missing.pdf", 1024)
        fake_s3.objects["uploads/alice/missing.pdf"] = (b"%PDF-1.4\n...", "application/pdf")
        flaky_fmt = FlakyThenValidFormatter()
        missing_proc = PdfJobProcessor(
            job_repo=app.pdf_job_repository,
            book_repo=app.book_repository,
            storage=storage,
            extractor=FakeExtractor(extracted),
            formatter=flaky_fmt,
        )
        missing_proc.process_job(job_missing["job_id"])
        assert len(flaky_fmt.calls) == 2
        assert flaky_fmt.calls[1][1] == 0.0
        completed_with_review = app.pdf_job_repository.get_job(job_missing["job_id"])
        assert completed_with_review["status"] == JobStatus.COMPLETED
        assert "review" in completed_with_review["stage_message"].lower()
        retained_chapter = app.book_repository.get_chapter(
            completed_with_review["book_slug"], 1, language="en"
        )
        assert retained_chapter is not None
        assert "TOC chapter 2" in retained_chapter["review_note"]


def test_pdf_job_processor_end_to_end_and_failure_paths(tmp_path, monkeypatch):
    monkeypatch.delenv("NEON_DB", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "DATABASE_PATH": str(tmp_path / "worker.db"),
        }
    )
    fake_s3 = FakeS3Client()
    storage = B2StorageService(
        config=B2S3Config(
            bucket="bucket",
            endpoint_url="https://s3.us-east-005.backblazeb2.com",
            region="us-east-005",
            access_key_id="k",
            secret_access_key="s",
        ),
        client_factory=lambda _cfg: fake_s3,
    )

    raw_md = (
        "<!-- page 1 -->\n"
        "Chapter 1: Chapter One\n"
        "Cleaned body prose describing the opening principles in detail, with concrete historical examples and strategic observations across multiple sentences so the text length mirrors a real book page.\n\n"
        "![fig p1](images/fig1.png)\n"
        "<!-- page 2 -->\n"
        "Chapter 2: Chapter Two\n"
        "Second chapter body prose continuing smoothly across the second page with detailed analysis of patience, discipline, and long-term thinking for every reader."
    )

    def fake_gemini_urlopen(req, timeout):
        payload = json.loads(req.data.decode("utf-8"))
        sys_parts = payload.get("systemInstruction", {}).get("parts", [])
        sys_text = " ".join(p.get("text", "") for p in sys_parts)
        if "Prepare accurate display metadata" in sys_text:
            text = json.dumps(
                {
                    "title_en": "Power Notes",
                    "title_am": "የኃይል ማስታወሻ",
                    "author_en": "Author A",
                    "author_am": "ደራሲ ሀ",
                    "description_en": "Summary.",
                    "description_am": "ማጠቃለያ።",
                    "languages": ["am"],
                    "chapter_label_en": "Chapter",
                    "chapter_label_am": "ምዕራፍ",
                }
            )
        else:
            text = json.dumps(
                {
                    "segments": [
                        {
                            "chapter_index": 1,
                            "title": "Chapter One",
                            "source_start": "Cleaned body prose describing the opening principles in detail",
                            "markdown": (
                                "Cleaned body prose describing the opening principles in detail, with concrete historical examples and strategic observations across multiple sentences so the text length mirrors a real book page.\n\n"
                                "![fig p1](images/fig1.png)"
                            ),
                        },
                        {
                            "chapter_index": 2,
                            "title": "Chapter Two",
                            "source_start": "Second chapter body prose continuing smoothly across the second",
                            "markdown": "Second chapter body prose continuing smoothly across the second page with detailed analysis of patience, discipline, and long-term thinking for every reader.",
                        },
                    ]
                }
            )

        class R:
            def read(self):
                return json.dumps(
                    {"candidates": [{"content": {"parts": [{"text": text}]}}]}
                ).encode("utf-8")

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        return R()

    formatter = GeminiFormatter(
        config=GeminiConfig(api_keys=("k1", "k2")),
        urlopen_fn=fake_gemini_urlopen,
    )

    with app.app_context():
        job_repo = app.pdf_job_repository
        book_repo = app.book_repository

        job = job_repo.create_job("alice", "uploads/alice/good.pdf", 4096)
        fake_s3.objects["uploads/alice/good.pdf"] = (b"%PDF-1.4\n...", "application/pdf")

        extracted = ExtractedBook(
            page_count=12,
            is_scanned=False,
            raw_markdown=raw_md,
            pdf_meta={"title": "Power Notes"},
            cover_webp=_tiny_webp_cover(),
            images=(ExtractedImage(filename="fig1.webp", data=b"RIFFWEBPFIG"),),
            filename_map={"fig1.png": "fig1.webp"},
            pdf_toc=((1, "Chapter 1: Chapter One", 1), (1, "Chapter 2: Chapter Two", 2)),
        )
        processor = PdfJobProcessor(
            job_repo=job_repo,
            book_repo=book_repo,
            storage=storage,
            extractor=FakeExtractor(extracted),
            formatter=formatter,
        )

        original_close_db = app.db_service.close_db
        original_upload_bytes = storage.upload_bytes
        db_connection_closed = False

        def close_db_before_assets():
            nonlocal db_connection_closed
            original_close_db()
            db_connection_closed = True

        def upload_bytes_after_db_close(object_key, data, content_type):
            if object_key.startswith("books/power-notes/"):
                assert db_connection_closed
            original_upload_bytes(object_key, data, content_type)

        monkeypatch.setattr(app.db_service, "close_db", close_db_before_assets)
        monkeypatch.setattr(storage, "upload_bytes", upload_bytes_after_db_close)

        slug = processor.process_job(job["job_id"])
        assert slug == "power-notes"

        completed_job = job_repo.get_job(job["job_id"])
        assert completed_job["status"] == JobStatus.COMPLETED
        assert completed_job["book_slug"] == "power-notes"
        assert completed_job["page_count"] == 12
        assert "uploads/alice/good.pdf" not in fake_s3.objects
        assert "books/power-notes/cover-display.webp" in fake_s3.objects
        assert "books/power-notes/cover-thumb.webp" in fake_s3.objects
        assert "books/power-notes/images/fig1.webp" in fake_s3.objects

        saved_book = book_repo.get_book("power-notes")
        assert saved_book["status"] == BookStatus.DRAFT
        ch1 = book_repo.get_chapter("power-notes", 1)
        ch2 = book_repo.get_chapter("power-notes", 2)
        assert ch1["title"] == "Chapter One"
        assert "/api/books/power-notes/assets/fig1.webp" in ch1["body"]
        assert ch2["title"] == "Chapter Two"

        # Page limit error fails loudly
        job2 = job_repo.create_job("alice", "uploads/alice/huge.pdf", 4096)
        fake_s3.objects["uploads/alice/huge.pdf"] = (b"%PDF-1.4\n...", "application/pdf")
        failing_processor = PdfJobProcessor(
            job_repo=job_repo,
            book_repo=book_repo,
            storage=storage,
            extractor=FakeExtractor(PdfExtractionError("PDF has 300 pages, exceeding the 250-page limit.")),
            formatter=formatter,
        )
        with pytest.raises(PdfExtractionError, match="250-page limit"):
            failing_processor.process_job(job2["job_id"])

        failed_job = job_repo.get_job(job2["job_id"])
        assert failed_job["status"] == JobStatus.FAILED
        assert "250-page limit" in failed_job["error_message"]


def test_retry_regenerates_invalid_slug_and_restores_assets(tmp_path, monkeypatch):
    monkeypatch.delenv("NEON_DB", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "DATABASE_PATH": str(tmp_path / "invalid-slug-retry.db"),
        }
    )
    fake_s3 = FakeS3Client()
    storage = B2StorageService(
        config=B2S3Config(
            bucket="bucket",
            endpoint_url="https://s3.us-east-005.backblazeb2.com",
            region="us-east-005",
            access_key_id="k",
            secret_access_key="s",
        ),
        client_factory=lambda _cfg: fake_s3,
    )

    title_en = "Property Tax Administration System for the Bole District"
    chapter_one = (
        "Chapter 1: Property Records\n"
        "Property records establish the basis for fair municipal taxation and accurate administration.\n"
        "![Figure](fig1.png)"
    )
    chapter_two = (
        "Chapter 2: Local Assessments\n"
        "Local assessments use consistent valuation practices to support transparent public services."
    )

    class ResumeFormatter:
        provider = "test"
        model = "test"

        def set_prompt_context(self, *_args, **_kwargs):
            pass

        def extract_metadata(self, _front_matter_md, _pdf_meta):
            return {
                "title_en": title_en,
                "title_am": "የቦሌ የግብር አስተዳደር",
                "author_en": "Test Author",
                "author_am": "ደራሲ",
                "description_en": "A test book.",
                "description_am": "የሙከራ መጽሐፍ።",
                "languages": ["en"],
                "chapter_label_en": "Chapter",
                "chapter_label_am": "ምዕራፍ",
            }

        def process_structured_chunk(self, **_kwargs):
            return {
                "segments": [
                    {
                        "chapter_index": 1,
                        "title": "Property Records",
                        "source_start": chapter_one.splitlines()[0],
                        "markdown": chapter_one,
                    },
                    {
                        "chapter_index": 2,
                        "title": "Local Assessments",
                        "source_start": chapter_two.splitlines()[0],
                        "markdown": chapter_two,
                    },
                ]
            }

    extracted = ExtractedBook(
        page_count=2,
        is_scanned=False,
        raw_markdown=(
            f"<!-- page 1 -->\n{chapter_one}\n"
            f"<!-- page 2 -->\n{chapter_two}"
        ),
        pdf_meta={},
        cover_webp=_tiny_webp_cover(),
        images=(ExtractedImage(filename="fig1.webp", data=b"RIFFWEBPFIG"),),
        filename_map={"fig1.png": "fig1.webp"},
        pdf_toc=(
            (1, "Chapter 1: Property Records", 1),
            (1, "Chapter 2: Local Assessments", 2),
        ),
    )

    with app.app_context():
        job_repo = app.pdf_job_repository
        book_repo = app.book_repository
        job = job_repo.create_job("alice", "uploads/alice/invalid-slug.pdf", 2048)
        fake_s3.objects["uploads/alice/invalid-slug.pdf"] = (b"%PDF-1.4\n...", "application/pdf")
        processor = PdfJobProcessor(
            job_repo=job_repo,
            book_repo=book_repo,
            storage=storage,
            extractor=FakeExtractor(extracted),
            formatter=ResumeFormatter(),
        )

        def interrupted_create_book(**_kwargs):
            raise RuntimeError("simulated create interruption")

        with monkeypatch.context() as patch:
            patch.setattr(book_repo, "create_book", interrupted_create_book)
            with pytest.raises(RuntimeError, match="simulated create interruption"):
                processor.process_job(job["job_id"])

        failed_job = job_repo.get_job(job["job_id"])
        assert failed_job["status"] == JobStatus.FAILED
        artifact_key, checkpoint_key = processor._artifact_keys(job["job_id"])
        assert storage.object_exists(artifact_key)
        assert storage.object_exists(checkpoint_key)

        invalid_slug = "property-tax-administration-system-for-the-bole-"
        job_repo.update_job(
            job["job_id"],
            status=JobStatus.FAILED,
            book_slug=invalid_slug,
            error_message="Invalid book slug from the previous attempt.",
        )
        job_repo.update_job(
            job["job_id"],
            status=JobStatus.QUEUED,
            stage_message="Retry queued",
            clear_error=True,
            allow_from_failed=True,
        )
        fake_s3.head_object_calls = 0
        fake_s3.list_objects_calls = 0

        slug = processor.process_job(job["job_id"])

        assert fake_s3.head_object_calls == 1  # checkpoint lookup only
        assert fake_s3.list_objects_calls == 1  # assets reconciled by prefix
        assert slug == "property-tax-administration-system-for-the-bole"
        assert re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug)
        retried_job = job_repo.get_job(job["job_id"])
        assert retried_job["status"] == JobStatus.COMPLETED
        assert retried_job["book_slug"] == slug
        assert book_repo.get_book(slug)["status"] == BookStatus.DRAFT
        assert book_repo.get_chapter(slug, 1) is not None
        assert book_repo.get_chapter(slug, 2) is not None
        assert storage.object_exists(f"books/{slug}/cover-display.webp")
        assert storage.object_exists(f"books/{slug}/cover-thumb.webp")
        assert storage.object_exists(f"books/{slug}/images/fig1.webp")
        assert f"/api/books/{slug}/assets/fig1.webp" in book_repo.get_chapter(slug, 1)["body"]


def test_sequential_streaming_and_subheading_regression(tmp_path, monkeypatch):
    """Verify live closed-chapter streaming and that ALL-CAPS subheadings stay inside chapter 1."""
    monkeypatch.delenv("NEON_DB", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "DATABASE_PATH": str(tmp_path / "stream.db"),
        }
    )
    fake_s3 = FakeS3Client()
    storage = B2StorageService(
        config=B2S3Config(
            bucket="bucket",
            endpoint_url="https://s3.us-east-005.backblazeb2.com",
            region="us-east-005",
            access_key_id="k",
            secret_access_key="s",
        ),
        client_factory=lambda _cfg: fake_s3,
    )

    page1 = "<!-- page 1 -->\nChapter 1: Know Strategy\n" + ("word " * 900)
    page2 = (
        "<!-- page 2 -->\n"
        + ("Consider it war against confusion and keep your eyes wide open to what unfolds. ")
        + ("word " * 800)
    )
    page3 = (
        "<!-- page 3 -->\n"
        + ("REDISCOVER CURIOSITY—OPENNESS\n" + ("word " * 800))
    )
    page4 = "<!-- page 4 -->\nChapter 2: Quiet Patience\n" + ("Calmness is an anchor. " * 200)

    mid_job_chapter_counts: list[int] = []
    chunk_texts = [page1, page2, page3, page4]

    with app.app_context():
        job = app.pdf_job_repository.create_job("alice", "uploads/alice/book.pdf", 8192)
        fake_s3.objects["uploads/alice/book.pdf"] = (b"%PDF-1.4\n...", "application/pdf")

        class RegressionSpyFormatter(GeminiFormatter):
            def __init__(self):
                super().__init__(config=GeminiConfig(api_keys=("k1",)))
                self.calls = []

            def extract_metadata(self, front_matter_md, pdf_meta):
                return {
                    "title_en": "Streamed Book",
                    "title_am": "የተዘጋጀ መጽሐፍ",
                    "author_en": "Author",
                    "author_am": "ደራሲ",
                    "description_en": "Desc",
                    "description_am": "መግለጫ",
                    "languages": ["en"],
                    "chapter_label_en": "Chapter",
                    "chapter_label_am": "ምዕራፍ",
                }

            def process_structured_chunk(
                self, chunk_md, open_index, window_entries, chunk_index, total_chunks,
                retry_reason=None, temperature=0.1, **kwargs
            ):
                self.calls.append((chunk_index, open_index, [e.index for e in window_entries]))
                if chunk_index == 0:
                    # Chunk 0: Chapter 1 opens (pages 1-2)
                    body_0 = "\n\n".join(chunk_md.splitlines()[2:])
                    return {
                        "segments": [
                            {
                                "chapter_index": 1,
                                "title": "Know Strategy",
                                "source_start": "word word word word word word word word",
                                "markdown": body_0,
                            }
                        ]
                    }
                if chunk_index == 1:
                    # The second processing chunk continues chapter 1 only.
                    mid_job_chapter_counts.append(
                        len(app.book_repository.get_chapters_sidebar("streamed-book"))
                    )
                    return {
                        "segments": [
                            {
                                "chapter_index": 1,
                                "title": "",
                                "source_start": "",
                                "markdown": chunk_md.replace(
                                    "REDISCOVER CURIOSITY—OPENNESS",
                                    "### Rediscover Curiosity—Openness",
                                ),
                            }
                        ]
                    }

                # The final processing chunk starts chapter 2 and closes chapter 1.
                ch2_body = chunk_md.split("Chapter 2: Quiet Patience", 1)[1].strip()
                return {
                    "segments": [
                        {
                            "chapter_index": 2,
                            "title": "Quiet Patience",
                            "source_start": "Calmness is an anchor. Calmness is an anchor.",
                            "markdown": ch2_body,
                        }
                    ]
                }

        spy = RegressionSpyFormatter()
        extracted = ExtractedBook(
            page_count=4,
            is_scanned=False,
            raw_markdown="\n".join(chunk_texts),
            pdf_meta={},
            cover_webp=_tiny_webp_cover(),
            images=(),
            filename_map={},
            pdf_toc=((1, "Chapter 1: Know Strategy", 1), (1, "Chapter 2: Quiet Patience", 4)),
        )
        processor = PdfJobProcessor(
            job_repo=app.pdf_job_repository,
            book_repo=app.book_repository,
            storage=storage,
            extractor=FakeExtractor(extracted),
            formatter=spy,
        )

        slug = processor.process_job(job["job_id"])
        assert slug == "streamed-book"
        assert mid_job_chapter_counts == [0]
        assert spy.calls[0][1] is None
        assert spy.calls[1][1] == 1

        chapters = app.book_repository.get_chapters_sidebar("streamed-book")
        chapter_rows = [
            app.book_repository.get_chapter(
                "streamed-book", int(chapter["id"]), language="en"
            )
            for chapter in chapters
        ]
        chapter_rows = [chapter for chapter in chapter_rows if chapter]
        ch1_parts = [
            chapter for chapter in chapter_rows
            if chapter["title"].startswith("Know Strategy")
        ]
        ch2_parts = [
            chapter for chapter in chapter_rows
            if chapter["title"].startswith("Quiet Patience")
        ]
        assert ch1_parts and ch2_parts
        assert len(ch1_parts) + len(ch2_parts) == len(chapter_rows)
        ch1_content = "\n".join(chapter["body"] for chapter in ch1_parts)
        assert "Consider it war against confusion" in ch1_content
        assert "### Rediscover Curiosity—Openness" in ch1_content
        ch2_content = "\n".join(chapter["body"] for chapter in ch2_parts)
        assert "Calmness is an anchor" in ch2_content
