# Flutter Android client

**Audience:** Flutter developers, backend integrators, Android release maintainers, and users of the Nebab mobile app.

This section documents the Flutter client in `flutterApp/` and its integration with the Flask website. It describes the checked-in implementation, not planned platform features. The client currently has an Android runner; no iOS, web, or desktop runner is documented here.

## Start here

| Need | Guide |
|---|---|
| Understand app structure and system boundaries | [Architecture](architecture.md) |
| Install tools, configure the backend origin, and run locally | [Development setup](development-setup.md) |
| See the routes, payloads, permissions, and ETag behavior used by the app | [Backend/API contract](backend-api-contract.md) |
| Understand login sessions, server secrets, and Android signing credentials | [Authentication and credential safety](authentication-and-credentials.md) |
| Understand the SQLite cache, account scoping, offline behavior, and edit conflicts | [Local data and offline behavior](offline-and-local-data.md) |
| Understand PDF uploads, retries, server processing, and job status | [PDF upload workflow](pdf-upload-workflow.md) |
| Follow the reader, download, edit, and upload workflows | [User guide](user-guide.md) |
| Run checks and produce an Android build | [Testing and release](testing-and-release.md) |
| Diagnose common API, session, cache, and build problems | [Troubleshooting](troubleshooting.md) |

The Flutter app also has a short [client README](../../flutterApp/README.md). For the website and backend as a whole, start at the [project documentation index](../README.md), the [website API reference](../04-api/api-reference.md), and the [backend configuration reference](../05-development/configuration.md).

## At a glance

- Flutter/Dart app using the existing Flask routes; it is a native UI, not a WebView wrapper.
- Android application ID: `com.nebab.nebab_mobile`.
- Backend origin is provided at build/run time with the public `API_BASE_URL` Dart define.
- Login uses the website's signed Flask session cookie, held in platform secure storage. There is no bearer-token flow in this client.
- SQLite stores account-keyed book metadata, manifests, chapter text, device-local reading progress, pending edits, upload queue state, and asset records. Downloaded assets and queued PDFs are app-private files.
- PDF processing remains a backend responsibility. The app receives a short-lived upload URL and never needs database, object-storage, GitHub, or AI-provider credentials.
- Offline chapter reading is available for cached chapters. Whole-book downloads cache chapter text, covers, and accepted same-book Markdown image assets.

## Important boundaries

The app's local data is not the backend database and is not automatically synchronized across devices. In particular, reading progress is stored locally by the Flutter client; it does not call the website's progress-write endpoints. Signing out clears the local session but intentionally leaves account-keyed downloaded content and progress on the device.

PDF uploads and pending chapter edits are retried while the app is running/resumed. There is no WorkManager integration or platform-managed background transfer. Upload retry is not a byte-range transfer: if a PUT is interrupted, the client may send the retained PDF again from the beginning.

Per-book offline narration is not implemented. The app includes a bundled background-music asset, but that is separate from the website's generated chapter-audio service.
