# HTTP API reference

**Audience:** web and mobile-client integrators. The endpoints below are registered by the Flask website and form the server contract used by the Flutter client. For the request-to-client mapping, cookie scoping, upload state machine, and offline behavior, see the [Flutter API contract](../08-flutter/backend-api-contract.md).

## Conventions

- Unless noted, endpoints are same-origin and return JSON for `/api/...` routes.
- Authentication is the Flask signed session cookie. Send the cookie established by login/register; this code does not define bearer-token authentication.
- JSON requests should use `Content-Type: application/json`.
- The UI language is selected by `?lang=en|am`, the `lang` cookie, or defaults to Amharic. Some APIs have their own language query parameter.
- A database outage commonly yields `503`; it can disable authentication, progress, likes, uploads, and editing while static catalog reading remains available.
- Error JSON commonly contains an `error` string; some routes also include a machine-readable `code` or additional fields. Status codes vary by operation as summarized below.

## Authentication and account state

| Method and path | Auth | Purpose / request | Success |
|---|---|---|---|
| `POST /api/auth/register` | Public | JSON: `{ "username": "...", "password": "..." }` | `200`, username and message; session established |
| `POST /api/auth/login` | Public | Same JSON fields | `200`, username and message; session established |
| `POST /api/auth/logout` | Optional session | Clears `username` from session | `200` |

Missing input returns `400`; login with a bad password returns `401`; unknown username returns `404`; an existing username on registration returns `400`; database unavailability returns `503`.

## Catalog and reader

| Method and path | Auth | Purpose / response |
|---|---|---|
| `GET /` | Public | Home page; recent and recommended books when account/database data is available. |
| `GET /books?page=<n>` | Public | Paginated bookshelf catalog, 12 books per page; preserves existing book links and reader visibility rules. |
| `GET /books/<slug>` | Public if visible | Book overview. Non-public database books are only visible to their owner/admin. |
| `POST /books/<slug>/enroll` | Optional session | Enrolls signed-in user if available and redirects to the reader. Guests can still read public books without saved enrollment. |
| `GET /books/<slug>/read?chapter=<id>&lang=<am\|en>` | Public if visible | Reader page; chapter selection uses `chapter` only. |
| `GET /books/<slug>/cover?size=display\|thumb` | Public if visible | Book cover; private book access is checked before serving/redirecting. |
| `GET /api/books/<slug>/chapters/<chapter_id>?lang=<am\|en>` | Public if visible | Chapter JSON: `id`, `book_slug`, `label`, `title`, `body`, optional `body_html`, `format`, `language`, `exact_language`, `available_languages`, `reading_seconds`. Supports ETag/conditional requests. |
| `GET /api/books/<slug>/assets/<filename>` | Public if visible | Protected uploaded-book image/asset route. |

If a requested chapter or language is missing, chapter APIs return `404`; `/api/books/...` may include `LANGUAGE_UNAVAILABLE` or `CHAPTER_NOT_FOUND`.

### Personal library

The website's `/books` page presents two rows inside one continuous bookcase and offers five shelf designs in Edit mode. Guests store shelf assignments in the current browser; signed-in users save them to their account. All users can move books between the two rows by drag-and-drop. Changing the design is Pro-only. Existing layouts that contain legacy extra shelves are displayed in the first row, preserving their books and relative order.

| Method and path | Auth | Purpose / request | Success |
|---|---|---|---|
| `POST /api/library/design` | Required + Pro | JSON: `{ "design_id": "walnut" }`; allowed IDs: `walnut`, `botanical`, `ivory`, `nocturne`, `candlelight`. | `{ "design_id": "walnut" }` |
| `POST /api/library/move` | Required | JSON: `{ "book_slugs": ["book-slug"], "shelf_id": 1 }`; shelf IDs are `1` and `2` for all users. | Moved count, target shelf, and the fixed shelf list. |

Both endpoints enforce account ownership and the applicable entitlement server-side. Invalid input returns `400`, missing sign-in returns `401`, non-Pro design changes return `403`, and database unavailability returns `503`.

## Likes and progress

| Method and path | Auth | Purpose / request | Success |
|---|---|---|---|
| `POST /api/books/<slug>/like` | Required | Toggle current user's book like | `{ "likes": <count>, "liked": <bool> }` |
| `GET /api/books/<slug>/progress` | Required | Get completed chapter IDs for a book | `completed_chapters` and `book_slug` |
| `POST /api/books/<slug>/progress/complete` | Required | JSON: `{ "chapter_id": 3 }` marks a chapter complete | Updated completed IDs and `book_slug` |

Likes require a signed-in user and an available database (`401`/`503` otherwise). Progress APIs also require authentication. The reader marks a chapter complete when the signed-in reader scrolls past the end of that chapter's content.

## Pro chapter bookmarks

All bookmark routes require a signed-in account and the `bookmarks` feature entitlement. The server validates the book and chapter and enforces the entitlement on every request; hiding the reader control is not an authorization check.

| Method and path | Purpose | Success response |
|---|---|---|
| `GET /api/bookmarks?lang=<am\|en>` | List saved chapters across books visible to the account, with localized titles. | `{ "bookmarks": [{ "book_slug", "book_title", "chapter_id", "chapter_label", "chapter_title", "available" }] }` |
| `GET /api/books/<slug>/bookmarks` | List the account's bookmarked chapters in one book. | `{ "book_slug": "...", "chapter_ids": [1, 4] }` |
| `PUT /api/books/<slug>/bookmarks/<chapter_id>` | Save a chapter; repeating the request is safe. | `{ "book_slug": "...", "chapter_id": 4, "bookmarked": true }` |
| `DELETE /api/books/<slug>/bookmarks/<chapter_id>` | Remove a saved chapter. | `{ "book_slug": "...", "chapter_id": 4, "bookmarked": false }` |

For the cross-book list, `available` means the chapter has content in the requested language. Errors: `401` sign-in required, `403` Pro bookmark entitlement required, `404` book unavailable (or chapter unavailable for `PUT`), and `503` database unavailable. The cross-book list also returns `400` for a language other than `am` or `en`. Flutter uses this same contract. See [Chapter bookmarks](../03-technical/chapter-bookmarks.md) for persistence, reader behavior, and maintenance details.

## Pro capabilities

| Method and path | Auth | Purpose / response |
|---|---|---|
| `GET /api/pro/capabilities` | Signed-in account | Returns server-resolved reader personalization access, including `{ "features": { "reader_focus_tools": true } }`. Returns `401` without a session and `503` when the database is unavailable. |

Flutter uses this response to enable Pro-only reader width, line spacing, and focus controls. The values themselves are stored locally on the device and are not sent to this endpoint. See [Focused reading tools](../03-technical/focused-reading-tools.md) for preference keys and access flow.

## Background music

| Method and path | Auth | Purpose / response |
|---|---|---|
| `GET /api/reader/background-music` | Public | Returns a playback URL. Remote mode returns a short-lived signed object URL; local mode returns the local file route. Missing/unconfigured audio returns `503`. |
| `GET /api/reader/background-music/file` | Local runtime only | Streams the configured local `audio/audio1.opus` file with range support. Not available in remote mode. |

## Mobile JSON API

The versioned mobile endpoints return JSON but use the same optional signed Flask session cookie and book visibility rules as the website. The Flutter client does not use bearer tokens. See the detailed [Flutter API contract](../08-flutter/backend-api-contract.md) for its exact calls and caching behavior.

### `GET /api/mobile/v1/catalog?page=1&per_page=20`

`page` must be positive. `per_page` must be between 1 and 50. Response fields: `api_version`, `books`, `page`, `per_page`, `total_books`, `has_more`. Each book summary includes localized metadata, languages, status/source, audio flag, stats, cover URLs, and `can_edit` for the current viewer.

### `GET /api/mobile/v1/books/<slug>/manifest`

Returns `api_version`, a `revision` SHA-256, book summary, and chapter entries per available language. Entries include chapter ID, language, title, label, word count, reading time, and a chapter download URL. The response uses ETag/conditional validation.

### Mobile configuration, announcements, and usage telemetry

| Method and path | Auth | Purpose / request |
|---|---|---|
| `GET /api/mobile/v1/app-config` | Public | Returns active mobile announcement config (DB `site_settings` or environment fallback). |
| `POST /api/mobile/v1/telemetry/launch` | Public | JSON `{ "installation_id": "<UUID v4>" }`; hashes the ID with SHA-256 and increments launch metrics in `mobile_install_usage`. Returns `202`. |
| `GET /api/mobile/v1/admin/usage` | Admin only | Returns `tracked_installations`, `active_installations_24h`, `active_installations_7d`, `active_installations_30d`, and `app_opens`. |
| `GET / PUT / DELETE /api/mobile/v1/admin/announcement` | Admin only | Read, publish/update, or clear the mobile announcement stored in `site_settings`. |
| `GET /api/admin/pro-users` | Admin only | Lists users with the manually granted Pro entitlement. |
| `POST /api/admin/pro-users` | Admin only | JSON with `username` and `action` (`grant` or `revoke`); grants or removes Pro for an existing account. |

## PDF upload and jobs

PDF processing requires a signed-in account and an available database.

| Method and path | Purpose / request | Success and common errors |
|---|---|---|
| `GET /upload` | Standard PDF upload page and the user's recent jobs | HTML page |
| `GET /summarize` | Per-chapter book summarization upload page (shares `upload.html` with `processing_mode=summarize`) | HTML page |
| `POST /api/uploads/presign` | JSON: `filename`, `content_type` (`application/pdf`), `file_size_bytes`, optional `sha256`, optional `processing_mode` (`standard`, `summarize`). Language is detected automatically (Amharic or English only). | `200`: `job_id`, `upload_url`, `pdf_b2_key`, `max_size_bytes` and `max_pages` (`null` for Pro users and admins), `upload_destination`. `400` validation, `401` unauthenticated, `409` active job, `429` daily limit, `503` storage/DB issue. |
| `POST /api/uploads/<job_id>/presign` | Refreshes upload URL while job is `uploading`; owner/admin only. | `200` with new URL; `404` hidden/not found; `409` wrong state. |
| `POST /api/uploads/<job_id>/start` | JSON may include `filename`; verifies the object exists, queues the job, dispatches worker. | `202`: job ID, queued state, status URL; `400` missing uploaded object; `502`/`503` dispatch failure. |
| `PUT /api/local-storage/upload?object_key=<key>` | Local mode only; raw bytes with `Content-Type: application/pdf`. Requires the object's owning job, exact content length, and session auth. | `204` when saved. |
| `GET /jobs/<job_id>` | Job status page; owner/admin only. | HTML page |
| `GET /api/jobs/<job_id>?after_event_id=0&include_events=true` | Job status and up to 500 events after the given event ID. Set `include_events=false` to omit event history. | `200` for owner/admin; `401` unauthenticated; `404` not found/hidden; `503` database unavailable. |
| `POST /api/jobs/<job_id>/cancel` | Request cancellation of an active job. | `202` accepted; `409` terminal/wrong status; `503` if stopping cannot be confirmed. |
| `POST /api/jobs/<job_id>/retry` | Retry a failed/cancelled job if source file remains and limits allow. | `202` queued; `400` missing source; `409` current state/active job; `502`/`503` dispatch failure. |
| `GET /api/jobs/notifications` | Current user's recent jobs and active-job flag; response is `no-store`. | `200`; `401` or `503` otherwise. |

Ordinary users have a 25 MiB file limit, 250-page worker limit, one non-stale active job, and two non-failed jobs in 24 hours. Pro users have unlimited file size, pages, and daily uploads but retain the one-active-job safeguard. Administrators bypass all four limits. Pro is manually managed by administrators; no billing integration is included. A signed upload URL expires; request a refreshed URL while the job remains in `uploading`.

## Draft editing and moderation

All mutation endpoints below require a session and database. A user can edit only a database-backed book they own; admins can edit any database-backed book. `401` means no session; `403` means authenticated but not authorized; a hidden/missing book may return `404`.

| Method and path | Request | Purpose |
|---|---|---|
| `GET /books/<slug>/edit?lang=<lang>&chapter=<id>` | Query parameters optional | Owner/admin draft editor page. |
| `PATCH /api/books/<slug>/metadata` | JSON fields from `title_en`, `title_am`, `author_en`, `author_am`, `description_en`, `description_am` | Update editable metadata; titles cannot be empty. |
| `PUT /api/books/<slug>/chapters/<chapter_id>` | JSON with `title`, `body_markdown`, optional `language` | Replace chapter content; if `body_markdown` is omitted, updates title only. |
| `POST /api/books/<slug>/cover` | Multipart form field `cover`; PNG/JPEG/WebP, max 5 MiB | Optimize and replace the cover. |
| `DELETE /api/books/<slug>/chapters/<chapter_id>` | No body | Delete chapter ID (the repository removes all language variants for that ID). |
| `POST /api/books/<slug>/submit-review` | No body | Set status to `pending_approval`; public books remain public. |
| `DELETE /api/books/<slug>` | No body | Delete the editable database book and clean up associated objects/jobs. |
| `GET /admin/moderation` | Admin only | Pending review queue page. |
| `GET /admin/books` | Admin only | Database book management page. |
| `POST /api/admin/books/<slug>/moderate` | JSON `{ "action": "approve" }` or `{ "action": "reject", "reason": "..." }` | Admin changes status to `public` or `rejected`; rejection reason is required. |

## Common HTTP statuses

| Status | Typical meaning in this application |
|---|---|
| `400` | Invalid JSON/input, invalid language/file metadata, or invalid state payload. |
| `401` | Authentication required. |
| `403` | Authenticated user is not allowed to perform the operation. |
| `404` | Resource is missing or intentionally hidden by access checks. |
| `409` | State conflict, active job, or action not allowed from the current job state. |
| `413` | Cover or request size limit exceeded. |
| `429` | PDF daily upload quota exceeded. |
| `502` | External worker dispatch failed. |
| `503` | Database, storage, or a required background service is unavailable. |

For behavior not listed here, the route implementations in `app/web/` (`catalog.py`, `assets.py`, `reader.py`, `auth.py`, `engagement.py`, `uploads.py`, `editor.py`), `app/admin/`, `app/mobile/routes.py`, and `app/mobile/uploads.py` are authoritative.
