# Local data and offline behavior

**Audience:** mobile developers and users who need to understand what remains on a device.

## Storage locations

`LocalDatabase.open()` creates `nebab_offline.db` in `getApplicationSupportDirectory()`. SQLite schema version is currently 5. Covers and inline images are stored as app-private files below `book_assets/<account-segment>/<book-slug>/`; queued PDFs are copied to `pending_pdfs/` in the same application-support area. `account-segment` is a URL-safe encoding of the account ID, and the database records use the username/account ID as part of their key.

The session cookie and username are stored separately with `flutter_secure_storage`. This does not encrypt the SQLite database or downloaded files.

## SQLite tables

| Table | Stored information | Key/scope |
|---|---|---|
| `books` | Catalog metadata, manifest JSON/ETag, server revision, downloaded flag and update time | `(account_id, slug)` |
| `chapters` | Chapter title, Markdown body, ETag and reading time | `(account_id, book_slug, chapter_id, language)` |
| `reading_progress` | Last chapter, scroll fraction, completed IDs and update time | `(account_id, book_slug, language)` |
| `pending_mutations` | Local chapter edit payload, base ETag, state and attempt metadata | Mutation ID; includes account/book/chapter/language |
| `chapter_versions` | Local snapshots captured before applying an edit over changed server content | Account/book/chapter/language |
| `pending_pdf_uploads` | Queue state, local source path, remote job ID, progress and error text | Upload ID; includes account ID |
| `downloaded_assets` | Remote asset URL, local path, ETag and byte count | Account/book/remote URL |
| `app_settings` | UI language and theme | Device-level setting key; not account keyed |

Database creation and incremental upgrades are handled in `lib/core/storage/local_database.dart`. Do not change schema fields without an upgrade path and tests for existing installations.

## What is cached

- Catalog pages are fetched 50 books at a time and saved locally.
- Book manifests are saved with a revision and ETag. Revalidation uses `If-None-Match`.
- A chapter is cached after a successful online fetch. Previously cached chapters can be read without a connection.
- The explicit book-download action fetches the manifest's listed chapters, both available cover variants, and unique supported inline image references. The book is marked downloaded after the download flow completes.
- Processed books from a completed PDF job are downloaded automatically, including chapter text, covers, and referenced images.
- Images are limited to supported same-book relative `/api/books/<slug>/assets/<filename>` URLs with safe image extensions. Arbitrary external Markdown URLs are not cached by this path.
- ETag validation avoids downloading unchanged chapter text/assets. Asset transfers stream to a `.part` file and replace the target only after a successful non-empty response.

An interrupted whole-book download can leave already-fetched chapters/assets cached, even if the final downloaded flag was not set. Network availability is needed to fetch uncached content.

## Reading progress is device-local

Reader position, scroll fraction, and completed chapters are written to the Flutter SQLite database. This client does not call the website's `/api/books/<slug>/progress` or `/api/books/<slug>/progress/complete` endpoints. The catalog may include server-side enrollment/progress summary fields for display, but that does not make the local reader progress a cross-device sync feature. Web and Flutter progress should not be assumed to match.

## Account scope, sign-out, and data lifetime

- Local records are selected by account ID, so one signed-in account does not normally open another account's cached rows in the UI.
- Signing out clears the stored session cookie/username and returns to the guest view. It deliberately does not delete that account's books, chapters, progress, pending state, or files. Signing back into the same account can use them again.
- Guest catalog/cache rows use the app's `guest` account identifier.
- This local account key is an application organization mechanism, not a substitute for device access controls or server authorization. A rooted/unlocked device or copied application data may expose local content.
- SQLite is not encrypted by an application-level SQLCipher implementation. Protect the device, avoid sharing app data/backups, and do not treat local storage as a secure vault. Clearing app data or uninstalling may remove cached content and queued PDFs.

## Local-first chapter edits and conflicts

An edit is first written to the local chapter row and a pending mutation with the chapter's base ETag. When the app synchronizes, it requests the current remote chapter using `If-None-Match`:

- A `304` indicates the server still matches the edit's base version, so the client sends the local edit.
- If the server returns a newer chapter/ETag, the client saves that remote copy to `chapter_versions`, then sends the local edit through the existing `PUT /api/books/<slug>/chapters/<id>` endpoint.
- The current client does not perform a three-way merge and does not send an `If-Match` precondition on the write. It preserves a server snapshot for recovery, then applies the local edit last. Review version history when concurrent changes are possible.
- Network/temporary server failures remain retryable. Other HTTP failures can mark a queued mutation failed and require user/developer attention.

This queue synchronizes while the app/library flow is active; it is not a durable platform background task. See [Backend/API contract](backend-api-contract.md) for route permissions.

## Offline limits

- No `API_BASE_URL` means no login, refresh, uncached chapter, upload, or edit sync.
- Only cached chapters and assets are available offline. A book manifest/catalog entry by itself does not mean all its content has been downloaded.
- Reading progress is local-only.
- PDF processing needs the backend, storage, and worker. The local queue retains the source PDF while it needs to upload, but transfer is not managed by Android WorkManager and may restart from byte zero after interruption.
- Per-chapter offline narration is not implemented. A bundled background-music asset is separate from book audio.
