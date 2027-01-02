# Version 2 roadmap and implementation status

This document tracks the Version 2 platform roadmap and Pro feature status for administrators and developers. Status below is verified against the current repository source; it is a status snapshot, not a promise of launch dates.

## Summary status

### Platform foundation

| Roadmap area | Current status |
|---|---|
| Bilingual database chapter schema | **Implemented**: migration `v7_bilingual_book_chapters` includes language in the chapter primary key `(book_slug, chapter_id, language)`. |
| Scheduled translation of existing English database books | **Not implemented** as a scheduled job. The PDF upload worker has an English-source Amharic translation path during PDF job processing, not a backfill for existing books. |
| Book narration | **Not implemented**. The legacy cached section narration route and reader controls were removed; background music remains a separate reader feature. |

### Pro features

| Feature | Current status | Scope / notes |
|---|---|---|
| Pro entitlements & admin management | **Implemented** | `user_entitlements` table, `ProService`, `/admin/pro-users`, `/api/admin/pro-users`, and `/admin/users` status/counts. |
| Plan-based PDF upload limits | **Implemented** | Standard: 2 uploads per rolling 24 hours, 25 MiB, and 250 pages. Pro: 10 uploads per rolling 24 hours, 50 MiB, and 400 pages. Administrators bypass all upload limits. |
| Pro comparison page (`/pro`) & checkout placeholder (`/pro/checkout`) | **Implemented** | Bilingual comparison page with Standard (`$0`) vs. Pro (`Coming soon`), feature directory, and empty checkout placeholder. Flutter redirects to `/pro` (Option A). |
| Chapter bookmarks | **Implemented** | Pro-only, synced across web and Flutter via `user_bookmarks` (`v15_user_bookmarks`). Chapter-level only (not passage highlights or scroll offsets). |
| Focused reading tools (`reader_focus_tools`) | **Implemented** | Pro themes (`Aurora`, `Ember`, `Camellia`, `Midnight`), `Sans-serif` typeface, discrete text sizes, and distraction-free Focus mode with icon-only exit button. Preferences are stored locally per device (not synced). |
| Passage highlights, notes, and finding marked content | **Not implemented** | Needs a separate passage-anchor data model and API; do not reuse chapter-level `user_bookmarks`. |
| English and Amharic book narration | **Not implemented** | Needs a dedicated audio-generation worker, job state, object storage keys, and cost estimation before catalog-wide generation. |
| Better audio controls (speed, sleep timer, queue, resume) | **Not implemented** | Build together with book narration, not as a separate audio system. |
| Cross-device chapter-completion/stat sync | **Implemented** | New signed-in Flutter chapter completions sync to the account and feed shared web/mobile stats; offline uploads retry when the app is active. |
| Cross-device reading position sync | **Not implemented** | Flutter's current chapter and scroll position remain local to the device and cannot yet be resumed across devices. |
| Offline books and narration downloads | **Not implemented** | Needs download size management and sync rules. |
| Search inside books and saved passages | **Not implemented** | Amharic and English search quality needs deliberate handling. |
| Personal shelves and reading lists | **Not implemented** | Custom lists such as Reading, Finished, or user-created collections. |
| Reading insights | **Implemented (all plans)** | Signed-in readers can view completed chapters, estimated reading time, and activity charts on web and Flutter. Flutter uses local completions and cached chapter estimates offline; offline totals are device-specific and older completions without saved dates cannot be charted. |
| Streaks and personal reading goals | **Not implemented** | Streak tracking and goal creation/progress are not part of the current stats feature. |
| Export notes and highlights | **Not implemented** | Portable export format for reader-saved highlights and notes. |
| AI help for a selected passage | **Not implemented** | Defer until usage cost, limits, and privacy rules are defined. |
| Payment / checkout integration | **Not implemented** | `/pro/checkout` is currently a `Coming soon` placeholder. Manual admin grants remain the active way to enable Pro. |

---

## Implemented Pro features (admin reference)

### 1. Entitlements and manual admin management
- **Source of truth:** `app/pro/service.py` (`ProService`), backed by the `user_entitlements` table. Supports both the `pro` plan (grants all features) and feature-specific checks via `has_feature()`.
- **Admin management:**
  - `app/admin/entitlements.py` exposes `GET` and `POST /api/admin/pro-users` to list, grant, or revoke Pro access manually.
  - `/admin/pro-users` provides the admin UI to manage Pro users.
  - `app/admin/users.py` shows `is_pro` status and summary counts for Pro vs. Standard non-admin users.
- **Navigation state:** `app/web/__init__.py` injects `nav_is_pro` into website templates. In Flutter, `LibraryScreen` queries `ProFeatureRepository.hasReaderFocusTools()` against `/api/pro/capabilities` and hides the top-bar `Pro` button in `PlatformHeader` for entitled users.

### 2. Plan-based PDF upload limits (web, Flutter, and worker)
- **Rules:** In `app/services/pdf_jobs.py`, Standard allows 2 uploads per rolling 24 hours, 25 MiB, and 250 pages. Pro allows 10 uploads per rolling 24 hours, 50 MiB, and 400 pages. Both retain the one-active-job safeguard; administrators bypass all limits.
- **Enforcement:** Applied in website uploads (`app/web/uploads.py`), mobile API uploads (`app/mobile/uploads.py`), the Flutter client, and the PDF worker (`worker/run_job.py`, `worker/stages/s3_extract_pdf.py`).

### 3. Pro comparison page (`/pro`) and checkout placeholder (`/pro/checkout`)
- **Routes:** `app/web/pro.py` serves `GET /pro` and `GET /pro/checkout` (`app/templates/pro/comparison.html`, `app/templates/pro/checkout.html`, `app/templates/pro/_feature_icon.html`).
- **Behavior:** Presents Standard (`$0`) and Pro (`Coming soon`), lists Pro features with `Coming soon` labels where applicable, and sends `Get Pro` clicks to `/pro/checkout` (`Coming soon`).
- **Mobile approach (Option A):** Flutter keeps opening `/pro` in the external browser so plan copy, feature status, and future pricing stay in one place.

### 4. Chapter bookmarks (Pro-only, web & Flutter)
- **Details:** See [chapter-bookmarks.md](03-technical/chapter-bookmarks.md).
- **Storage:** Migration `v15_user_bookmarks` creates `user_bookmarks` keyed by `(username, book_slug, chapter_id)`.
- **APIs (gated by `pro_service.has_feature(username, 'bookmarks')`):**
  - `GET /api/bookmarks?lang=<am|en>` (cross-book list; skips non-visible books and marks missing chapters unavailable so they can still be removed).
  - `GET /api/books/<slug>/bookmarks`, `PUT /api/books/<slug>/bookmarks/<chapter_id>`, `DELETE /api/books/<slug>/bookmarks/<chapter_id>`.
- **Scope note:** Chapter-level only; server-owned (not stored in Flutter's offline SQLite DB).

### 5. Focused reading tools & reader appearance (`reader_focus_tools`)
- **Details:** See [focused-reading-tools.md](03-technical/focused-reading-tools.md).
- **API:** `GET /api/pro/capabilities` in `app/web/pro.py` returns `{"features": {"reader_focus_tools": <bool>}}` with `Cache-Control: private, no-store`.
- **Included controls:**
  - Free for everyone: `Linen`, `Ink`, and `Twilight` themes; `Serif` typeface; default `100%` text size.
  - Pro-only: `Aurora`, `Ember`, `Camellia`, and `Midnight` themes; `Sans-serif` typeface; additional text sizes (`86%`, `93%`, `109%`, `119%`); distraction-free **Focus mode** (hides sidebar, header, floating controls, and popovers, leaving only an icon-only exit button on both web and Flutter).
- **Storage:** Preferences are saved locally (`localStorage` on web, `app_settings` SQLite table in Flutter) and do **not** sync across devices.
- **Note for admins:** Reading width and line-spacing controls are intentionally not part of the current reader controls.

---

## Remaining Pro features (ranked backlog)

Ranked by reader value and practical build order. Effort is relative.

| Rank | Feature | Reader value | Effort | Notes |
|---:|---|---|---|---|
| 1 | **Highlights, notes, and "find my marked content"** | High | High | Use a separate table with stable passage anchors; allow marking passages/headings, adding notes, and searching saved marks. |
| 2 | **English and Amharic book narration** | High | High | Generate chapter audio asynchronously for approved books in a dedicated audio worker, store audio files in object storage, and store state/keys in the DB. Estimate cost and storage on a small pilot first. |
| 3 | **Synced reading position across web and Flutter** | High | Medium–high | Align Flutter's local progress model with an explicit server sync contract (chapter + position). |
| 4 | **Offline books and narration** | High | High | Download selected books and available audio with download size management and sync rules. |
| 5 | **Search inside books and saved passages** | High | Medium–high | Search chapter text, headings, bookmarks, and highlights with deliberate Amharic and English handling. |
| 6 | **Personal shelves and reading lists** | Medium–high | Medium | Organize books into built-in lists (e.g. Reading, Finished) and custom collections. |
| 7 | **Streaks and personal reading goals** | Medium | Medium | Add goal creation/progress and streak tracking; reading-time estimates, completed-chapter totals, and activity charts are already available. |
| 8 | **Export notes and highlights** | Medium | Medium | Export saved highlights and notes in a portable format. |
| 9 | **Better audio controls** | Medium | Medium | Playback speed, sleep timer, chapter queue, and resume position — build alongside narration. |
| 10 | **AI help with a selected passage** | Medium–high | High (ongoing cost) | Explain or summarize only a reader-selected passage with clear limits and source context. Defer until cost and privacy rules are set. |
| 11 | **Payment / checkout integration** | High | High | Plug into the existing `user_entitlements` / `ProService` layer rather than adding separate feature checks. Replace the `/pro/checkout` placeholder when ready. |

---

## Platform items from earlier Version 2 plans

### 1. Bilingual chapter schema — implemented
Migration `v7_bilingual_book_chapters` defines `book_chapters` with identity `(book_slug, chapter_id, language)`, allowing language variants for a chapter to coexist. `DatabaseBookRepository` selects chapter rows by language, and sidebar summaries collect available variants. Availability remains per book and per chapter.

### 2. Scheduled Amharic translation worker — not implemented
The previously proposed scheduled worker to query English chapters missing Amharic counterparts and translate them over time is not implemented. The PDF pipeline can translate eligible English-source uploads during job processing, which is a separate workflow.

### 3. Legacy narration removal
The old cached section narration route and reader controls were removed. Background music remains a separate reader feature. Any future narration system must be built as a dedicated worker and storage design.

---

## Architecture direction & admin operational notes

1. **Keep entitlements centralized:** Routes and clients must ask `ProService` / the server whether a user has access. Hiding a button on the client is presentation only, never authorization.
2. **Keep saved reading data book-scoped:** Bookmarks, highlights, and notes use `book_slug`, `chapter_id`, and server-side ownership checks shared across web and Flutter.
3. **Keep narration separate from PDF processing:** Do not grow the PDF worker into an audio catch-all; use a dedicated audio worker, job state, and object storage.
4. **Make performance a requirement:** Load saved marks only for the current book or chapter, paginate larger lists, cache public audio safely, and avoid loading full book text or audio lists on initial page load.
5. **Treat payments as another entitlement source:** Until checkout launches, grant/revoke Pro manually from `/admin/pro-users`. When payment integration ships, checkout should grant/revoke `pro` through `ProService`.
6. **Deploy backend before shipping new mobile APKs:** Features that call `/api/pro/capabilities` (or future Pro APIs) require the backend changes to be deployed to the server configured in `API_BASE_URL` (e.g. `https://nbab.vercel.app`) before the Flutter app can verify Pro access.

## Updating this document

When a roadmap item ships, verify the schema migration, worker, routes, tests, and deployment workflow before changing its status. Link the user-facing API and operations documentation from the implementation change.
