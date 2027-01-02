# Flutter troubleshooting

**Audience:** app developers, backend operators, and support staff.

## App says to configure `API_BASE_URL`

The define is required for server requests and must be passed for each run/build:

```powershell
flutter run --dart-define=API_BASE_URL=https://your-backend.example
```

Use only an HTTP(S) origin. Do not include `/api`, credentials, query parameters, or a fragment. If the app was built without the define, cached content may still display but network features will not work.

## Cannot connect from an Android emulator

- Use the emulator host alias `10.0.2.2` rather than `localhost` for a server running on the development host, and verify the Flask port and host firewall.
- Verify that the Flask server listens on an interface reachable from the emulator.
- The checked-in main/debug manifests request Internet permission, but no explicit cleartext HTTP exception is declared. A plain-HTTP local backend may be blocked by Android policy; prefer HTTPS or configure an explicit debug-only network-security exception. Do not allow cleartext in production as a shortcut.
- For a physical device, use the host's reachable LAN address or an HTTPS development endpoint.
- Run `flutter doctor -v` to diagnose Android SDK, Java, or device setup issues.

## `401 Unauthorized` or unexpected sign-in

- Sign in again and confirm the configured origin is the same host/scheme/port used for login. Cookies are attached only to that exact origin.
- The app stores the Flask `session` cookie, not a bearer token. A copied cookie, different origin/port, changed server `SECRET_KEY`, or expired/invalid session can require login again.
- Confirm the backend database/auth service is available. Backend database outage can return `503`.
- Never paste session cookies or passwords into issue reports. See [Authentication and credential safety](authentication-and-credentials.md).

## `403` or `404` while editing/reading

- Public reading is limited to books visible to the viewer. Private drafts are owner/admin scoped.
- `can_edit` in a cached catalog entry can become stale. Flask rechecks actual permission on the write; only the database-book owner/admin may edit as allowed by the server.
- A `404` can intentionally hide a private resource from a non-owner. Ask the backend operator to verify account ownership/role rather than weakening the client check.

## Book or chapter is not available offline

- A cached catalog card or manifest is not the same as cached chapter text. Open the chapter online or use the book download action while connected.
- Check that the download completed. A partial download can cache some chapters but not set the whole-book downloaded flag.
- Reconnect to refresh a stale manifest/chapter. ETag `304` responses require a valid local copy; delete/reinstall or missing files can invalidate the cache.
- Sign in to the account that originally downloaded the content; local rows are account-keyed. Sign-out does not delete them.

## Image missing in reader

The mobile cache accepts same-book relative image URLs under `/api/books/<slug>/assets/<filename>` with supported raster extensions. Arbitrary external URLs, another book's assets, query strings, and path traversal are rejected by design. Check the backend asset exists and the book is visible; remote storage misconfiguration can return `503`.

## PDF upload does not start or stalls

- Ensure the user is signed in and `API_BASE_URL` reaches the backend.
- Select a non-empty PDF within the account's limit: 25 MiB and 250 pages for Standard, 50 MiB and 400 pages for Pro. Pro allows ten uploads per rolling 24 hours; Standard allows two. The client checks the extension and `%PDF-` header; the server performs additional validation.
- `409` can indicate an active job or an invalid current job state. `429` means the backend upload quota was reached. `401` requires sign-in; `503` can mean database/storage/dispatcher configuration is unavailable; `502` can indicate worker dispatch failure.
- A presigned URL can expire. The app requests a fresh URL while the job remains in the upload-accepting state.
- If interrupted during the direct PUT, the app may send the whole local PDF again. Ensure the original queued file still exists and allow the app to remain active. Background transfer is not implemented.
- After the source has been sent and the start request succeeds, the client deletes its local copy. Retry then depends on the backend retaining the source and permitting the job retry.
- Processing can continue server-side while the app is closed; open/resume the app to refresh its status. If the backend reports completion but offline caching fails, retry the download stage rather than re-uploading the PDF.

Check the backend [PDF operations/troubleshooting documentation](../06-operations/troubleshooting.md) for worker, B2, database, quota, and GitHub Actions failures.

## Pending chapter edit does not sync

- The app needs a configured API, a valid session, and the original account that created the local edit.
- Check server ownership/admin permission and whether the book is database-backed/editable.
- If the remote ETag changed, the client saves a local remote-version snapshot and applies the local edit afterward; it does not merge. Review local chapter version history before retrying if edits overlapped.
- Temporary network/server errors can be retried while the app is active. A permanent HTTP error may mark the mutation failed; inspect the friendly error and backend logs without logging private chapter content or session credentials.

## Android release build/signing failure

- Verify JDK 17, SDK licenses, Gradle/Flutter compatibility, and `flutter doctor -v`.
- Configure `android/key.properties` with the required local/protected signing properties and a valid keystore path. Do not commit the file or keystore.
- `local.properties` is generated/machine-specific. Do not put it in Git or copy absolute paths from another machine.
- Run `flutter clean` only when diagnosing stale generated build output, then `flutter pub get` and rebuild. Do not delete source or generated platform configuration as a first fix.