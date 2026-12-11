# Version 2 roadmap and implementation status

This document records roadmap items from the uploaded-book and audio plans. Status below is checked against the current website source; it is not a promise or a complete product backlog. The Flutter client is outside this scope.

| Roadmap area | Current status |
|---|---|
| Bilingual database chapter schema | **Implemented**: schema upgrade `v7_bilingual_book_chapters` includes language in the chapter primary key; repository reads/writes language variants. |
| Scheduled translation of existing English database books | **Not implemented as a scheduled job**. The PDF upload worker has an English-source Amharic translation path, which is a different workflow. |
| Scheduled TTS for database-backed books | **Not implemented**. The reader serves pre-generated audio caches for supported flagship sections and has no database-book audio key workflow. |
| Per-book audio URL/runtime resolution endpoint | **Not implemented**. `/api/sections/<id>/audio` is the flagship JSON-book endpoint; there is no `/api/books/<slug>/tts` route in the current route set. |

## 1. Bilingual chapter schema — implemented

The database initializer applies `v7_bilingual_book_chapters`. The `book_chapters` identity is `(book_slug, chapter_id, language)`, allowing a language variant for a chapter to coexist with another. `DatabaseBookRepository` selects chapter rows by language, and sidebar summaries collect the available language variants.

This does not imply that all books already have all translations. Availability is per book and per chapter.

## 2. Scheduled Amharic translation worker — not implemented

The previously proposed scheduled worker would query stored English chapter rows missing Amharic counterparts and translate them over time. No such scheduled database-translation workflow is checked in.

The current PDF pipeline can produce Amharic translations for eligible English-source uploads as part of processing a PDF job. It is not a background backfill for existing books.

## 3. Scheduled Amharic AI voice worker — not implemented

The proposed worker would generate and upload audio for database chapters and persist an audio object key. The current database schema has no `audio_key` field on `book_chapters`, and the database book repository reports `has_audio` as false.

`TTSService` only looks up pre-generated hash-named files for section text. It does not generate audio during reader requests. `generate_audio_gemini.py` is a standalone utility; there is no checked-in scheduled audio-generation workflow.

## 4. Book audio URL resolution — not implemented

The proposed `/api/books/<slug>/tts` endpoint is not present. Current chapter audio uses the flagship `/api/sections/<section_id>/audio?lang=...` route. Background music is exposed through `/api/reader/background-music` and is separate from chapter narration.

## Updating this document

When a roadmap item ships, verify the schema, worker, routes, tests, and deployment workflow before changing its status. Link the user-facing API and operations documentation from the implementation change.
