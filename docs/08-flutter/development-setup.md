# Flutter development setup

**Audience:** developers setting up the Android client locally.

## Prerequisites

- Flutter SDK meeting `flutterApp/pubspec.yaml` constraints: Flutter `>=3.47.0` and Dart `>=3.13.0`. The client README records Flutter 3.50.3 as the version used when that guide was written; the repository does not pin an SDK with FVM or another version manager.
- Android SDK and an Android emulator/device. Accept the Android SDK licenses and check the setup with `flutter doctor -v`.
- JDK 17 for the Android Gradle build.
- A reachable Flask backend. The API origin is optional for viewing already-cached data but is required for network features.

The generated Android runner is already in `flutterApp/android/`. Work on Dart sources without rerunning `flutter create` or replacing `lib/`.

## Install dependencies and run checks

From the repository root:

```powershell
Set-Location .\flutterApp
flutter pub get
flutter analyze
flutter test
```

The committed `pubspec.lock` should be kept in sync when dependencies are intentionally changed. Existing dependencies include Flutter UI/material packages, `http`, `flutter_secure_storage`, `sqflite`, `file_picker`, Markdown rendering, audio playback, and path utilities. See `pubspec.yaml` for the authoritative list.

## Configure the backend origin

`API_BASE_URL` is read at compile time through `String.fromEnvironment`; pass it as a Dart define when running or building:

```powershell
flutter run --dart-define=API_BASE_URL=https://your-backend.example
```

Use the origin only: scheme, host, and optional port. Do not append an API path, credentials, query string, or fragment. For example, use `https://your-backend.example`, not `https://your-backend.example/api`.

For a backend running on the development computer, the Android emulator's host alias is normally `10.0.2.2`, for example `http://10.0.2.2:5000`. The checked-in Android manifests do not declare an explicit cleartext-traffic exception, so Android may block plain HTTP depending on target SDK/device policy. Prefer HTTPS; if local HTTP is required, use a deliberate debug-only network-security configuration rather than weakening release policy.

If no define is provided, the app starts with an unconfigured API client. It can display locally cached content, but cannot sign in, refresh the catalog, upload, or fetch uncached content.

### Android Studio run configuration

In **Run → Edit Configurations**, add the backend origin under **Additional run args**:

```text
--dart-define=API_BASE_URL=https://nbab.vercel.app
```

For a Flask backend running on the development computer, use the emulator host alias and the Flask port instead:

```text
--dart-define=API_BASE_URL=http://10.0.2.2:5000
```

Bookmarks belong to the signed-in account and the database behind this origin. A bookmark saved against local development will not appear when the app is configured for the hosted backend, or vice versa. The empty bookmarks screen shows the active origin and account in debug builds to help identify this mismatch.

## Run against the hosted site

```powershell
Set-Location .\flutterApp
flutter run --dart-define=API_BASE_URL=https://nbab.vercel.app
```

A hosted origin is real data: registration, edits, and PDF uploads affect that backend. Use a development backend/account for destructive or costly workflows. HTTPS is required for credentials and session cookies outside local debugging.

## Backend local setup

Use the repository's [website development setup](../05-development/setup.md) and [configuration reference](../05-development/configuration.md). Keep backend `.env.local` values on the server/development host. The Flutter app needs only its API origin, never the Flask secret, database URL, storage keys, worker token, or AI keys.

## Android emulator notes

- The Android runner requests `INTERNET` permission.
- For a backend on the host machine, `localhost` from the emulator means the emulator itself; use the host alias such as `10.0.2.2` where applicable.
- The Flask server must listen on an interface reachable by the emulator, and host firewalls must allow the port.
- For a physical device, use a reachable LAN address or a development HTTPS endpoint, not the emulator-only host alias.

See [Troubleshooting](troubleshooting.md) for connection and cleartext diagnostics.
