# Flutter app user guide

**Audience:** readers and contributors using the Nebab Android app.

The app is a native Flutter client of the Nebab website. A network connection and configured backend are needed for sign-in and new content. Previously cached chapters can be read offline.

## Sign in or create an account

1. Open the account/sign-in action in the app header.
2. Choose sign-in or account creation.
3. Enter the username and password used by the Nebab website.
4. Keep the device protected; the app securely stores the session cookie until sign-out.

Browsing public books does not require an account. An account is required for PDF uploads and for editing a book when the server grants the account edit access.

## Browse and read

1. Use Home or Library to view cached and/or server catalog entries. Pull to refresh or use the refresh control while online.
2. Open a book to view its available chapters and languages. Language availability is per book; not every title is bilingual.
3. Open a chapter to read. Reader appearance controls (theme/font options) and the app language are stored as local settings.
4. The reader saves its last chapter, scroll position, and completed-chapter state on this device.

The Flutter reader's progress is local-only. It is not currently synchronized with the website account or another device.

## Make a book available offline

Open the book details and use its download action while online. The app saves the listed chapter text, available covers, and accepted same-book images. A chapter read online is cached as well, but opening a catalog entry offline does not guarantee every chapter has been downloaded. Reconnect to refresh content and assets.

Some local data remains after sign-out and is associated with the account that downloaded it. Sign back into the same account to continue using that local cache. Sign-out does not erase downloads.

## Edit a book you own

Editing controls appear only when the server says the signed-in account can edit the book. The backend checks permission again on each write; being able to view or cache a book does not grant edit access.

1. Open an editable book and choose the chapter editor.
2. Edit the title or Markdown text and save. The app records the edit locally first.
3. When connected and the app is active, the pending edit is sent to Flask. If the server has a newer chapter, the app saves a local copy of that server version before applying the local edit.
4. Review the editor's saved-version history if concurrent edits might have occurred. The app does not merge edits automatically.

The mobile app does not currently provide every website book-management/moderation workflow. Use the website for operations that are not present in the mobile UI, such as moderation/review actions.

## Upload a PDF

1. Sign in and open the Upload tab/action.
2. Select one Amharic or English PDF. The backend detects the language automatically and rejects other languages.
3. Review the filename/size confirmation. Upload may use mobile data.
4. Keep the app available for upload progress. When uploaded, the backend processes the file asynchronously; the client refreshes status while active and when reopened/resumed.
5. On completion, the app automatically downloads the resulting book for offline reading when the backend returns a book identifier.
6. Use retry/cancel/discard controls when available. A transfer interrupted before server processing may have to resend the full file from the beginning; the app does not support chunk-level resume.

The client rejects empty files, files above the account's file-size limit (25 MiB for Standard, 50 MiB for Pro), a non-`.pdf` extension, or a file without the `%PDF-` signature. Standard accounts can upload two PDFs per rolling 24 hours; Pro accounts can upload ten, up to 400 pages each. Both plans allow one active job at a time. The backend enforces these limits and verifies the stored file size. Upload completion creates a private draft; publication and moderation remain governed by the website/backend workflow.

## Sign out and device storage

Signing out contacts the server when possible and always removes the local session. It does not remove downloaded books, reading position, queued state, or files. To remove all app data, use Android's app storage controls or uninstall the app; that may also delete queued PDFs or unsynchronized edits. See [Local data and offline behavior](offline-and-local-data.md) before sharing a device.

## Audio

A bundled background-music asset is separate from book narration. The Flutter app does not currently download or play per-chapter generated narration offline.

## Announcements and usage metrics (maintainers)

Administrators can open `/admin` on the website to view mobile usage, publish or hide an announcement, and open the existing Review and Manage Books tools. The page and its APIs require a signed-in admin account.

The announcement form stores its current setting in the database. Provide an ID, at least one English/Amharic title, and at least one English/Amharic message; an optional action link must be HTTPS. Use a new ID for each replacement so users who dismissed the earlier announcement can see the new one. **Publish** updates the backend immediately; the Android app fetches it from `/api/mobile/v1/app-config` when Home loads, so users need internet and may need to reopen the app. No APK rebuild or backend redeploy is needed for routine announcement edits. **Hide announcement** disables it; **Restore Vercel settings** removes the database override and returns to the legacy environment-variable configuration.

The legacy fallback variables are `MOBILE_ANNOUNCEMENT_ID`, `MOBILE_ANNOUNCEMENT_TITLE_EN`, `MOBILE_ANNOUNCEMENT_TITLE_AM`, `MOBILE_ANNOUNCEMENT_BODY_EN`, `MOBILE_ANNOUNCEMENT_BODY_AM`, and optional `MOBILE_ANNOUNCEMENT_URL`. If no database override exists and these are empty, the banner is hidden.

Release builds send a launch event to `/api/mobile/v1/telemetry/launch` when the app starts and has a configured backend. Each installation gets a random ID stored on the device; the backend stores its SHA-256 hash, not the raw ID. The event contains no account name or reading progress. The Home screen discloses this collection. Launches that happen without internet are not queued, so totals are approximate; reinstalling or clearing app storage can also create a new installation count. These are installation counts, not verified unique people, and should not be treated as tamper-proof analytics.

To view the summary, sign in to the website as an administrator and open `/admin/usage`. The page displays tracked installations, active installations over 24 hours/7 days/30 days, and total recorded app opens using the admin-only usage API. Admin access uses the existing `ADMIN_USERNAMES` setting or an account with the admin role. The page requires the database to be available. Metrics begin only after users install and launch a release APK containing this telemetry implementation while online.
