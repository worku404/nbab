# Configuration reference

**Audience:** developers and operators. Configuration is read from process environment variables; the local launcher `local_dev.py` also reads `.env.local`. Never commit credentials or paste them into tickets/logs.

## Runtime selection

| Variable | Required when | Behavior |
|---|---|---|
| `PDF_RUNTIME` | Optional; defaults to `remote` | Must be `remote` or `local`. Selects object-storage and worker-dispatch adapters. |
| `LOCAL_DATABASE_PATH` | `PDF_RUNTIME=local` | Required absolute SQLite file path. |
| `LOCAL_STORAGE_ROOT` | `PDF_RUNTIME=local` | Required absolute root for PDF/object files; must not contain the SQLite database file. |
| `SECRET_KEY` | Required by local runtime; required operationally everywhere | Flask session signing key. If omitted in remote mode, code falls back to a development placeholder; do not rely on that in any deployed environment. |
| `SESSION_COOKIE_SECURE` | HTTPS deployments | Set exactly to `true` (case-insensitive) to add the Secure cookie flag. |
| `ADMIN_USERNAMES` | Optional | Comma-separated usernames treated as admins in addition to users with database role `admin`. |

The local app launcher requires `.env.local` and enforces `PDF_RUNTIME=local`. It does not silently choose local mode.

## Database

| Variable | Required when | Behavior |
|---|---|---|
| `NEON_DB` | Hosted PostgreSQL | Preferred connection string; takes precedence over `DATABASE_URL`. |
| `DATABASE_URL` | PostgreSQL when `NEON_DB` is absent | PostgreSQL/Neon connection string. |

If neither database URL is set, `DatabaseService` uses the configured SQLite path. The default path is `instance/likes.sqlite3`, or `/tmp/likes.sqlite3` when `VERCEL` is set. The Vercel fallback is ephemeral and is not appropriate for persistent production user data.

## Remote PDF uploads and assets

Remote runtime uses the B2 S3-compatible storage adapter. All five storage variables are required the first time a storage operation is requested:

| Variable | Meaning |
|---|---|
| `S3_BUCKET` | Bucket name |
| `S3_ENDPOINT_URL` | S3-compatible endpoint URL (`https://` or `http://`) |
| `S3_REGION` | S3 region value expected by the provider |
| `ACCESS_KEY_ID` | Storage access key ID |
| `SECRET_ACCESS_KEY` | Storage secret key |

The bucket must separately allow the site origin for browser direct uploads (CORS). The code contains a storage CORS adapter method, but the website does not automatically apply a bucket policy during startup.

Remote PDF jobs are dispatched to GitHub Actions. Configure:

| Variable | Required? | Behavior |
|---|---|---|
| `GITHUB_ACTIONS_TOKEN` | Yes for dispatch/cancel | Token authorized for the repository workflow actions used by the dispatcher. |
| `GITHUB_REPO` | Yes for dispatch/cancel | Repository in `owner/repo` format. |
| `GITHUB_PDF_WORKFLOW` | Optional | Workflow filename; defaults to `process-pdf.yml`. |
| `GITHUB_WORKFLOW_REF` | Optional | Git ref to run; defaults to `main`. |

The checked-in workflow is `.github/workflows/process-pdf.yml` and is manually dispatched with a `job_id` input.

## PDF worker and OCR

The current workflow passes these provider secrets to the worker:

- `GROQ_API_KEY` and optionally `GROQ_API1_KEY` through `GROQ_API10_KEY` for source-text formatting/key rotation.
- `GEMINI_API_KEY` and optionally `API1_KEY` through `API12_KEY` for Gemini operations/translation.
- `NEON_DB` and the five S3/B2 variables listed above.

The checked-in GitHub workflow also sets model and retry environment variables such as `GEMINI_MODEL`, `GEMINI_FALLBACK_MODEL`, `GROQ_MODEL`, `GROQ_TIMEOUT_SECONDS`, and `GROQ_MAX_RETRY_WINDOW_SECONDS`. The worker clients define defaults for several values; inspect `worker/formatters/gemini_client.py`, `worker/formatters/groq_client.py`, and `process-pdf.yml` before overriding them.

| Variable | Default / allowed values | Purpose |
|---|---|---|
| `PDF_OCR_LANG` | `amh+eng` | Tesseract language codes. Corresponding trained data must be installed. |
| `PDF_SCANNED_DOCUMENT_MODE` | `text_only`; or `preserve_visuals` | Handling for PDFs classified as predominantly scanned. |
| `PDF_SCANNED_PAGE_RATIO_THRESHOLD` | `0.60`; greater than 0 and at most 1 | Ratio threshold for scanned-document classification. |
| `PDF_FORCE_OCR` | Truthy values: `1`, `true`, `yes`, `on` | Forces OCR path selection. |

Use separate credentials for local development and production. Avoid logging complete provider request payloads; uploaded document content is user data.

## Audio utilities

`TTSService` only locates already-generated audio in `instance/audio_cache/` and `instance/audio_cache_en/`. It does not require an API key for serving cached audio. `generate_audio_gemini.py` is a separate manual utility that calls Gemini TTS and uses `ffmpeg` when available; it is not part of the web request path or a checked-in GitHub Actions workflow. Check its own imports/dependencies before running it.

## Secret handling checklist

- Use a random, stable `SECRET_KEY`; changing it invalidates existing signed sessions.
- Set `SESSION_COOKIE_SECURE=true` for HTTPS production.
- Keep `.env`, `.env.local`, and tokens out of Git. The repository ignores local env files.
- Rotate credentials if they have been exposed, and review provider logs/permissions.
- Do not use a local/test database URL for the hosted deployment.
