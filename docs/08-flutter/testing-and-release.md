# Testing and Android release

**Audience:** Flutter developers and Android release maintainers.

## Automated checks

Run from `flutterApp/`:

```powershell
flutter pub get
flutter analyze
flutter test
```

The checked-in tests cover the API error-message mapping, supported book-asset URL parsing, login/register session-cookie extraction, streaming asset downloads and cookie isolation across redirects, and a widget smoke test. Add or update tests when changing API contracts, migrations, cache behavior, session handling, upload state transitions, or platform-dependent UI.

An Android device build is a separate check from analyzer/tests. Confirm the Android SDK, JDK 17, emulator/device connection, accepted licenses, and build plugins with `flutter doctor -v` before building.

## Debug run/build

```powershell
flutter run --dart-define=API_BASE_URL=https://your-backend.example
```

For a debug APK:

```powershell
flutter build apk --debug --dart-define=API_BASE_URL=https://your-backend.example
```

Set `API_BASE_URL` to a development backend for routine checks. A hosted origin can modify real accounts, edit books, or create PDF jobs.

## Release artifacts

The Flutter package version is `0.1.0+1` in `pubspec.yaml` (version name/build number). The Android application ID and namespace are `com.nebab.nebab_mobile`. Android compile/min/target SDK values are inherited from the selected Flutter SDK; do not assume a fixed SDK level from this repository.

Release commands:

```powershell
flutter build apk --release --dart-define=API_BASE_URL=https://your-production-origin.example
flutter build appbundle --release --dart-define=API_BASE_URL=https://your-production-origin.example
```

`android/app/build.gradle.kts` configures release builds to use the `release` signing config. It reads `keyAlias`, `keyPassword`, `storeFile`, and `storePassword` from `android/key.properties`; release signing material must be configured before a release build. The Android `.gitignore` excludes `key.properties`, `.keystore`, and `.jks`. Keep real signing values/keystores out of Git and pass them only through protected developer/CI storage.

The API origin is not a secret, but the build's Dart define is embedded in the application. Never pass server API keys, passwords, database URLs, or signing credentials as Dart defines.

## Platform/build configuration notes

- The repository includes the Android runner. No iOS, web, or desktop runner configuration is present in `flutterApp/`.
- Android uses Java/Kotlin target 17. Plugin versions are configured in `android/settings.gradle.kts` (Android Gradle Plugin 9.3.1 and Kotlin 2.4.20 in the checked-in configuration).
- The Android Gradle project includes a `file_picker` compile-SDK adjustment in `android/build.gradle.kts`; preserve/test it when upgrading Flutter or Android plugins.
- `android/local.properties` is machine-specific and ignored; do not copy another developer's Flutter/SDK path into documentation or source control.
- No Flutter test/build workflow is currently documented as part of the website's PDF GitHub Actions workflow. If mobile CI is added, run the same analyzer/test commands and keep signing credentials in protected CI secrets.

## Release checklist

1. Run `flutter analyze` and `flutter test` with the intended Flutter SDK.
2. Test login, catalog refresh, chapter fetch, offline download, logout, editor permission, PDF upload, worker completion, and resume/retry on an emulator/device.
3. Verify the release `API_BASE_URL` uses HTTPS and points at the intended backend.
4. Confirm backend `SECRET_KEY`, database, storage, worker, and provider credentials remain server-side.
5. Configure release signing from protected local/CI material and increment the package version/build number as appropriate.
6. Test the signed artifact on a clean device and confirm offline behavior/data retention meet the release expectations.

This guide describes build configuration, not a completed Play Store release or production-device validation.