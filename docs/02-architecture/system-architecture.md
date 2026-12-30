# System architecture

**Audience:** developers and maintainers. This document describes the Flask website/backend. The separate native client is documented in the [Flutter architecture guide](../08-flutter/architecture.md), including its API, local storage, and upload boundaries.

## Runtime shape

The website is a Flask application created by `app.create_app()`. It renders HTML with Jinja templates and serves static CSS/JavaScript. JSON endpoints share the same Flask app and session cookie as the website.

```mermaid
flowchart TD
    Reader[Browser] --> Web[Flask application]
    Web --> Pages[Jinja templates and static assets]
    Web --> Catalog[Filesystem book manifests and chapter files]
    Web --> Services[Application services]
    Services --> Database[SQLite or PostgreSQL]
    Services --> Storage[Local filesystem or S3-compatible B2]
    Reader -->|Remote PDF PUT using a short-lived signed URL| Storage
    Web -->|Remote mode: dispatch job_id| Actions[GitHub Actions workflow]
    Web -->|Local mode: child process| Worker[Local PDF worker]
    Actions --> Worker
    Worker --> OCR[PyMuPDF and Tesseract]
    Worker --> Models[Groq and Gemini APIs]
    Worker --> Database
    Worker --> Storage
```

In remote mode, the web process handles request/response work and dispatches long-running PDF processing to GitHub Actions. In local mode, it starts a child process running `python -m worker.run_job`; it uses the explicitly configured local SQLite and filesystem storage paths.

## Main request flows

### Read a book

1. A page route obtains viewer state from the signed Flask session and checks whether the database is available.
2. `BookService` combines filesystem books with database-backed books visible to that viewer.
3. It loads the requested chapter from `data/sections*.json`, a Markdown file, or `book_chapters`.
4. Markdown is rendered and sanitized by `markdown_renderer.py`; the template supplies the shared reader UI.
5. The client fetches chapter JSON when navigating between chapters without a full page reload. Likes and progress are separate authenticated requests.

### Upload and process a PDF

1. The browser validates the PDF and asks Flask for an upload slot.
2. `PdfJobRepository` checks the request limits and writes a job record.
3. The browser uploads bytes directly to B2 in remote mode (or to the local upload route in local mode), then asks Flask to start the job.
4. The dispatcher starts GitHub Actions or a local worker process.
5. The worker extracts text and layout, uses OCR when required, structures chapters, and translates English source content to Amharic where applicable.
6. The worker stores the book and chapters in the database, uploads assets to object storage, and updates the job record/event history.
7. The owner can preview and edit the private draft; an administrator controls public approval.

For exact state transitions and provider configuration, see [PDF processing](../03-technical/pdf-processing.md).

## Module map

| Module | Responsibility |
|---|---|
| `api/index.py` | Exposes `create_app()` as the WSGI application used by Vercel. |
| `app/__init__.py` | Application factory, runtime selection, service construction, request hooks, blueprint registration, and session/static configuration. |
| `app/web/` | Feature-scoped Flask `main` blueprint modules (`catalog`, `assets`, `reader`, `auth`, `engagement`, `uploads`, `editor`, `admin`, `helpers`). |
| `app/mobile/routes.py` | Versioned JSON catalog and book-manifest endpoints. |
| `app/mobile/uploads.py` | PDF upload presigning, URL refresh, and job start endpoints. |
| `app/request_context.py` | Resolves database availability, current username, and admin status for requests. |
| `app/services/books.py` | Discovers filesystem books and resolves chapters from filesystem or database sources. |
| `app/services/book_access.py` | Book lifecycle statuses, repository errors, and centralized `BookAccessPolicy`. |
| `app/services/book_repository.py` | Database-backed book/chapter persistence, totals recalculation, and moderation. |
| `app/services/draft_editor.py` | Draft editing, cover optimization/rollback, review submission, and cascading book deletion. |
| `app/services/content.py` | Reads the flagship JSON section files. |
| `app/services/db/` | SQLite/PostgreSQL connection handling (`connection.py`), base DDL (`schema.py`), and marker-tracked migrations (`migrations.py`). |
| `app/services/user.py`, `likes.py` | Password verification, enrollment/progress and like state. |
| `app/services/pdf_jobs.py` | PDF job persistence, limits, status transitions, and events. |
| `app/services/storage.py`, `local_storage.py` | B2/S3 and local filesystem object storage adapters. |
| `app/services/dispatcher.py` | GitHub Actions or local-process job dispatch and cancellation. |
| `app/services/markdown_renderer.py` | Markdown features plus Bleach HTML sanitization. |
| `worker/` | PDF worker entry point (`run_job.py`), pipeline orchestrators (`pdf_pipeline.py`, `pdf_job_resume.py`), `stages/` (`s1`–`s8` + `events.py`), `prompts/` (`schemas`, `policies`, `summarization`, `builders`), `formatters/` (provider-neutral protocol, factory, settings, errors, segment markers), and `providers/` (shared key pools & JSON utilities, plus `gemini/` and `groq/` provider packages). |
| `app/templates/`, `app/static/` | Server-rendered UI and browser-side behavior. |

## Catalog and persistence boundaries

There are two book sources:

1. **Filesystem books:** `books/<folder>/book.json` determines slug, metadata, format, and language paths. Markdown chapters are discovered from numbered files under `am/` and/or `en/`. The flagship JSON book points to `data/sections.json` and `data/sections_en.json`.
2. **Database books:** PDF jobs and the editing workflow create records in `books` and `book_chapters`. Visibility and edit permissions are enforced by `BookAccessPolicy`.

User state (enrollment, progress, and likes) is stored in the database, not in the filesystem manifest. Object storage contains uploaded PDFs and generated assets; the database stores their keys and relationships.

## Cross-cutting behavior

- **Authentication:** Flask session cookie; browser APIs use same-origin cookie credentials. There is no bearer-token API auth layer in the documented routes.
- **Authorization:** Public database books can be viewed by anyone; non-public database books are visible to the owner and admins. Owners and admins can edit their database-backed books; admins moderate.
- **Database availability:** many pages continue to serve catalog content without database state, while authenticated features and job operations return an error or are unavailable.
- **Runtime selection:** `PDF_RUNTIME=remote` is the default; `PDF_RUNTIME=local` requires `LOCAL_DATABASE_PATH` and `LOCAL_STORAGE_ROOT`.
- **Caching:** static assets, chapter APIs, book manifests, and audio use different cache headers. Chapter/manifest APIs expose ETags; do not treat private responses as shared public cache objects.

## Design constraints for changes

- Keep filesystem books and uploaded database books compatible with `BookService`'s common book/chapter shape.
- Keep reader/editor HTML out of raw unsanitized content. Markdown must continue through `render_markdown()`.
- Use `BookAccessPolicy` for database book access decisions rather than duplicating owner/admin checks.
- Store provider and storage configuration in environment variables; do not put credentials in source or documentation.
- Update API and schema docs when routes, session behavior, migration logic, or job states change.
