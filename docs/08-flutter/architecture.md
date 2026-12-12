# Flutter client architecture

**Audience:** developers maintaining the mobile client or its Flask integration.

## System boundary

The Flutter app owns presentation, local cache/queue behavior, and transport to a configured backend origin. Flask remains authoritative for authentication, book visibility, editor permissions, upload authorization, processing state, and publishing. The client does not connect directly to PostgreSQL, B2 with permanent credentials, GitHub Actions, Groq, or Gemini.

```mermaid
flowchart TD
    User[Reader or contributor] --> UI[Flutter Android UI]
    UI --> Core[API, session, book and upload services]
    Core --> Local[(App-private SQLite and files)]
    Core -->|JSON with session cookie| Flask[Flask website and API]
    Core -->|PUT to returned short-lived URL| Storage[Configured upload storage]
    Flask --> DB[(PostgreSQL or configured database)]
    Flask --> Storage
    Flask -->|Dispatch and status| Worker[PDF worker]
    Worker --> Storage
    Worker --> Providers[OCR, Groq and Gemini providers]
    Worker --> DB
```

In the deployed remote PDF runtime, storage is the configured B2 S3-compatible service and the worker is dispatched through the backend's GitHub Actions integration. A local backend runtime can instead return a Flask upload URL and use local storage/worker configuration. The client follows the URL and backend response; it does not select or configure those adapters itself.

## Startup and dependency composition

`flutterApp/lib/main.dart` performs the composition root:

1. Initializes Flutter bindings.
2. Opens `LocalDatabase` in the app support directory.
3. Creates `SessionStore` using `flutter_secure_storage`.
4. Reads `API_BASE_URL` with `String.fromEnvironment` and constructs `MobileApiClient`.
5. Creates `PdfUploadService` and `ChapterEditService`, then injects these into `NebabApp`.

`NebabApp` loads the saved username, language, and theme. It creates the library view and triggers upload synchronization while the app is resumed. The feature screens use injected services instead of opening their own database or HTTP clients.

## Module map

| Area | Main files | Responsibility |
|---|---|---|
| App shell/theme | `lib/app/nebab_app.dart`, `lib/app/app_theme.dart` | Navigation, app lifecycle, preferences, service wiring, themes |
| HTTP/API | `lib/core/api/mobile_api_client.dart`, `lib/core/api/api_error_message.dart` | Origin validation, JSON requests, cookie scoping, streaming downloads/uploads, common errors |
| Session | `lib/core/auth/session_store.dart` | Secure persistence of the opaque Flask session cookie and username |
| Books/content | `lib/core/books/book_repository.dart`, `lib/core/books/book_asset_reference.dart` | Catalog, manifest, chapter and asset caching; ETags; whole-book download |
| Local persistence | `lib/core/storage/local_database.dart` | SQLite schema and migrations for cached and queued data |
| Chapter editing | `lib/core/books/chapter_edit_service.dart` | Local-first edit queue, server-copy capture, sync to editor API |
| Authentication UI | `lib/features/auth/login_screen.dart` | Login and registration forms |
| Library UI | `lib/features/library/` | Home, catalog, detail, covers, platform controls and navigation |
| Reader/editor UI | `lib/features/reader/` | Chapter display, local reading progress, appearance and chapter editor |
| PDF workflow | `lib/features/upload/pdf_upload_service.dart`, `lib/features/upload/upload_screen.dart` | Local PDF queue, direct upload, job polling/retry/cancel, processed-book caching |

## Request flows

### Authentication

The app posts a username/password JSON object to the website's existing `/api/auth/login` or `/api/auth/register` route. Flask establishes its signed `session` cookie. `MobileApiClient` extracts that cookie from `Set-Cookie` and `SessionStore` writes it to secure storage. Later requests attach it only when the target scheme, host, and port exactly match `API_BASE_URL`. See [Authentication and credential safety](authentication-and-credentials.md).

### Catalog and reading

The client fetches the versioned mobile catalog and per-book manifest, stores them in SQLite, then gets chapter content from the `download_url` values in the manifest. A chapter opened online is cached. A whole-book download also saves all listed chapters, covers, and accepted inline images. ETags reduce repeated downloads; a `304 Not Modified` response is usable only when a corresponding local copy exists.

### PDF processing

The app queues a copy of the selected PDF locally, asks Flask for an authorized upload slot, sends the file to the returned URL, then calls the Flask start route. Flask verifies the stored object and dispatches the job. While active, the app polls job status and, once processing returns a book slug, downloads the resulting book for offline use. See [PDF upload workflow](pdf-upload-workflow.md).

## Authority and trust boundaries

- A locally stored `can_edit` field is a UI hint only. Flask checks ownership/admin authorization on every edit.
- Local account IDs partition SQLite rows; they are not authentication credentials or a security boundary against someone with device/root access.
- The API origin is public configuration. Session cookies, upload URLs, account passwords, and Android signing material are sensitive.
- Book-asset redirects are followed manually. The session cookie is not sent to a redirected storage host.

For backend-side components and data services, see [website system architecture](../02-architecture/system-architecture.md).