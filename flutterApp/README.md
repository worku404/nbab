# Nebab Android client

The Flutter app in this directory is a native Android client for the Flask website; it does not embed the website in a WebView. Flask remains responsible for authentication, book visibility/edit permissions, PDF jobs, storage access, and processing.

## Quick start

Requirements: Flutter `>=3.47.0`, Dart `>=3.13.0`, Android SDK, accepted Android SDK licenses, and JDK 17 for Android builds. The repository includes the Android runner; do not rerun `flutter create` to work on the Dart client.

From PowerShell at the repository root:

```powershell
Set-Location .\flutterApp
flutter pub get
flutter analyze
flutter test
flutter run --dart-define=API_BASE_URL=https://your-backend.example
```

`API_BASE_URL` is a public HTTP(S) origin, not a secret. It must not include `/api`, credentials, query, or fragment. For an Android emulator and a host machine backend, the host alias is usually `10.0.2.2`; see the [development setup guide](../docs/08-flutter/development-setup.md) for local HTTP policy and device networking.

## What is implemented

- Sign-in/register using the website's signed Flask session cookie; the cookie is stored with `flutter_secure_storage` and sent only to the configured backend origin.
- Public catalog and reader with local SQLite caching, ETag revalidation, and account-keyed downloaded data.
- Offline chapter text, local reading position/completion state, cached covers and supported same-book inline images.
- Local-first chapter edits for books the signed-in user is allowed to edit. Changed server content is saved as a local version before the local edit is applied.
- PDF selection/validation, a persistent local queue, direct upload using a short-lived URL returned by Flask, job status/retry/cancel, and automatic caching of a processed book.

Reading position is stored locally. New signed-in chapter completions are queued offline and synchronized to the website so stats are available across devices. The Stats tab uses account-wide server stats when online and falls back to this device's saved completions and cached chapter estimates offline. Offline totals may not include reading on other devices; the chart only includes locally retained completion dates, so older local completions without dates cannot be placed historically. Signing out clears the session but leaves account-keyed downloads and progress on the device. SQLite and downloaded files are app-private but are not encrypted by an app-level database encryption layer.

## Boundaries and limitations

- Upload and edit queue synchronization runs while the app is active/resumed. Android WorkManager and platform-managed background transfers are not integrated.
- An interrupted PDF PUT can be retried from the beginning; this is not chunked/byte-range resume.
- Per-book/per-chapter offline narration is not implemented. A bundled background-music asset is not the same as generated book audio.
- The checked-in runner is Android. iOS, web, and desktop targets are not documented as configured.

## Full documentation

Start at the [Flutter documentation index](../docs/08-flutter/README.md) for architecture, backend routes, credential ownership, offline storage, user workflows, PDF processing, tests/releases, and troubleshooting. The project-wide [documentation index](../docs/README.md) covers the website and backend too.
