# Flutter-to-Flask API contract

**Audience:** mobile and backend developers. This guide documents the requests the checked-in Flutter code makes. Flask route behavior remains authoritative; see the broader [website API reference](../04-api/api-reference.md).

## Base URL and request conventions

- `API_BASE_URL` is an absolute HTTP(S) origin with no credentials, path (except `/`), query, or fragment.
- Relative API paths are resolved against that origin.
- JSON requests use `Accept: application/json`; JSON writes use `Content-Type: application/json`.
- Requests include the saved Flask `session` cookie only when scheme, host, and port match the configured origin. No bearer-token header is used.
- Typical request timeout is 30 seconds. Upload streaming has a 10-minute timeout. These are client timeouts, not server guarantees.
- Most error responses are JSON objects with an `error` field; the client maps HTTP failures into `ApiException`.
- `API_BASE_URL` must point at the Flask site, not a separate storage host or `/api` prefix.

## Routes used by the client

| Method and path | Auth/permission | How the app uses it |
|---|---|---|
| `POST /api/auth/register` | Public | JSON `{ "username": "...", "password": "..." }`; expects a session cookie in `Set-Cookie`. |
| `POST /api/auth/login` | Public | Same request shape; starts the signed website session. |
| `POST /api/auth/logout` | Optional session | Requests server logout, then always clears the local session cookie/username. |
| `GET /api/mobile/v1/stats?lang=<am\|en>` | Signed-in account | Returns completed-chapter count, estimated reading seconds, and each chapter's latest completion timestamp. |
| `POST /api/mobile/v1/stats/completions` | Signed-in account; book/chapter must be visible | Syncs `{ "book_slug", "chapter_id", "language", "completed_at" }`; completion time must be a timezone-aware ISO timestamp. |
| `GET /api/bookmarks?lang=<am\|en>` | Signed-in Pro account | Loads saved chapters across all currently visible books, with localized book and chapter titles. |
| `GET /api/mobile/v1/catalog?page=<n>&per_page=50&lang=<am\|en>` | Public catalog; signed-in viewer gets applicable private rows/state | Fetches pages until `has_more` is false. The server accepts `per_page` up to 50 and applies book visibility rules. |
| `GET /api/mobile/v1/books/<slug>/manifest` | Public if visible; owner/admin can access applicable private books | Returns book summary, revision, and chapter entries, with ETag/conditional response support. |
| `GET /api/books/<slug>/bookmarks` | Signed-in Pro account | Loads the account's bookmarked chapter IDs for the current book. A `403` means bookmarks are unavailable on the current plan. |
| `PUT /api/books/<slug>/bookmarks/<chapter_id>` | Signed-in Pro account | Saves the chapter bookmark. |
| `DELETE /api/books/<slug>/bookmarks/<chapter_id>` | Signed-in Pro account | Removes the chapter bookmark. |
| `GET /api/pro/capabilities` | Signed-in account | Returns server-verified Pro feature flags, including `features.reader_focus_tools`. |
| `GET <chapter.download_url>` | Public if the book/chapter is visible | Fetches chapter JSON. The current Flask manifest points to `/api/books/<slug>/chapters/<id>?lang=<language>`. Client sends `If-None-Match` when it has a cached ETag. |
| `GET /api/books/<slug>/assets/<filename>` | Public if visible; private-book access checked | Fetches protected book images. Remote mode can return a redirect to a short-lived storage URL. |
| `PUT /api/books/<slug>/chapters/<id>` | Signed in; owner of editable database book or admin | Sends `{ "title", "body_markdown", "language" }` from the local edit queue. Flask independently enforces edit permission. |
| `POST /api/uploads/presign` | Signed in; DB/storage available; backend limits apply | Requests a new PDF job and upload URL with filename, byte size, `application/pdf`, and `processing_mode`. Language is auto-detected on the worker (Amharic or English only). |
| `POST /api/uploads/<job_id>/presign` | Job owner or admin; job must still accept upload | Refreshes an expired upload URL. |
| `PUT <upload_url>` | URL capability; no permanent storage key | Sends PDF bytes directly to the URL returned by Flask. The URL may target object storage or the local-storage route. |
| `POST /api/uploads/<job_id>/start` | Job owner or admin | Tells Flask the upload finished; Flask verifies the object and dispatches processing. |
| `GET /api/jobs/<job_id>?include_events=false` | Job owner or admin | Reads remote processing state during synchronization. The UI may request event records after an event cursor. |
| `POST /api/jobs/<job_id>/cancel` | Job owner or admin | Requests cancellation of an eligible job. |
| `POST /api/jobs/<job_id>/retry` | Job owner or admin; backend state/quotas apply | Retries a failed/cancelled server job when allowed. |

For request validation, status codes, upload quotas, and additional backend-only routes, consult the [website API reference](../04-api/api-reference.md).

## Catalog and manifest data

The mobile catalog returns `api_version`, `books`, pagination fields, and `has_more`. Book summaries include titles/authors/descriptions, languages, status/source, audio flag, counts/stats, cover URLs, and `can_edit`. That permission field is for presenting controls; the backend still checks every write.

`GET /api/bookmarks?lang=<am|en>` returns `{ "bookmarks": [...] }`. Each item contains `book_slug`, localized `book_title`, `chapter_id`, localized `chapter_label` and `chapter_title`, and `available`. `available` means the chapter has content in the requested language. The server omits books the account cannot currently view. A saved chapter that is missing or has no content in the requested language remains in the response with `available: false`, so it can still be removed. The route requires the `bookmarks` Pro entitlement and returns `401` without a session, `403` without that feature, and `400` for unsupported language values.

`GET /api/pro/capabilities` requires a signed-in session and returns a `features` object with boolean feature access. Flutter reads it when the reader controls open (or when validating a stored Pro theme) and uses `features.reader_focus_tools` to enable page width, spacing, focus, premium themes, fonts, and text sizes. The route returns `401` without a session and `503` when the database is unavailable. Cached preferences do not grant access.

A book manifest returns `api_version`, a `revision`, the `book` summary, and `chapters`. Each chapter entry includes `id`, `language`, `title`, label, word count, estimated reading seconds, and a `download_url`. The app uses the supplied URL instead of reconstructing it, and stores the manifest with its ETag.

The stats endpoint returns `{ "api_version": 1, "completed_chapters": n, "estimated_reading_seconds": n, "activity": [{ "completed_at": "..." }] }`. Reading time is estimated from the selected language's current chapter word counts at 200 words per minute. Mobile completion uploads are queued locally while offline and retried while the app is active. The Stats tab uses account-wide server stats online and falls back to this device's saved completions and cached chapter estimates when the server cannot be reached. Offline totals may omit completions from other devices, and the local chart only includes retained completion dates. The app keeps a separate local completion history after upload so dates remain available offline; local completions made before this sync was added cannot be backfilled with accurate dates.

Chapter response content uses the website schema, including `body`; the Flutter cache stores that string as `body_markdown`. A request with an unchanged ETag can return `304 Not Modified`. The client can use `304` only when it already has a cached body/file; an empty cache plus `304` is treated as an error.

## Authentication and permission semantics

The client authenticates using the website session cookie. There is no `/api/mobile/v1/login`, OAuth, or bearer-token exchange. Public catalog/reading remains possible without an account, subject to normal book visibility. PDF uploads require an account. Chapter editing requires the same owner/admin permission enforced by the website editor API.

## Redirects and storage URLs

The API client handles book-asset redirects itself (up to five HTTP(S) redirects). It validates redirect URLs and attaches the session cookie only to the configured backend origin; redirected object-storage requests do not receive that cookie. Asset bytes stream to a temporary file and are renamed into the cache after transfer.

For uploads, the client sends bytes to the exact `upload_url` returned by Flask and does not construct a B2 URL. That URL is a time-limited capability; do not log it or treat it as a reusable credential. `putFile` includes `Content-Type: application/pdf`; it does not send backend storage keys.

## Routes intentionally not used by the Flutter app

The current client stores reading position locally and syncs new completed chapters through the mobile stats routes. Partial scroll position is not synchronized. The retired per-section narration route is not part of the current API contract.
