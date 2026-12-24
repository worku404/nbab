# Troubleshooting

**Audience:** developers and operators. Start with the component that owns the failing step and avoid exposing credentials or uploaded document text in logs.

## Website and account

### The site loads, but login/progress/likes are unavailable

- Check `NEON_DB`/`DATABASE_URL`, network access, PostgreSQL availability, and whether `psycopg2-binary` is installed.
- Without a database URL, local SQLite is used. On Vercel the fallback is under `/tmp` and is not persistent/shared.
- Check web logs for `Database availability check failed` and schema initialization exceptions.

### Users are logged out after deploy/restart

- Confirm `SECRET_KEY` is configured and unchanged. Changing it invalidates signed sessions.
- Over HTTPS, set `SESSION_COOKIE_SECURE=true`; for local HTTP testing, a Secure cookie can be rejected by the browser.
- Confirm browser cookies are enabled and requests remain on the same site origin.

### A user cannot view or edit a book

- Filesystem books are public and not editable through the draft editor.
- Database draft/rejected/pending books are visible only to the owner and admins; only the owner/admin can edit. Public books can be read by everyone.
- Check whether the user is signed in and whether `ADMIN_USERNAMES` or the user's database `role` grants admin status.

## Catalog and Markdown

### A filesystem book is missing

- Verify the folder is below `books/` and contains valid UTF-8 `book.json`.
- Required manifest fields: `slug`, `title_en`, `title_am`, `format`, and `languages`.
- For Markdown, verify files are in `am/` or `en/`, use numbered names such as `01-Title.md`, and have no duplicate chapter ID per language.
- Check app logs for a duplicate slug, malformed JSON, missing chapter file, or `BookValidationError`.

### A chapter language is unavailable

- The reader does not silently substitute another language.
- Verify the manifest's `languages` and actual chapter files/data for that language and ID. The API's `available_languages` or `LANGUAGE_UNAVAILABLE` response can help distinguish missing translations from a missing chapter.

### Markdown formatting is stripped

- Output is sanitized by `bleach`; unsupported HTML tags/attributes are intentionally removed.
- Use supported Markdown syntax and keep content on the `render_markdown()` path. Check the sanitizer allowlist in `app/services/markdown_renderer.py` before adding markup.

## Audio and background music

### Chapter audio reports not ready

- The reader only serves an existing hashed file in `AUDIO_CACHE_DIR` or `AUDIO_CACHE_DIR_EN`.
- Compare the expected content hash with the source text; editing text changes its hash and requires a matching audio file.
- No request-time TTS generation occurs, and no audio-generation GitHub workflow is checked in.

### Background music returns `503`

- Local mode: check that `audio/audio1.opus` exists.
- Remote mode: check B2 configuration and that `reader/background-music/audio1.opus` was uploaded using the repository's upload utility.

## PDF upload and jobs

### Presign request fails

- Confirm the user is authenticated and the database is healthy.
- Check file is non-empty, at most 25 MiB, has `.pdf` filename and `application/pdf` content type.
- Ordinary accounts are limited to one active job and two eligible jobs in a rolling 24-hour window. A conflict/quota response is expected when exceeded.
- Remote mode needs B2 configuration; local mode needs valid absolute local paths and `PDF_RUNTIME=local`.

### Browser upload fails after presigning

- Remote mode: verify bucket CORS allows `PUT` from the exact deployed origin, signed URL has not expired, and `Content-Type` is `application/pdf`.
- Local mode: ensure the application was started with `python local_dev.py`, the job belongs to the signed-in user, and the upload size matches the slot.

### Job remains queued or dispatch fails

- Remote mode: check `GITHUB_ACTIONS_TOKEN`, `GITHUB_REPO`, workflow filename/ref, and GitHub Actions permissions. Open the `Process Uploaded PDF` workflow run.
- Local mode: check that the app process can start the worker and that local Python dependencies are installed.
- Read `GET /api/jobs/<job_id>` events/status. The status page is not a replacement for inspecting worker logs.

### Worker reports missing file or OCR failure

- Verify the source object still exists. A retry requires that source file; successful processing removes it.
- Check job's source-language setting, worker dependency installation, Tesseract availability and `amh`/`eng` trained data.
- Verify the PDF can be opened and is within 250 pages (admins bypass this limit). A 25 MiB upload can still exceed the page limit.
- Check B2 connectivity, `NEON_DB`, Groq/Gemini quotas and keys, and GitHub Actions run timeout/logs.

### Job is cancelled but still shows cancelling

- `cancelling` is an intermediate state. The job becomes `cancelled` only when the dispatcher/worker confirms it stopped. Check the worker run/process and database connectivity before retrying.

### Retry is unavailable

- Only failed/cancelled jobs can be retried.
- The original source PDF must still exist, and the account must not already have an active job.

## Deployment and operational gaps

- Vercel logs are the web-process source; GitHub Actions logs are the remote worker source.
- There is no health-check endpoint or built-in monitoring/backup scheduler defined in this repository.
- If recovery is needed, use provider-supported database backups and storage versioning/retention. Test restoration separately; a successful app deploy is not proof that backups work.
