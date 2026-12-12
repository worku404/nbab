# Authentication and credential safety

**Audience:** mobile developers, backend operators, and release maintainers.

## The credential categories are different

| Value | Owner/location | Classification and use |
|---|---|---|
| `API_BASE_URL` | Flutter build/run configuration | Public service address, not a secret. It is embedded as a Dart define and can be recovered from an app binary. Never put a key or password in a Dart define. |
| Reader's username/password | Entered in app; sent to Flask login/register | User credentials. Sent in a JSON request; use HTTPS outside local development. The client does not persist the password. |
| Flask `session` cookie | Returned by Flask; stored by `SessionStore` | Sensitive user session credential. Kept using `flutter_secure_storage`; sent only to the configured backend origin. Do not print, export, or share it. |
| Presigned upload URL | Returned by Flask for a specific upload | Short-lived capability URL, not a permanent storage key. The backend currently creates upload URLs with a 900-second lifetime. Keep it out of logs and support screenshots. |
| Flask `SECRET_KEY` | Flask server environment | Server-side signing secret for Flask sessions. Never compile it into Flutter or send it to the app. |
| Database URL (`NEON_DB` or `DATABASE_URL`) | Backend environment | Server-only database credential. The client uses Flask APIs, not a direct database connection. |
| B2/S3 variables (`S3_BUCKET`, `S3_ENDPOINT_URL`, `S3_REGION`, `ACCESS_KEY_ID`, `SECRET_ACCESS_KEY`) | Backend environment | Server-only object-storage configuration. The app receives a restricted presigned URL when needed, never these permanent keys. |
| `GITHUB_ACTIONS_TOKEN`, `GITHUB_REPO`, workflow/ref settings | Backend/worker configuration | Used by the server to dispatch/manage PDF processing. Do not place these in Flutter. |
| `GROQ_API_KEY`, `GROQ_API1_KEY`…`GROQ_API10_KEY`, `GEMINI_API_KEY`, `API1_KEY`…`API12_KEY` | Worker/GitHub secret configuration | AI-provider credentials used by the backend worker. Never ship them in the mobile app. |
| Android keystore, `key.properties` values | Release signing environment | Private signing material. Keep the keystore and properties file out of Git and provide them only to a protected release build. |

The authoritative backend variable descriptions are in the [configuration reference](../05-development/configuration.md). The client does not need any backend secret to build or start.

## Login and session lifecycle

1. `LoginScreen` sends `{ "username": ..., "password": ... }` to `/api/auth/login` or `/api/auth/register` over the configured origin.
2. Flask verifies the account and returns its normal signed session cookie in `Set-Cookie`.
3. `MobileApiClient` selects the `session=...` cookie from the response, including when the HTTP client joins multiple `Set-Cookie` headers, and stores it with the username using `SessionStore`.
4. API calls include that cookie only when the request's scheme, host, and port exactly match `API_BASE_URL`. A request redirected to another host does not inherit the backend cookie.
5. Logout attempts `/api/auth/logout`, but clears the local secure-storage entries in a `finally` path even if the network is unavailable. Local cached books/progress are not deleted by logout.

The cookie is opaque to the app. Do not decode, modify, or recreate it. Flask signed cookies are not a substitute for encryption of client data; treat the value as a bearer-like session credential even though the API uses a cookie header. There is no refresh-token or bearer-token mechanism implemented in the Flutter client.

## Server configuration and HTTPS

- Set a random, stable Flask `SECRET_KEY` on the server; changing it invalidates existing signed sessions. Do not rely on the development fallback described in the backend configuration guide.
- On HTTPS deployments, configure the backend's `SESSION_COOKIE_SECURE=true` as documented in the [backend configuration reference](../05-development/configuration.md).
- Set `API_BASE_URL` to the HTTPS origin of the Flask deployment for production/release builds.
- Do not put account passwords, `SECRET_KEY`, database URLs, B2 keys, GitHub tokens, or AI keys into `--dart-define`, assets, source files, analytics, crash logs, or screenshots.
- Use separate development and production user accounts/services where possible. PDF uploads can contain private user documents; only upload material the user is authorized to submit.

## Presigned URLs

A presigned upload URL gives access to one storage operation for a limited time. It is not safe to publish simply because it expires. The app stores the durable job ID and local PDF path in its queue; the URL is received at transfer time, held in memory, and refreshed through Flask when the server still accepts an upload. Never persist such URLs in source control or use them as permanent credentials.

## Android release signing

`android/app/build.gradle.kts` reads `keyAlias`, `keyPassword`, `storeFile`, and `storePassword` from `android/key.properties` for release signing. `android/.gitignore` excludes `key.properties`, `.keystore`, and `.jks` files. Keep those exclusions in place. Generate/store signing material outside the repository or inject it from a protected CI secret store; never commit a real keystore or its password. See [Testing and release](testing-and-release.md) for the build flow.