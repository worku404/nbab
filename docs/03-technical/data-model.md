# Data model

**Audience:** developers and operators. This reference is based on `app/services/db/` (`connection.py`, `schema.py`, `migrations.py`), `book_access.py`, `book_repository.py`, `draft_editor.py`, `user.py`, `likes.py`, and `pdf_jobs.py`.

## Database selection and lifecycle

`DatabaseService` selects PostgreSQL if `NEON_DB` or `DATABASE_URL` is configured; `NEON_DB` takes precedence in `create_app()`. Otherwise it uses SQLite at the configured `DATABASE_PATH` (normally `instance/likes.sqlite3`, with `/tmp/likes.sqlite3` as the Vercel fallback). The explicit local PDF runtime uses `LOCAL_DATABASE_PATH`.

On first connection in a process, the service creates missing tables and applies idempotent, marker-tracked schema upgrades in `schema_migrations`. This is application startup initialization, not an independently versioned migration package. Back up a production database before deploying a schema change.

## Entity overview

```mermaid
erDiagram
    USERS ||--o{ BOOK_ENROLLMENTS : enrolls
    USERS ||--o{ CHAPTER_PROGRESS : completes
    USERS ||--o{ USER_BOOK_LIKES : likes
    USERS ||--o{ USER_CHAPTER_LIKES : likes
    USERS ||--o{ USER_BOOKMARKS : bookmarks
    USERS ||--o{ BOOKS : owns
    BOOKS ||--o{ BOOK_CHAPTERS : contains
    USERS ||--o{ PDF_JOBS : submits
    USERS ||--o{ USER_ENTITLEMENTS : receives
    PDF_JOBS ||--o{ PDF_JOB_EVENTS : records
```

The diagram shows the principal foreign-key relationships. A book slug is also used as the logical scope for enrollment, progress, and likes. Filesystem books have no `books` database row.

## Tables

| Table | Purpose / important columns | Identity |
|---|---|---|
| `users` | `username`, Werkzeug password hash in `password`, and `role` (`user` by default; `admin` is supported). | `username` unique |
| `books` | Uploaded-book metadata, owner, `cover_key`, JSON language list, moderation status, aggregate chapter/word/time totals, timestamps. | `slug` |
| `book_chapters` | Per-language chapter title, source Markdown, sanitized HTML, word count, read time, optional review note. | `(book_slug, chapter_id, language)` after migration `v7_bilingual_book_chapters` |
| `book_enrollments` | Per-user book enrollment, `last_chapter_id`, `last_read_at`. | `(username, book_slug)` |
| `chapter_progress` | Per-user completed state and update time. | `(username, book_slug, chapter_id)` |
| `book_likes` | Aggregate like count per book slug. | `book_slug` |
| `user_book_likes` | Which users like which books. | `(username, book_slug)` |
| `chapter_likes` | Aggregate like count per `(book_slug, chapter_id)`. | `(book_slug, chapter_id)` |
| `user_chapter_likes` | Which users like which chapters. | `(username, book_slug, chapter_id)` |
| `user_bookmarks` | Pro readers' saved chapters, scoped by account and book. | `(username, book_slug, chapter_id)` |
| `pdf_jobs` | Upload owner/key/hash/size, `source_language` (`auto`, `en`, `am`), `processing_mode` (`standard`, `summarize`), status/progress, output book slug, error details, deletion marker and timestamps. | `job_id` |
| `pdf_job_events` | Append-only job history with event type, stage, message, JSON details, and timestamp. | `event_id` |
| `mobile_install_usage` | Hashed installation ID (`SHA-256`), `first_seen`, `last_seen`, and `launch_count` for release mobile launch metrics (migration `v10_mobile_install_usage`). | `installation_hash` |
| `site_settings` | Key/value settings managed by administrators, including mobile announcement fields (migration `v11_admin_site_settings`). | `setting_key` |
| `user_entitlements` | Named user plans/features with grantor and timestamp; `pro` grants the Pro feature bundle (migration `v13_user_entitlements`). | `(username, entitlement_code)` |
| `schema_migrations` | Names of one-time data/schema upgrades applied by `app/services/db/migrations.py` (`v2` through `v15`). | `name` |

Migration `v2_multibook_backfill` copies retained legacy likes and progress into the multi-book tables when those source tables exist. Migration `v14_remove_legacy_progress_tables` then drops `section_likes`, `user_likes`, `visitor_likes`, and `user_progress`. New databases do not create these tables.

## Relationships and lifecycle

- A user owns uploaded books. Deleting a user cascades through some account-owned records as declared by foreign keys; deployments should verify the desired retention policy before deleting accounts.
- A book's chapters are deleted with the book through the chapter foreign key (and the repository explicitly removes associated enrollment, progress, and likes).
- `user_bookmarks` has an account foreign key with `ON DELETE CASCADE`. It has no book foreign key because filesystem books do not have a `books` database row; APIs validate book and chapter availability before writes.
- A `pdf_jobs` row is associated with its owner and can reference the output `book_slug`. Book deletion tombstones matching job history and cleans storage; a job is not itself the book content.
- `pdf_job_events` are ordered by incrementing event ID and are read incrementally by the status API.
- `book_chapters` supports multiple language variants for a chapter after the v7 migration. A chapter's `review_note` marks content that needs human review.

## Book status and access

Database book statuses are `draft`, `private`, `pending_approval`, `public`, and `rejected`.

- Public books are visible to all viewers.
- Non-public database books are visible to their owner and an administrator.
- Owners and administrators can edit/delete their database-backed books; only administrators can moderate.
- Filesystem books are always viewable and are not editable through the database draft editor.

`ADMIN_USERNAMES` may identify admins by username; the `users.role` column is also checked.

## PDF job status

Known statuses in `JobStatus` are:

`uploading` → `queued` → `extracting` → `formatting` → `completed`

Active jobs may move through `cancelling` to `cancelled`. Errors transition a job to `failed`. Failed or cancelled jobs can be retried if the source PDF still exists and the job passes current account limits. A retry reuses the job ID and saved worker artifacts/checkpoint when available.

Per-user ordinary upload policy in `PdfJobRepository`:

- Maximum file size: 25 MiB for ordinary users; unlimited for Pro users and administrators.
- One non-stale active job at a time for ordinary and Pro users.
- Two non-failed, non-deleted jobs per rolling 24-hour window for ordinary users; Pro users and administrators have no daily upload limit.
- Administrators bypass the file-size, page-count, active-job, and daily limits.
- Worker page limit: 250 for ordinary users; unlimited for Pro users and administrators. The limit is checked after the PDF is opened.
- Processing modes (`ProcessingMode`): `standard` (verbatim cleanup/structuring) and `summarize` (per-chapter condensation with on-demand GitHub callouts).

Pro access is granted or revoked manually from the admin dashboard; subscription billing is not included. `user_entitlements` also supports future feature-specific grants.

## Storage keys

In remote mode, object keys include:

- `uploads/<username>/<uuid>.pdf` — temporary source PDF.
- `books/<slug>/...` — cover and extracted image assets.
- `pdf-jobs/<job-id>/...` — resumable artifacts/checkpoints.
- `reader/background-music/audio1.opus` — optional reader soundtrack.

Local mode stores keys below `LOCAL_STORAGE_ROOT`. The database stores object keys, not file bytes.

## Integrity and migration notes

- Passwords are hashed; raw passwords are not stored.
- Likes have both per-user rows and denormalized aggregate counters. Write paths update both.
- `books.languages_json` is normalized by the repository. Chapter identity includes language after the schema upgrade.
- The initializer is intended to be idempotent, but schema changes still require tests against both SQLite and PostgreSQL behavior.
- Do not manually change only aggregate counters or book totals; repository operations recalculate/update them.
