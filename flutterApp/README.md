# Nebab Android client

This is the native Flutter client for Nebab. It uses the existing Flask backend for authentication, book access checks, chapter content, editing, PDF uploads, processing, and publishing. Neon/PostgreSQL, B2, GitHub, and AI-provider credentials remain on the backend; configure only the public API origin in the app.

## Local setup

Flutter 3.50.3 is installed at `C:\src\flutter-stable`. The Android runner is already generated under `android/`; do not rerun `flutter create` to work on the Dart client or replace `lib/`.

From PowerShell:

```powershell
Set-Location .\flutterApp
& 'C:\src\flutter-stable\bin\flutter.bat' pub get
& 'C:\src\flutter-stable\bin\flutter.bat' analyze
& 'C:\src\flutter-stable\bin\flutter.bat' test
& 'C:\src\flutter-stable\bin\flutter.bat' run --dart-define=API_BASE_URL=https://your-backend.example
```

For a Flask server running on the development computer, the Android emulator usually reaches the host through `http://10.0.2.2:<port>`. `API_BASE_URL` is configuration, not a secret. Android builds also require an installed Android SDK and accepted licenses; check the toolchain with `flutter doctor -v`.

## Implemented source scope

- Native sign-in/register and an account-scoped local-first library. Explicit logout locks that account's downloaded data without deleting it.
- SQLite stores book metadata, manifests, chapter text, device-local reading progress, conflict copies, PDF upload queue state, and downloaded-asset records.
- Chapter requests use ETags. Chapter text and progress remain available offline.
- Covers and inline images from the backend's protected `/api/books/<slug>/assets/<filename>` route are cached in app-private files. Image transfers stream to disk rather than buffering whole assets in memory. Only same-book relative asset URLs are accepted, and the app's session cookie is not forwarded to redirected storage hosts.
- Chapter edits save locally first, retry against the existing editor API, preserve a newer server copy in local history, and apply the local edit last.
- PDFs are queued locally and sent through the existing presign/upload/start/job-status workflow. The user confirms before an upload that may use mobile data; interrupted uploads can resume while the app is active.
- Processed books are cached automatically, including chapter text, covers, and referenced inline images.
- The UI is native and follows the website's paper-and-ink visual tokens; it does not embed the website in a WebView.

## Remaining limitations

- Offline audio is not implemented. The current website audio route serves the legacy section reader and does not provide a generic per-book audio manifest/download contract, so the mobile client does not guess one.
- Upload and edit queues retry while their screens/app are active. Android WorkManager integration and platform-managed background transfers remain pending.
- An Android APK/device build has not been validated in this environment until the Android SDK is installed and configured. Flutter analysis and tests can run without it.
