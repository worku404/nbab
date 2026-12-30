# Module reference

**Audience:** engineers joining the website codebase. The goal is to map responsibilities and boundaries, not restate every source file.

## Application lifecycle

### `app/__init__.py` — Flask application factory

- Creates the Flask app and reads runtime configuration.
- Constructs database, content, book, PDF job, storage, dispatcher, likes, and user services.
- Stores those services on the app object for route use.
- Registers a visitor ID cookie hook and cache policy for static assets.
- Registers `main`, `admin`, `mobile`, and `mobile_uploads` blueprints.

### `api/index.py` — hosted WSGI adapter

Imports `create_app()` and exposes the resulting Flask object as `app` for the Python runtime configured by `vercel.json`.

## Route layer

### `app/web/` (the `main` blueprint package)

Splits server-rendered pages and web APIs by feature while preserving all `main.*` endpoints:

- `__init__.py`: defines `bp`, `_get_ui_lang()`, and `inject_viewer_flags()`.
- `helpers.py`: shared book-card, cover-URL, and asset-cache helpers.
- `catalog.py`: `/`, `/books`, `/books/<slug>`, `/books/<slug>/enroll`.
- `assets.py`: `/books/<slug>/cover`, `/favicon.ico`, `/api/books/<slug>/assets/<filename>`.
- `reader.py`: `/books/<slug>/read` and book-scoped chapter JSON APIs.
- `background_music_routes.py`: reader background music URLs and local file delivery.
- `auth.py`: `/api/auth/register`, `/api/auth/login`, `/api/auth/logout`.
- `engagement.py`: book likes and reading progress endpoints.
- `engagement.py`: Pro-gated chapter bookmark API alongside book likes and progress.
- `uploads.py`: `/upload`, `/summarize`, `/api/local-storage/upload`, `/jobs/<job_id>`, `/api/jobs/*`.
- `editor.py`: `/books/<slug>/edit` and thin HTTP handlers delegating to `DraftEditorService`.

### `app/admin/` (the `admin` blueprint)

- `pages.py`: dashboard, moderation queue, and book-management pages.
- `books.py`: approve/reject public book submissions.
- `entitlements.py`: grant and revoke Pro access.
- `mobile.py`: mobile usage metrics and announcement management APIs.
- `templates/admin/` and `static/admin/`: admin pages and their dedicated CSS/JavaScript.

Routes call services/repositories through `current_app`; DB-backed operations generally check database availability and session authorization before changing state.

### `app/mobile/routes.py`

Provides mobile catalog, book-manifest, public app configuration, and install telemetry APIs. Administrator-only mobile usage and announcement controls live in `app/admin/mobile.py`.

### `app/mobile/uploads.py`

Provides the three-step PDF upload API: create upload slot, refresh a still-valid slot, and verify/start processing after upload. It verifies session ownership and calls the configured object storage and dispatcher.

## Service and repository layer

| Service | Purpose | Important behavior |
|---|---|---|
| `DatabaseService` (`app/services/db/`) | Connection lifecycle, schema, and migrations | `connection.py` manages PostgreSQL/SQLite; `schema.py` holds base DDL; `migrations.py` tracks idempotent upgrades (`v2`–`v12`). |
| `BookService` | Common catalog/chapter facade | Discovers filesystem books, merges visible DB books, loads chapter content, renders/caches filesystem Markdown. |
| `BookAccessPolicy` (`app/services/book_access.py`) | Book authorization & statuses | Centralized visibility/edit policy, `BookStatus`, and repository error hierarchy. |
| `DatabaseBookRepository` | Uploaded book storage | Validates book/chapter data, saves Markdown + sanitized HTML, recalculates totals, and handles moderation. |
| `DraftEditorService` (`app/services/draft_editor.py`) | Draft editing & cleanup | Coordinates metadata/chapter edits, cover optimization/rollback, review submission, and cascading deletion. |
| `UserService` | Users/enrollment/progress | Hashes/checks passwords, checks roles, enrolls users, tracks recency and completed chapters. |
| `LikesService` | Book likes | Maintains per-user book likes and aggregate count rows. |
| `BookmarkService` (`app/services/bookmarks.py`) | Chapter bookmarks | Stores and lists account-owned chapter IDs by book; does not make entitlement decisions. |
| `PdfJobRepository` | Upload jobs | Validates size/quota, stores status/events, handles retry/cancel/deletion metadata. |
| `B2StorageService` | Remote objects | Lazily loads S3 credentials; presigns uploads/downloads and manages objects. |
| `LocalFileStorage` | Local object adapter | Writes object keys below a fixed root and prevents path traversal. |
| `GitHubActionsDispatcher` | Remote worker dispatch | Calls GitHub `workflow_dispatch` and locates/cancels associated runs. |
| `LocalProcessDispatcher` | Local worker dispatch | Starts/stops `worker.run_job` child processes. |
| `render_markdown` | Safe Markdown rendering | Converts supported Markdown to HTML and sanitizes it with Bleach. |

## PDF worker layer

`worker/run_job.py` loads the app context and creates `PdfJobProcessor`. `worker/pdf_pipeline.py` holds job-level persistence/checkpoint helpers and delegates execution to `worker/pdf_job_resume.py`, which orchestrates the modular stage packages:

- `worker/stages/`: `events.py`, `s1_validate_download.py`, `s2_job_mode.py`, `s3_extract_pdf.py`, `s4_detect_toc.py`, `s5_prepare_chunks.py`, `s6_format_chunks.py`, `s7_translate_chapters.py`, `s8_persist_book.py`.
- `worker/prompts/`: `schemas.py`, `policies.py`, `summarization.py`, `builders.py`.
- `worker/providers/`: `key_pool.py` (shared `RoundRobinKeyPool` and `CooldownKeyPool`), `json_utils.py` (shared JSON fence stripping, parsing, and secret-safe log redaction), `gemini/` (`config.py`, `errors.py`, `key_pool.py`, `client.py`), and `groq/` (`config.py`, `errors.py`, `token_budget.py`, `client.py`).
- `worker/formatters/`: provider-neutral `formatter_protocol.py`, `formatter_factory.py`, `formatter_settings.py`, `formatter_errors.py`, and `segment_markers.py`.

The worker does not run in the Flask request body. Remote mode starts it through GitHub Actions; local mode starts a child process.

## Browser assets

- `main.js`: reader navigation, dynamic chapter loading, appearance/language, progress, audio, and sharing.
- `reader-bookmarks.js`: Pro bookmark state, current-chapter toggle, and saved markers in the chapter list.
- `platform.js`: site-wide language/theme, auth UI, likes, notifications, and catalog controls.
- `upload.js`: file validation, direct upload, job start, and cancel action.
- `job-status.js`: polling, stage/event rendering, retry/cancel UI.
- `editor.js`: database-backed book draft editing.
- `app/static/admin/js/`: dashboard, book management, and moderation interactions.
- Templates are under `app/templates/`; styles and images are under `app/static/`.

## Change boundaries

- Add a new HTML page in the main blueprint and a Jinja template; keep business rules in services.
- Add/alter JSON contracts in the route module that owns the endpoint and update `docs/04-api/api-reference.md`.
- Add persistent columns/tables through the database initializer and update the data-model doc and DB tests.
- Keep all database-book visibility checks centralized through `BookAccessPolicy`/`BookService`.
- Keep remote/local storage differences behind the `ObjectStorage` interface.
