"""Stable, source-owned work items for bilingual chapter translation."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Any


@dataclass(frozen=True)
class ChapterPart:
    """One persisted English part and its pending Amharic translation."""

    job_id: str
    chapter_id: int
    source_chapter_index: int
    part_index: int
    part_count: int
    title_en: str
    source_markdown: str
    source_hash: str
    start_page: int
    end_page: int
    review_note: str = ""

    @property
    def part_id(self) -> str:
        return (
            f"{self.job_id}:{self.source_chapter_index}:"
            f"{self.part_index}:{self.source_hash}"
        )

    def to_payload(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "chapter_id": self.chapter_id,
            "source_chapter_index": self.source_chapter_index,
            "part_index": self.part_index,
            "part_count": self.part_count,
            "title_en": self.title_en,
            "source_markdown": self.source_markdown,
            "source_hash": self.source_hash,
            "start_page": self.start_page,
            "end_page": self.end_page,
            "review_note": self.review_note,
        }

    @classmethod
    def from_payload(cls, value: Any) -> "ChapterPart":
        if not isinstance(value, dict):
            raise ValueError("Translation part must be an object.")

        integer_fields = (
            "chapter_id",
            "source_chapter_index",
            "part_index",
            "part_count",
            "start_page",
            "end_page",
        )
        for field in integer_fields:
            field_value = value.get(field)
            if isinstance(field_value, bool) or not isinstance(field_value, int):
                raise ValueError(f"Translation part has an invalid {field}.")

        string_fields = (
            "job_id",
            "title_en",
            "source_markdown",
            "source_hash",
            "review_note",
        )
        for field in string_fields:
            if not isinstance(value.get(field), str):
                raise ValueError(f"Translation part has an invalid {field}.")

        part = cls(**{field: value[field] for field in (*integer_fields, *string_fields)})
        if (
            not part.job_id
            or part.chapter_id < 1
            or part.source_chapter_index < 1
            or part.part_count < 1
            or not 1 <= part.part_index <= part.part_count
            or not part.title_en.strip()
            or not part.source_markdown.strip()
            or len(part.source_hash) != 64
            or any(char not in "0123456789abcdef" for char in part.source_hash)
            or part.start_page < 1
            or part.end_page < part.start_page
        ):
            raise ValueError("Translation part contains invalid or empty values.")
        expected_hash = calculate_source_hash(
            source_chapter_index=part.source_chapter_index,
            part_index=part.part_index,
            source_markdown=part.source_markdown,
        )
        if part.source_hash != expected_hash:
            raise ValueError("Translation part source hash does not match its text.")
        return part


def calculate_source_hash(
    *,
    source_chapter_index: int,
    part_index: int,
    source_markdown: str,
) -> str:
    payload = {
        "source_chapter_index": source_chapter_index,
        "part_index": part_index,
        "source_markdown": source_markdown,
    }
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return sha256(encoded).hexdigest()
