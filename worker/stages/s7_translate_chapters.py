"""Stage 7: Bilingual chapter-part construction, Amharic translation, and checkpointing."""

from __future__ import annotations

from typing import Any

from app.services.pdf_jobs import PdfJobError
from worker.chapters.chapter_accumulator import (
    ChapterContinuationAccumulator,
    ClosedChapter,
    smart_join_parts,
)
from worker.chapters.chapter_builder import ChapterBuilder
from worker.chapters.chapter_contract import ChapterPart, calculate_source_hash
from worker.chapters.chapter_errors import ChunkValidationError
from worker.chapters.chapter_validation import validate_translation_response
from worker.formatters.formatter_errors import (
    FormatterMalformedResponseError,
    FormatterRecoverableRequestError,
    FormatterTruncatedResponseError,
)
from worker.stages.events import emit_event
from worker.stages.s6_format_chunks import process_chunk_with_recovery, validation_kind

MAX_TRANSLATION_BISECT_DEPTH = 3


def closed_chapters_to_checkpoint(chapters: list[ClosedChapter]) -> list[dict[str, Any]]:
    return [
        {
            "title": chapter.title,
            "start_page": chapter.start_page,
            "end_page": chapter.end_page,
            "markdown": chapter.markdown,
            "review_note": chapter.review_note,
            "chapter_index": chapter.chapter_index,
        }
        for chapter in chapters
    ]


def closed_chapters_from_checkpoint(value: Any) -> list[ClosedChapter]:
    if not isinstance(value, list):
        raise PdfJobError("Bilingual checkpoint closed_chapters must be a list.")
    chapters: list[ClosedChapter] = []
    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise PdfJobError(f"Bilingual checkpoint closed_chapters[{index}] must be an object.")
        start_page = item.get("start_page")
        end_page = item.get("end_page")
        chapter_index = item.get("chapter_index")
        if (
            not isinstance(item.get("title"), str)
            or not isinstance(item.get("markdown"), str)
            or not isinstance(item.get("review_note"), str)
            or isinstance(start_page, bool)
            or not isinstance(start_page, int)
            or start_page < 1
            or isinstance(end_page, bool)
            or not isinstance(end_page, int)
            or end_page < start_page
            or isinstance(chapter_index, bool)
            or not isinstance(chapter_index, int)
            or chapter_index < 1
        ):
            raise PdfJobError(f"Bilingual checkpoint closed_chapters[{index}] has invalid fields.")
        chapters.append(
            ClosedChapter(
                title=item["title"],
                start_page=start_page,
                end_page=end_page,
                markdown=item["markdown"],
                review_note=item["review_note"],
                chapter_index=chapter_index,
            )
        )
    return chapters


def _split_translation_part(part: ChapterPart) -> tuple[ChapterPart, ChapterPart] | None:
    """Split an oversized English translation part into two balanced ChapterParts."""
    halves = ChapterBuilder.bisect_chunk(part.source_markdown)
    if halves is None:
        return None
    left_md, right_md = halves[0].strip(), halves[1].strip()
    if not left_md or not right_md:
        return None
    left_part = ChapterPart(
        job_id=part.job_id,
        chapter_id=part.chapter_id,
        source_chapter_index=part.source_chapter_index,
        part_index=part.part_index,
        part_count=part.part_count,
        title_en=part.title_en,
        source_markdown=left_md,
        source_hash=calculate_source_hash(
            source_chapter_index=part.source_chapter_index,
            part_index=part.part_index,
            source_markdown=left_md,
        ),
        start_page=part.start_page,
        end_page=part.end_page,
        review_note=part.review_note,
    )
    right_part = ChapterPart(
        job_id=part.job_id,
        chapter_id=part.chapter_id,
        source_chapter_index=part.source_chapter_index,
        part_index=part.part_index,
        part_count=part.part_count,
        title_en=part.title_en,
        source_markdown=right_md,
        source_hash=calculate_source_hash(
            source_chapter_index=part.source_chapter_index,
            part_index=part.part_index,
            source_markdown=right_md,
        ),
        start_page=part.start_page,
        end_page=part.end_page,
        review_note=part.review_note,
    )
    return left_part, right_part


def translate_chapter_part_with_retry(
    processor: Any,
    job_id: str,
    part: ChapterPart,
    *,
    depth: int = 0,
) -> tuple[str, str]:
    formatter = processor._translation_formatter
    retry_reason: str | None = None
    for attempt in (1, 2):
        processor._ensure_not_cancelled(job_id)
        try:
            response = formatter.translate_chapter_part(
                part,
                request_attempt=attempt,
                retry_reason=retry_reason,
            )
            return validate_translation_response(response)
        except FormatterTruncatedResponseError:
            if depth < MAX_TRANSLATION_BISECT_DEPTH:
                halves = _split_translation_part(part)
                if halves is not None:
                    left_part, right_part = halves
                    emit_event(
                        processor,
                        job_id,
                        "translation_part_bisected",
                        "translation",
                        "Splitting an oversized English chapter part in half after hitting the output token limit",
                        {
                            "chapter_id": part.chapter_id,
                            "source_chapter_index": part.source_chapter_index,
                            "part_index": part.part_index,
                            "part_count": part.part_count,
                            "depth": depth + 1,
                            "left_chars": len(left_part.source_markdown),
                            "right_chars": len(right_part.source_markdown),
                            "failure_kind": "max_tokens",
                        },
                    )
                    left_title, left_body = translate_chapter_part_with_retry(
                        processor, job_id, left_part, depth=depth + 1
                    )
                    _right_title, right_body = translate_chapter_part_with_retry(
                        processor, job_id, right_part, depth=depth + 1
                    )
                    return left_title, smart_join_parts(left_body, right_body)
            raise
        except (FormatterMalformedResponseError, ChunkValidationError) as exc:
            if attempt == 2:
                raise
            retry_reason = str(exc)
            emit_event(
                processor,
                job_id,
                "translation_retry_started",
                "translation",
                "Retrying this Amharic chapter part after a response validation issue",
                {
                    "chapter_id": part.chapter_id,
                    "source_chapter_index": part.source_chapter_index,
                    "part_index": part.part_index,
                    "part_count": part.part_count,
                    "attempt": 2,
                    "failure_kind": validation_kind(exc),
                },
            )
    raise AssertionError("Translation retry loop exited without a result.")


def mark_translation_source_for_review(
    processor: Any,
    slug: str,
    part: ChapterPart,
) -> None:
    """Keep the saved English source visibly reviewable when its translation cannot be generated."""
    source = processor._book_repo.get_chapter(slug, part.chapter_id, language="en")
    if not source:
        raise PdfJobError(
            f"English source for translation part {part.part_id} is not saved.",
            code="BILINGUAL_SOURCE_MISSING",
        )
    note = (
        "Amharic translation could not be generated after a recoverable provider request error. "
        "English source was retained; review and translate this chapter manually."
    )
    existing_note = str(source.get("review_note") or "").strip()
    if note in existing_note:
        return
    combined_note = " ".join(filter(None, (existing_note, note)))
    processor._book_repo.upsert_appended_chapters(
        slug,
        [
            {
                "id": part.chapter_id,
                "language": "en",
                "title": source["title"],
                "body_markdown": source["body"],
                "review_note": combined_note,
            }
        ],
    )


def process_bilingual_chunk(
    processor: Any,
    *,
    job_id: str,
    slug: str,
    idx: int,
    total_chunks: int,
    chunk_md: str,
    extracted: Any,
    is_final_chunk: bool,
    accumulator: ChapterContinuationAccumulator,
    previous_tail: str,
    next_chapter_id: int,
    source_sha256: str,
    artifact_key: str,
    checkpoint_key: str,
    pending_source_chunk: dict[str, Any] | None,
) -> tuple[list[ClosedChapter], str, int, int]:
    """Process and translate one bilingual chunk, returning `(newly_closed, result_tail, next_chapter_id, recovery_count)`."""
    context_tail = previous_tail
    if pending_source_chunk is not None:
        if pending_source_chunk["chunk_index"] != idx:
            raise PdfJobError("Pending bilingual source chunk does not match the resume position.")
        english_closed = closed_chapters_from_checkpoint(pending_source_chunk["closed_chapters"])
        result_tail = pending_source_chunk["previous_tail"]
        context_tail = pending_source_chunk["context_tail"]
        raw_parts = pending_source_chunk.get("translation_parts")
        if isinstance(raw_parts, list):
            translation_parts = [ChapterPart.from_payload(item) for item in raw_parts]
        else:
            translation_parts, next_chapter_id = processor._build_bilingual_translation_parts(
                job_id=job_id,
                slug=slug,
                chapters=english_closed,
                filename_map=extracted.filename_map,
                start_chapter_id=next_chapter_id,
            )
            pending_source_chunk = {
                **pending_source_chunk,
                "translation_parts": [part.to_payload() for part in translation_parts],
            }
            processor._save_checkpoint(
                checkpoint_key,
                processor._checkpoint(
                    job_id,
                    source_sha256,
                    artifact_key,
                    idx,
                    total_chunks,
                    next_chapter_id,
                    accumulator,
                    previous_tail=context_tail,
                    bilingual=True,
                    pending_source_chunk=pending_source_chunk,
                ),
            )
    else:
        english_closed, result_tail, source_segment_indices = process_chunk_with_recovery(
            processor=processor,
            job_id=job_id,
            accumulator=accumulator,
            chunk_md=chunk_md,
            chunk_index=idx,
            total_chunks=total_chunks,
            is_scanned=extracted.is_scanned,
            text_only_scanned_pdf=extracted.text_only_scanned_pdf,
            is_final_chunk=is_final_chunk,
            previous_tail=context_tail,
            formatter=processor._formatter,
        )
        translation_parts, next_chapter_id = processor._build_bilingual_translation_parts(
            job_id=job_id,
            slug=slug,
            chapters=english_closed,
            filename_map=extracted.filename_map,
            start_chapter_id=next_chapter_id,
        )
        pending_source_chunk = {
            "chunk_index": idx,
            "closed_chapters": closed_chapters_to_checkpoint(english_closed),
            "segment_indices": source_segment_indices,
            "context_tail": context_tail,
            "previous_tail": result_tail,
            "translation_parts": [part.to_payload() for part in translation_parts],
        }
        processor._save_checkpoint(
            checkpoint_key,
            processor._checkpoint(
                job_id,
                source_sha256,
                artifact_key,
                idx,
                total_chunks,
                next_chapter_id,
                accumulator,
                previous_tail=context_tail,
                bilingual=True,
                pending_source_chunk=pending_source_chunk,
            ),
        )

    processor._persist_bilingual_english_parts(slug, translation_parts)
    recovery_count = 0
    for part in translation_parts:
        existing_translation = processor._book_repo.get_chapter(
            slug, part.chapter_id, language="am"
        )
        if existing_translation:
            continue
        emit_event(
            processor,
            job_id,
            "translation_started",
            "translation",
            "Translating a saved English chapter part into Amharic",
            {
                "chapter_id": part.chapter_id,
                "source_chapter_index": part.source_chapter_index,
                "part_index": part.part_index,
                "part_count": part.part_count,
            },
        )
        try:
            translated_title, translated_markdown = translate_chapter_part_with_retry(
                processor, job_id, part
            )
        except FormatterRecoverableRequestError as translation_exc:
            mark_translation_source_for_review(processor, slug, part)
            recovery_count += 1
            emit_event(
                processor,
                job_id,
                "translation_fallback_retained",
                "translation",
                "English source was retained because Amharic translation failed; review is required",
                {
                    "chapter_id": part.chapter_id,
                    "source_chapter_index": part.source_chapter_index,
                    "part_index": part.part_index,
                    "failure_kind": validation_kind(translation_exc),
                },
            )
            continue
        processor._persist_bilingual_amharic_part(
            slug, part, translated_title, translated_markdown
        )
        emit_event(
            processor,
            job_id,
            "translation_completed",
            "translation",
            "Amharic translation saved for this English chapter part",
            {
                "chapter_id": part.chapter_id,
                "source_chapter_index": part.source_chapter_index,
                "part_index": part.part_index,
                "part_count": part.part_count,
            },
        )

    return english_closed, result_tail, next_chapter_id, recovery_count
