# Nebab Reading Platform (ንባብ)

Live site: **[Nebab Reading Platform](https://nbab.vercel.app/)**

A mobile-first bilingual (**Amharic / English**) reading platform built with Flask and Neon PostgreSQL. Originally created for **48ቱ የሥልጣን ሕጎች** (*The 48 Laws of Power*), the platform now hosts multiple curated books with Markdown rendering, reading-time estimation, progress tracking, book & chapter likes, and pre-generated audio narration.

---

## Features

- **Home Dashboard (`/`):**
  - Displays up to **4 most recently read books** with chapter progress indicators when signed in (or a quick login prompt for guests—everyone can read every book for free without logging in).
  - Surfaces **up to 6 recommended books** ranked by book likes, enrollments, and reading time.
- **Paginated Library (`/books`):**
  - Shows book covers (`app/static/covers/`), reading-time estimates (`200` words/min formula), total enrolled readers, and book likes, paginated at **12 books per page**.
- **Book Overview & Enrollment (`/books/<slug>`):**
  - Shows full book details, available languages, table of contents, book-level like toggle, and a single contextual action: **Continue** (for enrolled users), **Start Reading** (enrolls logged-in users in one click), or free **Start Reading** for guests.
- **Unified Distraction-Free Reader (`/books/<slug>/read`):**
  - Preserves the *Lapis Court* editorial reader (light/dark themes, bilingual `አማ / EN` toggle, collapsible chapter sidebar, scroll/timer completion tracking, Home navigation button, and native Web Share / clipboard sharing).
  - **Markdown Books:** Renders numbered `.md` chapters (`Markdown` + `bleach` sanitization) with styled GitHub-style callouts (`[!NOTE]`, `[!TIP]`, `[!IMPORTANT]`, `[!WARNING]`, `[!CAUTION]`), interactive `<details>` concept checks, strikethrough, and task lists.
  - **Pre-Generated Audio Streaming:** Streams static `.mp3` narration from `instance/audio_cache/` (Amharic) and `instance/audio_cache_en/` (English) using HTTP Range requests and 1-year `Cache-Control` headers (`max-age=31536000, immutable`) with zero runtime TTS API calls.
- **30-Day Persistent Sessions:** Signed-in users stay remembered across browser restarts (`PERMANENT_SESSION_LIFETIME=timedelta(days=30)`).

---

## Current Library

- **The 48 Laws of Power** (`the-48-laws-of-power`) — Amharic & English (`data/sections.json`, `data/sections_en.json`) with pre-generated MP3 audio.
- **How To Win Friends and Influence People** (`how-to-win-friends-and-influence-people`) — 30 Amharic Markdown chapters (`books/How To Win Friends and Influence People/am/`).

---

## Adding a New Markdown Book

1. Create a folder under `books/<Book Name>/` with:
   - `cover-page.png` (or `.jpg`)
   - `book.json` defining `slug`, `title_en`, `title_am`, `author_en`, `author_am`, `description_en`, `description_am`, `"format": "markdown"`, and `"languages"`.
   - Subfolder `am/` and/or `en/` containing numbered Markdown files (`01-Chapter Title.md`, `02-Chapter Title.md`, ...).
2. `BookService` (`app/services/books.py`) automatically discovers numbered `.md` files in `am/` and `en/`, extracts `#`/`###` titles, computes word counts and reading times (`200` WPM), and updates language availability.
3. *(Optional for fastest mobile load)* Export a lightweight `420px`-wide WebP thumbnail to `app/static/covers/<slug>.webp` and reference `"cover_static": "/static/covers/<slug>.webp"` in `book.json`. Otherwise, `/books/<slug>/cover` serves the folder's cover image automatically.

---

## Getting Started

### Prerequisites

- Python 3.11+ (tested on Python 3.13)

### Installation

1. Clone or open the repository:
   ```powershell
   cd The_48_low_of_power
   ```

2. Create and activate a virtual environment:
   ```powershell
   python -m venv env
   # On Windows:
   env\Scripts\activate
   # On macOS/Linux:
   source env/bin/activate
   ```

3. Install dependencies:
   ```powershell
   pip install -r requirements.txt
   ```
   *(On slower connections, pass `--default-timeout=120 --retries=5 --no-cache-dir` if downloads time out.)*

---

## Configuration & Running Locally

### Environment Variables

Copy `.env.example` to `.env` for local development. The application reads `NEON_DB` (or `DATABASE_URL`) for PostgreSQL/Neon (`sslmode=require`), and falls back to local SQLite at `instance/likes.sqlite3` (or `/tmp/likes.sqlite3` on Vercel) when `NEON_DB` is not set.

Tables initialized automatically on first connection:
- `users`: accounts with Werkzeug-hashed passwords
- `book_enrollments`: per-user enrolled books, `last_chapter_id`, and `last_read_at`
- `book_likes` & `user_book_likes`: catalog-level book likes
- `chapter_progress`: completed chapter IDs scoped by `(username, book_slug, chapter_id)`
- `chapter_likes` & `user_chapter_likes`: chapter-level likes scoped by `(book_slug, chapter_id)`
- `schema_migrations` (+ legacy `section_likes`, `user_likes`, `user_progress`, `visitor_likes` backfilled automatically)

Set a long random `SECRET_KEY` for session signing, and set `SESSION_COOKIE_SECURE=true` in HTTPS production. Never commit `.env` or real credentials.

### Run Local Development Server

```powershell
$env:FLASK_APP="app"
$env:FLASK_DEBUG="1"
flask run
```

Open `http://127.0.0.1:5000/`.

---

## Running Tests

Isolated unit and integration tests use `pytest`:

```powershell
python -m pytest -v
```

---

## Deployment & Offline Audio Generation

- **Web Hosting (Vercel):** Configured via [`vercel.json`](vercel.json) and [`api/index.py`](api/index.py). Configure `NEON_DB`, `SECRET_KEY`, and `SESSION_COOKIE_SECURE=true` in Vercel Project Environment Variables.
- **Offline Audio Workflow (GitHub Actions):** [`.github/workflows/generate-audio.yml`](.github/workflows/generate-audio.yml) runs [`generate_audio_gemini.py`](generate_audio_gemini.py) manually or on a schedule (`0 */4 * * *`) using repository secret `GEMINI_API_KEY` to pre-generate MP3 files for *The 48 Laws of Power* and commit them back to `instance/audio_cache/` and `instance/audio_cache_en/`.

### Bilingual PDF Worker and Background Music

The PDF worker creates paired English and Amharic chapters. It uses Groq for English source structuring and Gemini for Amharic translation, so configure `GROQ_API_KEY` and `GEMINI_API_KEY` (or the supported numbered key variables) in the worker environment. The bilingual path accepts English-language PDFs only. Start or resume a job with:

```powershell
python -m worker.run_job --job-id <JOB_ID>
```

To play the reader's background soundtrack locally, keep `audio/audio1.opus` in the project. Remote playback reads the object `reader/background-music/audio1.opus` from Backblaze B2; upload the local file with:

```powershell
python -m worker.upload_background_music
```

The upload command requires `S3_BUCKET`, `S3_ENDPOINT_URL`, `S3_REGION`, `ACCESS_KEY_ID`, and `SECRET_ACCESS_KEY`. Uploading is a separate step; the web app does not automatically send the local audio file to B2.
