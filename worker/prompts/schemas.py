"""Structured JSON response schemas shared across PDF worker AI providers."""

from __future__ import annotations

METADATA_SCHEMA: dict = {
    "type": "OBJECT",
    "properties": {
        "title_en": {"type": "STRING"},
        "title_am": {"type": "STRING"},
        "author_en": {"type": "STRING"},
        "author_am": {"type": "STRING"},
        "description_en": {"type": "STRING"},
        "description_am": {"type": "STRING"},
        "languages": {"type": "ARRAY", "items": {"type": "STRING"}},
        "chapter_label_en": {"type": "STRING"},
        "chapter_label_am": {"type": "STRING"},
    },
    "required": [
        "title_en",
        "title_am",
        "author_en",
        "author_am",
        "description_en",
        "description_am",
        "languages",
        "chapter_label_en",
        "chapter_label_am",
    ],
}

TOC_EXTRACTION_SCHEMA: dict = {
    "type": "ARRAY",
    "items": {
        "type": "OBJECT",
        "properties": {
            "label": {"type": "STRING"},
            "title": {"type": "STRING"},
            "page": {"type": "INTEGER", "nullable": True},
        },
        "required": ["label", "title", "page"],
    },
}

STRUCTURED_CHUNK_SCHEMA: dict = {
    "type": "OBJECT",
    "properties": {
        "segments": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "chapter_index": {"type": "INTEGER", "nullable": True},
                    "title": {"type": "STRING"},
                    "source_start": {"type": "STRING"},
                    "markdown": {"type": "STRING"},
                },
                "required": ["chapter_index", "title", "source_start", "markdown"],
            },
        }
    },
    "required": ["segments"],
}

TRANSLATION_PART_SCHEMA: dict = {
    "type": "OBJECT",
    "properties": {
        "part_id": {"type": "STRING"},
        "source_hash": {"type": "STRING"},
        "title_am": {"type": "STRING"},
        "translation": {"type": "STRING"},
    },
    "required": ["part_id", "source_hash", "title_am", "translation"],
}

TRANSLATED_TOC_TITLES_SCHEMA: dict = {
    "type": "ARRAY",
    "items": {
        "type": "OBJECT",
        "properties": {
            "index": {"type": "INTEGER"},
            "title_am": {"type": "STRING"},
        },
        "required": ["index", "title_am"],
    },
}
