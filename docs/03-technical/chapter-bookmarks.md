# Chapter bookmarks

**Status:** implemented for the website reader and Flutter reader. Bookmarks are Pro-only and require an online account session. This feature saves a chapter, not a text selection or scroll offset.

## Behavior and boundaries

- A signed-in Pro reader can save or remove the current chapter from either reader.
- The website reader shows saved chapters with a bookmark marker in the book's chapter list. Flutter shows the same marker in its contents drawer.
- Pro readers can open `/bookmarks` to see saved chapters grouped by book, return to an available chapter, or remove its bookmark.
- The bookmarks page filters out books the account can no longer access. If a saved chapter was removed from a still-visible book, its entry remains removable and is labeled unavailable.
- Bookmark state belongs to the server account and is shared between the website and Flutter. Flutter does not write bookmarks to its offline chapter database.
- Standard account users see a locked bookmark action that opens the Pro comparison page. Anonymous website readers do not get a bookmark control.
- Bookmarks are separate from likes, chapter completion, and last-read position.
- A future passage highlight should use a separate record and an explicit text-anchor design; do not stretch this chapter-level table into passage annotations.

## Request and storage flow

```mermaid
sequenceDiagram
    actor Reader
    participant UI as Web or Flutter reader
    participant API as Flask engagement routes
    participant Access as Book and Pro services
    participant Store as BookmarkService / database

    Reader->>UI: Save current chapter
    UI->>API: PUT /api/books/{slug}/bookmarks/{chapter_id}
    API->>Access: Check session, book visibility, Pro entitlement, chapter
    Access-->>API: Authorized
    API->>Store: Insert (username, book_slug, chapter_id)
    Store-->>API: Saved (idempotent)
    API-->>UI: bookmarked: true
    UI-->>Reader: Update icon and chapter marker
```

The cross-book page uses the same account-owned rows and read API authorization boundary:

```mermaid
sequenceDiagram
    actor Reader
    participant Page as My Bookmarks page
    participant Catalog as BookService
    participant Store as BookmarkService / database
    participant API as Existing bookmark API

    Reader->>Page: Open /bookmarks
    Page->>Store: List this account's saved chapters
    Store-->>Page: Book slugs and chapter IDs, newest first
    Page->>Catalog: Resolve visible book and chapter labels
    Catalog-->>Page: Localized metadata
    Page-->>Reader: Grouped saved chapters with read/remove actions
    Reader->>API: DELETE saved chapter
    API-->>Reader: bookmarked: false
    Page-->>Reader: Remove the item from the list
```

Each API request performs authorization on the server. The visible or hidden state of a client control is presentation only.

## Data model and lifecycle

Migration `v15_user_bookmarks` creates `user_bookmarks` with these columns:

| Column | Meaning |
|---|---|
| `username` | Owning account; foreign key to `users`, cascading on account deletion. |
| `book_slug` | Catalog book identity. |
| `chapter_id` | Numbered chapter identity from the book manifest/catalog. |
| `created_at` | Time the bookmark was first saved. |

The composite primary key `(username, book_slug, chapter_id)` prevents duplicate bookmarks. An index supports a user's recently saved chapters. There is no foreign key to `books`: filesystem-backed books are valid catalog entries without a database `books` row. The API checks book visibility and chapter existence before adding a bookmark. Removal can clear a stale chapter ID after a chapter is removed from an existing book.

The application's existing database initialization applies migration v15 on startup. No manual SQL or data backfill is required. Deploy the code and let the normal database initialization run; the migration is idempotent and preserves existing tables and rows.

## API contract

See the [API reference](../04-api/api-reference.md) and [Flutter API contract](../08-flutter/backend-api-contract.md). The shared routes are:

| Operation | Route |
|---|---|
| List saved chapters across visible books for the Flutter bookmarks library | `GET /api/bookmarks?lang=<am|en>` |
| List this account's bookmarked chapter IDs for one book | `GET /api/books/<slug>/bookmarks` |
| Add a chapter bookmark | `PUT /api/books/<slug>/bookmarks/<chapter_id>` |
| Remove a chapter bookmark | `DELETE /api/books/<slug>/bookmarks/<chapter_id>` |

The list response is `{ "book_slug": "...", "chapter_ids": [1, 4] }`. Add and remove responses include `book_slug`, `chapter_id`, and `bookmarked`. Adding an existing bookmark and deleting a missing bookmark are safe to repeat.

The cross-book response is `{ "bookmarks": [...] }`. Each item contains `book_slug`, localized `book_title`, `chapter_id`, localized `chapter_label` and `chapter_title`, and `available`. `available` is language-specific. The server skips books no longer visible to the account and reports missing chapters or chapters without requested-language content as unavailable so they can still be removed.

| Status | Meaning |
|---|---|
| `401` | No signed-in account. |
| `403` | Account does not have the `bookmarks` feature entitlement. |
| `404` | Book is not visible or chapter does not exist. |
| `503` | Database unavailable. |

## Code ownership

- `app/services/bookmarks.py` owns SQL persistence for bookmark IDs.
- `app/web/engagement.py` owns HTTP validation, book visibility, and the server-side Pro check.
- `app/web/reader.py` supplies initial Pro and bookmark state to the website reader.
- `app/static/js/reader-bookmarks.js` updates the website reader control and chapter markers.
- `app/web/bookmarks.py` assembles the cross-book page from account bookmarks and visible book metadata; `app/templates/pro/bookmarks.html`, `app/static/css/bookmarks.css`, and `app/static/js/bookmarks.js` own its presentation and removal interaction.
- `app/web/bookmarks.py` also exposes `GET /api/bookmarks`; it resolves localized titles and book visibility for both the website and Flutter list.
- `BookmarkService.list_for_user` returns saved chapter identities in newest-first order; it does not decide book visibility or Pro access.
- `flutterApp/lib/core/books/bookmark_repository.dart` owns Flutter bookmark API calls; `flutterApp/lib/features/library/bookmarks_screen.dart` owns the mobile list and access states. `LibraryScreen` routes a selected bookmark into the existing reader.
- `flutterApp/lib/features/reader/reader_screen.dart` uses the same API and displays state in the top bar and contents drawer.
- `app/services/db/migrations.py` owns schema migration `v15_user_bookmarks`.

## Maintenance and verification

When changing this feature, keep the composite identity and API contract consistent across web and Flutter. Do not add a client-only fallback as the authoritative store. If a book's chapters are renumbered or removed, review the affected bookmark IDs; the table intentionally has no chapter foreign key because filesystem and database books share this feature.

Focused backend checks are in `tests/test_bookmarks.py`. They cover Pro access, authentication, chapter validation, idempotent saves, listing, removal, and the cross-book page. Reader controls should also be checked in both clients after changing their layout or session behavior.
