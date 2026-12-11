# Module reference

**Audience:** engineers joining the website codebase. The goal is to map responsibilities and boundaries, not restate every source file.

## Application lifecycle

### `app/__init__.py` — Flask application factory

- Creates the Flask app and reads runtime configuration.
- Constructs database, content, book, PDF job, storage, dispatcher, likes, TTS, and user services.
- Stores those services on the app object for route use.
- Registers a visitor ID cookie hook and cache policy for static assets.
- Registers `main`, `mobile`, and `mobile_uploads` blueprints.

### `api/index.py` — hosted WSGI adapter

Imports `create_app()` and exposes the resulting Flask object as `app` for the Python runtime configured by `vercel.json`.

## Route layer

### `app/routes.py`

Owns server-rendered pages and most APIs. Route groups include catalog/reader, auth, progress, likes, audio/background music, local storage upload, PDF job status/cancel/retry, database-backed book editor, and admin moderation.

Routes call services/repositories through `current_app`; DB-backed operations generally check database availability and session authorization before changing state.

### `app/mobile/routes.py`

Provides versioned read-only catalog and book-manifest JSON views. It reuses `BookService` visibility rules and gives manifests a revision hash and ETag.

### `app/mobile/uploads.py`

Provides the three-step PDF upload API: create upload slot, refresh a still-valid slot, and verify/start processing after upload. It verifies session ownership and calls the configured object storage and dispatcher.

## Service and repository layer

| Service | Purpose | Important behavior |
|---|---|---|
| `DatabaseService` | Connection lifecycle and schema | Chooses PostgreSQL or SQLite; initializes tables and marker-tracked compatibility upgrades. |
| `ContentService` | Flagship JSON content | Loads Amharic/English section JSON and resolves section IDs. |
| `BookService` | Common catalog/chapter facade | Discovers filesystem books, merges visible DB books, loads chapter content, renders/caches filesystem Markdown. |
| `DatabaseBookRepository` | Uploaded book storage | Validates book/chapter data, saves Markdown + sanitized HTML, recalculates totals, edits chapters, enforces status and access rules. |
| `UserService` | Users/enrollment/progress | Hashes/checks passwords, checks roles, enrolls users, tracks recency and completed chapters. |
| `LikesService` | Book/chapter likes | Maintains per-user likes and aggregate count rows. |
| `PdfJobRepository` | Upload jobs | Validates size/quota, stores status/events, handles retry/cancel/deletion metadata. |
| `B2StorageService` | Remote objects | Lazily loads S3 credentials; presigns uploads/downloads and manages objects. |
| `LocalFileStorage` | Local object adapter | Writes object keys below a fixed root and prevents path traversal. |
| `GitHubActionsDispatcher` | Remote worker dispatch | Calls GitHub `workflow_dispatch` and locates/cancels associated runs. |
| `LocalProcessDispatcher` | Local worker dispatch | Starts/stops `worker.run_job` child processes. |
| `TTSService` | Audio lookup | Hashes text and returns a pre-existing cached file; does not synthesize. |
| `render_markdown` | Safe Markdown rendering | Converts supported Markdown to HTML and sanitizes it with Bleach. |

## PDF worker layer

`worker/run_job.py` loads the app context and creates a processor. `worker/pdf_pipeline.py` coordinates the PDF extractor, job repository, database book repository, storage, and formatter interfaces. `worker/pdf_job_resume.py` handles resumable processing and stage/event reporting. Additional modules separate chapter contracts, accumulation, validation, prompt text, language detection, and Groq/Gemini provider clients.

The worker does not run in the Flask request body. Remote mode starts it through GitHub Actions; local mode starts a child process.

## Browser assets

- `main.js`: reader navigation, dynamic chapter loading, appearance/language, progress, likes, audio, and sharing.
- `platform.js`: site-wide language/theme, auth UI, likes, notifications, and catalog controls.
- `upload.js`: file validation, direct upload, job start, and cancel action.
- `job-status.js`: polling, stage/event rendering, retry/cancel UI.
- `editor.js` and `admin_books.js`: database-backed draft/admin interfaces.
- Templates are under `app/templates/`; styles and images are under `app/static/`.

## Change boundaries

- Add a new HTML page in the main blueprint and a Jinja template; keep business rules in services.
- Add/alter JSON contracts in the route module that owns the endpoint and update `docs/04-api/api-reference.md`.
- Add persistent columns/tables through the database initializer and update the data-model doc and DB tests.
- Keep all database-book visibility checks centralized through `BookAccessPolicy`/`BookService`.
- Keep remote/local storage differences behind the `ObjectStorage` interface.
