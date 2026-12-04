# Version 2 Roadmap

> **Note:** These features are planned for Version 2 and are intentionally kept out of the live UI for now to avoid unnecessary cognitive load or distraction.

## 1. Bilingual Chapter & Audio Schema
- Migrate `book_chapters` primary key from `(book_slug, chapter_id)` to `(book_slug, chapter_id, language)` so English (`en`) and Amharic (`am`) chapters coexist per book.
- Add `audio_key` on `book_chapters` and `has_audio` on `books`.
- Update `DatabaseBookRepository.get_chapter()` and `get_chapters_sidebar()` to resolve the requested UI language first and fall back cleanly when translation is still in progress.

## 2. Scheduled Amharic Translation Worker (GitHub Actions)
- Add a scheduled (`schedule` + `workflow_dispatch`) worker using `GeminiKeyPool` across configured API keys.
- Query English chapters missing a matching `language='am'` row and translate them chronologically (`ORDER BY book_slug, chapter_id ASC`), preserving inline `![...](...)` image links.
- Persist each translated chapter immediately to `book_chapters` and append `"am"` to `books.languages_json` once all chapters for a book are complete.

## 3. Scheduled Amharic AI Voice Worker (GitHub Actions + Backblaze B2)
- Add a scheduled (`schedule` + `workflow_dispatch`) TTS worker using Gemini TTS + `ffmpeg`.
- Query `book_chapters` where `language = 'am'` and `audio_key IS NULL` chronologically, generate `.mp3` audio, upload to Backblaze B2 (`books/{slug}/audio/am/ch_{id}.mp3`), and save `audio_key` + `books.has_audio = TRUE`.

## 4. Automatic Runtime Detection
- Pass the active UI language (`am` / `en`) from `BookService.get_chapter()` to `DatabaseBookRepository.get_chapter()` so switching to `አማ` automatically displays newly translated Amharic chapters with no runtime configuration.
- Update `/api/books/<slug>/tts` to redirect (`302`) to a pre-signed Backblaze B2 URL when a database chapter has `audio_key`, enforcing `BookAccessPolicy.can_view()`.
