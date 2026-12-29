from __future__ import annotations

import pytest

from worker.chapters.back_matter import trim_back_matter_markdown
from worker.pdf_job_resume import _trim_and_report_back_matter
from worker.toc_detector import PdfExtractionError, TocEntry, apply_skip_filter


@pytest.mark.parametrize(
    "title",
    [
        "Acknowledgment",
        "Acknowledgments",
        "Acknowledgements",
        "Appendix",
        "Appendices",
        "Appendixes",
        "Annex",
        "Annexes",
        "Reference",
        "References",
        "Bibliography",
        "Bibliographies",
        "Glossary",
        "Glossaries",
        "Index",
        "Indexes",
        "Indices",
        "Endnote",
        "Endnotes",
        "Footnote",
        "Footnotes",
        "Further Reading",
        "About the Author",
        "Colophon",
        "ምስጋና",
        "አባሪዎች",
        "ማጣቀሻዎች",
        "ቃላት መፍቻ",
    ],
)
def test_back_matter_toc_entries_are_excluded_without_reindexing_regular_chapters(title: str) -> None:
    entries = [
        TocEntry(index=1, label="1", title="First Chapter", page_hint=1),
        TocEntry(index=2, label="", title=title, page_hint=10),
    ]

    active, marked = apply_skip_filter(entries)

    assert [entry.title for entry in active] == ["First Chapter"]
    assert [entry.index for entry in active] == [1]
    assert marked[1].skip is True


@pytest.mark.parametrize("listed_in_toc", [False, True], ids=["unlisted", "listed"])
def test_standalone_appendix_heading_trims_body_before_ai(
    listed_in_toc: bool,
) -> None:
    markdown = (
        "<!-- page 4 -->\nChapter 7: Final Chapter\n"
        "The final chapter body must remain intact and available for translation.\n"
        "<!-- page 5 -->\nAppendix A\n"
        "UNIQUE_APPENDIX_BODY_SENTINEL should never reach an AI request."
    )
    final_chapter = TocEntry(index=1, label="Chapter 7", title="Final Chapter", page_hint=4)
    all_entries = (
        final_chapter,
        TocEntry(index=2, label="", title="Appendix A", page_hint=5),
    ) if listed_in_toc else (final_chapter,)

    result = trim_back_matter_markdown(
        markdown,
        chapter_entries=(final_chapter,),
        all_toc_entries=all_entries,
    )

    assert "The final chapter body must remain intact" in result.markdown
    assert "UNIQUE_APPENDIX_BODY_SENTINEL" not in result.markdown
    assert result.cutoff_heading == "Appendix A"
    assert result.cutoff_method == "standalone_heading"
    assert result.unresolved_titles == ()


def test_same_page_back_matter_heading_keeps_final_chapter_body() -> None:
    markdown = (
        "<!-- page 12 -->\n## Final Chapter\n"
        "Final chapter text ending on the same page.\n\n"
        "## References\n"
        "REFERENCE_BODY_SENTINEL"
    )
    final_chapter = TocEntry(index=1, label="", title="Final Chapter", page_hint=12)

    result = trim_back_matter_markdown(markdown, chapter_entries=(final_chapter,))

    assert "Final chapter text ending on the same page." in result.markdown
    assert "## References" not in result.markdown
    assert "REFERENCE_BODY_SENTINEL" not in result.markdown
    assert result.cutoff_page == 12


def test_acknowledgements_before_the_final_chapter_keep_existing_front_matter_behavior() -> None:
    markdown = (
        "<!-- page 1 -->\n# Acknowledgements\n"
        "Thanks to everyone who contributed.\n\n"
        "# Final Chapter\nChapter body remains intact."
    )
    final_chapter = TocEntry(index=1, label="", title="Final Chapter", page_hint=1)
    acknowledgements = TocEntry(index=2, label="", title="Acknowledgements", page_hint=1)

    result = trim_back_matter_markdown(
        markdown,
        chapter_entries=(final_chapter,),
        all_toc_entries=(final_chapter, acknowledgements),
    )

    assert result.markdown == markdown
    assert result.removed_chars == 0
    assert result.unresolved_titles == ()


def test_inline_back_matter_mentions_are_not_treated_as_section_boundaries() -> None:
    markdown = (
        "<!-- page 2 -->\nFinal Chapter\n"
        "The final chapter body describes how an appendix might be organized.\n"
        "<!-- page 3 -->\n"
        "Appendix A discusses an example in the prose, rather than starting a section.\n"
        "No supplemental section starts on this page."
    )
    final_chapter = TocEntry(index=1, label="", title="Final Chapter", page_hint=2)

    result = trim_back_matter_markdown(markdown, chapter_entries=(final_chapter,))

    assert result.markdown == markdown
    assert result.removed_chars == 0
    assert result.unresolved_titles == ()


def test_back_matter_toc_page_hint_is_used_when_heading_text_is_missing() -> None:
    markdown = (
        "<!-- page 1 -->\nFinal Chapter\n"
        "The final chapter body has been extracted correctly.\n"
        "<!-- page 8 -->\n"
        "OCR omitted the printed heading but the appendix body begins here.\n"
        "APPENDIX_PAGE_HINT_SENTINEL"
    )
    final_chapter = TocEntry(index=1, label="", title="Final Chapter", page_hint=1)
    appendix = TocEntry(index=2, label="Appendix", title="", page_hint=8)

    result = trim_back_matter_markdown(
        markdown,
        chapter_entries=(final_chapter,),
        all_toc_entries=(final_chapter, appendix),
    )

    assert "The final chapter body has been extracted correctly." in result.markdown
    assert "APPENDIX_PAGE_HINT_SENTINEL" not in result.markdown
    assert result.cutoff_method == "toc_page_hint"
    assert result.cutoff_page == 8
    assert result.cutoff_heading == "Appendix"


def test_same_page_back_matter_hint_is_unresolved_without_heading_text() -> None:
    markdown = "<!-- page 5 -->\n# Final Chapter\nFull chapter body on this page."
    final_chapter = TocEntry(index=1, label="", title="Final Chapter", page_hint=5)
    appendix = TocEntry(index=2, label="", title="Appendix", page_hint=5)

    result = trim_back_matter_markdown(
        markdown,
        chapter_entries=(final_chapter,),
        all_toc_entries=(final_chapter, appendix),
    )

    assert result.markdown == markdown
    assert result.cutoff_method is None
    assert result.unresolved_titles == ("Appendix",)


def test_page_hint_fallback_requires_a_located_final_chapter_anchor() -> None:
    markdown = (
        "<!-- page 1 -->\nChapter body without a matching chapter heading.\n"
        "<!-- page 8 -->\nSupplemental body with no recoverable section heading."
    )
    missing_chapter = TocEntry(index=1, label="", title="Final Chapter", page_hint=1)
    appendix = TocEntry(index=2, label="References", title="", page_hint=8)

    result = trim_back_matter_markdown(
        markdown,
        chapter_entries=(missing_chapter,),
        all_toc_entries=(missing_chapter, appendix),
    )

    assert result.markdown == markdown
    assert result.cutoff_method is None
    assert result.unresolved_titles == ("References",)


def test_chapter_anchor_without_page_hint_uses_its_actual_page() -> None:
    markdown = (
        "<!-- page 6 -->\nUnrelated opening text.\n"
        "<!-- page 14 -->\nFinal Chapter\n"
        "Final chapter body on the same PDF page.\n"
        "# Bibliography\nBIBLIOGRAPHY_BODY_SENTINEL"
    )
    final_chapter = TocEntry(index=1, label="", title="Final Chapter", page_hint=None)

    result = trim_back_matter_markdown(markdown, chapter_entries=(final_chapter,))

    assert "Final chapter body on the same PDF page." in result.markdown
    assert "BIBLIOGRAPHY_BODY_SENTINEL" not in result.markdown
    assert result.cutoff_page == 14


def test_unresolved_boundary_stops_preparation_and_emits_review_event() -> None:
    class RecordingJobRepository:
        def __init__(self) -> None:
            self.events: list[tuple[object, ...]] = []

        def add_event(self, *args: object) -> None:
            self.events.append(args)

    class RecordingProcessor:
        def __init__(self) -> None:
            self._job_repo = RecordingJobRepository()

    processor = RecordingProcessor()
    text = (
        "<!-- page 1 -->\nChapter body without a title.\n"
        "<!-- page 2 -->\nNo recognizable heading."
    )
    chapter = TocEntry(index=1, label="", title="Final Chapter", page_hint=1)
    reference = TocEntry(index=2, label="", title="References", page_hint=8)

    with pytest.raises(PdfExtractionError, match="AI processing was stopped"):
        _trim_and_report_back_matter(
            processor,
            "job-123",
            text,
            chapter_entries=(chapter,),
            all_toc_entries=(chapter, reference),
        )

    assert len(processor._job_repo.events) == 1
    assert processor._job_repo.events[0][1] == "back_matter_boundary_unresolved"
    assert processor._job_repo.events[0][4] == {
        "titles": ["References"],
        "action": "stopped_before_ai",
    }


def test_chapter_title_below_page_top_is_not_a_reliable_anchor() -> None:
    middle_page = "\n".join(
        [f"Opening paragraph {number} with ordinary chapter text." for number in range(1, 10)]
        + ["Final Chapter"]
    )
    markdown = (
        "<!-- page 1 -->\nOpening pages.\n"
        f"<!-- page 2 -->\n{middle_page}\n"
        "<!-- page 8 -->\nSupplemental material without a recognized heading."
    )
    chapter = TocEntry(index=1, label="", title="Final Chapter", page_hint=1)
    references = TocEntry(index=2, label="", title="References", page_hint=8)

    result = trim_back_matter_markdown(
        markdown,
        chapter_entries=(chapter,),
        all_toc_entries=(chapter, references),
    )

    assert result.markdown == markdown
    assert result.unresolved_titles == ("References",)


def test_chapter_title_in_later_page_prose_is_not_a_reliable_anchor() -> None:
    markdown = (
        "<!-- page 1 -->\nOpening paragraph without the final chapter heading.\n"
        "<!-- page 2 -->\nA discussion of Final Chapter appears in this prose paragraph.\n"
        "<!-- page 8 -->\nSupplemental material with no recognized heading."
    )
    missing_chapter = TocEntry(index=1, label="", title="Final Chapter", page_hint=1)
    references = TocEntry(index=2, label="", title="References", page_hint=8)

    result = trim_back_matter_markdown(
        markdown,
        chapter_entries=(missing_chapter,),
        all_toc_entries=(missing_chapter, references),
    )

    assert result.markdown == markdown
    assert result.unresolved_titles == ("References",)
