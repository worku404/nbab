import pytest

from worker.chapters.chapter_accumulator import ClosedChapter
from worker.chapters.chapter_builder import (
    CHAPTER_SPLIT_MAX_CHARS,
    CHAPTER_SPLIT_TARGET_CHARS,
    ChapterBuilder,
)
from worker.pdf_pipeline import PdfJobProcessor


def test_split_oversized_chapter_validation_errors():
    with pytest.raises(ValueError, match="Chapter title must be a non-empty string"):
        ChapterBuilder.split_oversized_chapter("   ", "Some text.", "en")

    with pytest.raises(ValueError, match="body_markdown must be a string"):
        ChapterBuilder.split_oversized_chapter("Intro", None, "en")  # type: ignore[arg-type]

    with pytest.raises(ValueError, match="language must be a non-empty string"):
        ChapterBuilder.split_oversized_chapter("Intro", "Some text.", "")

    with pytest.raises(ValueError, match="Invalid chapter split bounds"):
        ChapterBuilder.split_oversized_chapter(
            "Intro", "Some text.", "en", target_chars=2000, max_chars=2000
        )

    with pytest.raises(ValueError, match="Unsupported language"):
        ChapterBuilder.split_oversized_chapter(
            "Intro", "A" * (CHAPTER_SPLIT_MAX_CHARS + 1), "fr"
        )


def test_split_oversized_chapter_leaves_chapters_at_or_below_max_unchanged():
    exact_max = "A" * CHAPTER_SPLIT_MAX_CHARS
    assert ChapterBuilder.split_oversized_chapter("Short Chapter", exact_max, "en") == [
        ("Short Chapter", exact_max)
    ]
    assert ChapterBuilder.split_oversized_chapter("ዝምታ", "ሀ" * 1500, "am") == [
        ("ዝምታ", "ሀ" * 1500)
    ]
    assert ChapterBuilder.split_oversized_chapter("Empty", "   \n  ", "en") == []


def test_split_oversized_chapter_english_sentence_boundaries_and_no_char_duplication():
    sentences = [(letter * 2100) + "." for letter in "ABCDEFGH"]
    full_body = " ".join(sentences)

    assert len(full_body) > CHAPTER_SPLIT_MAX_CHARS
    parts = ChapterBuilder.split_oversized_chapter("The Way of Power", full_body, "en")

    assert parts == [
        ("The Way of Power - Part 1", " ".join(sentences[:3])),
        ("The Way of Power - Part 2", " ".join(sentences[3:6])),
        ("The Way of Power - Part 3", " ".join(sentences[6:])),
    ]
    assert " ".join(body for _, body in parts) == full_body


def test_split_oversized_chapter_amharic_sentence_boundaries_with_and_without_spaces():
    # First Amharic full stop appears without a trailing space (common in OCR output).
    part1_body = ("ሀ" * 2110) + "።"
    part2_body = ("ለ" * 2200) + "።"
    part3_body = ("ሐ" * 1800) + "።"
    full_body = f"{part1_body}{part2_body} {part3_body}"

    parts = ChapterBuilder.split_oversized_chapter(
        "ፍቅር", full_body, "am", target_chars=1500, max_chars=4000
    )

    assert parts == [
        ("ፍቅር - ክፍል 1", part1_body),
        ("ፍቅር - ክፍል 2", part2_body),
        ("ፍቅር - ክፍል 3", part3_body),
    ]


def test_split_oversized_chapter_mixed_language_and_protected_markdown_spans():
    prefix = "A" * (CHAPTER_SPLIT_TARGET_CHARS - 10)
    decimal_and_image = " pi is 3.14 and ![Fig](/api/books/book-1/assets/fig1.webp) stays whole."
    tail = " " + ("D" * 1800) + "."
    full_body = prefix + decimal_and_image + tail

    parts = ChapterBuilder.split_oversized_chapter(
        "Diagrams", full_body, "en", target_chars=4500, max_chars=6000
    )

    assert len(parts) == 2
    assert parts[0][0] == "Diagrams - Part 1"
    assert parts[1][0] == "Diagrams - Part 2"
    # Must NOT split inside `3.14` or `.webp` inside the image link.
    assert "3.14" in parts[0][1]
    assert "![Fig](/api/books/book-1/assets/fig1.webp)" in parts[0][1]
    assert parts[0][1].endswith("stays whole.")
    assert parts[1][1] == ("D" * 1800) + "."

    # Mixed language resolves label from dominant script.
    am_mixed = ("ሀ" * 2200) + "። " + ("ለ" * 2200) + "።"
    am_parts = ChapterBuilder.split_oversized_chapter(
        "መግቢያ", am_mixed, "mixed", target_chars=1500, max_chars=3000
    )
    assert [title for title, _ in am_parts] == ["መግቢያ - ክፍል 1", "መግቢያ - ክፍል 2"]


def test_split_oversized_chapter_terminates_without_punctuation_and_preserves_suffix():
    unpunctuated = ("word " * 800).strip()
    long_title = "X" * 198
    parts = ChapterBuilder.split_oversized_chapter(
        long_title, unpunctuated, "en", target_chars=1500, max_chars=2500
    )

    assert len(parts) >= 2
    for idx, (part_title, part_body) in enumerate(parts, start=1):
        assert len(part_title) <= 200
        assert part_title.endswith(f" - Part {idx}")
        assert part_body

    # Single-part case when the only full stop is at the very end should keep original title.
    single_sentence = ("A" * (CHAPTER_SPLIT_MAX_CHARS + 100)) + "."
    single_parts = ChapterBuilder.split_oversized_chapter("Long Sentence", single_sentence, "en")
    assert single_parts == [("Long Sentence", single_sentence)]


def test_persist_closed_chapters_splits_oversized_and_assigns_sequential_ids():
    recorded_batches: list[tuple[str, list[dict]]] = []

    class FakeBookRepo:
        def upsert_appended_chapters(self, slug: str, rows: list[dict]) -> None:
            recorded_batches.append((slug, rows))

    class UnusedDep:
        pass

    processor = PdfJobProcessor(
        job_repo=UnusedDep(),  # type: ignore[arg-type]
        book_repo=FakeBookRepo(),  # type: ignore[arg-type]
        storage=UnusedDep(),  # type: ignore[arg-type]
        extractor=UnusedDep(),  # type: ignore[arg-type]
        formatter=UnusedDep(),  # type: ignore[arg-type]
    )

    short_md = "አጭር ምዕራፍ።"
    long_p1 = ("ሀ" * 4600) + "።"
    long_p2 = ("ለ" * 4620) + "።"
    long_p3 = ("ሐ" * 4500) + "።"
    closed = [
        ClosedChapter(title="ዝምታ", start_page=1, end_page=9, markdown=short_md),
        ClosedChapter(
            title="ፍቅር",
            start_page=10,
            end_page=82,
            markdown=f"{long_p1} {long_p2} {long_p3}",
        ),
    ]

    next_cid = processor._persist_closed_chapters(
        slug="test-am-book",
        closed_chapters=closed,
        primary_lang="am",
        filename_map={},
        start_chapter_id=1,
    )

    assert next_cid == 5
    assert len(recorded_batches) == 1
    slug, rows = recorded_batches[0]
    assert slug == "test-am-book"
    assert [(r["id"], r["title"], r["language"]) for r in rows] == [
        (1, "ዝምታ", "am"),
        (2, "ፍቅር - ክፍል 1", "am"),
        (3, "ፍቅር - ክፍል 2", "am"),
        (4, "ፍቅር - ክፍል 3", "am"),
    ]
    assert rows[0]["body_markdown"] == short_md
    assert rows[1]["body_markdown"] == long_p1
    assert rows[2]["body_markdown"] == long_p2
    assert rows[3]["body_markdown"] == long_p3
