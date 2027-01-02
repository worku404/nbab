# PDF upload and processing workflow

**Audience:** Flutter and backend developers, operators, and contributors using the mobile upload flow.

## End-to-end sequence

```mermaid
sequenceDiagram
    participant User
    participant App as Flutter app
    participant API as Flask API
    participant Store as B2 or local storage
    participant Worker as PDF worker

    User->>App: Select PDF and confirm upload
    App->>App: Validate and copy into local queue
    App->>API: POST /api/uploads/presign
    API-->>App: job_id and short-lived upload_url
    App->>Store: PUT PDF bytes to upload_url
    App->>API: POST /api/uploads/job_id/start
    API->>Store: Verify uploaded object
    API->>Worker: Dispatch processing job
    App->>API: Poll GET /api/jobs/job_id
    Worker->>Store: Read source/write assets
    Worker->>API: Persist job/book state
    API-->>App: completed status and book_slug
    App->>API: Fetch manifest, chapters and images
    App->>App: Cache processed book for offline reading
```

The exact storage and dispatcher adapters depend on backend `PDF_RUNTIME`; the app consumes the returned upload URL and does not need storage credentials. See the backend [PDF pipeline architecture](../PDF_PIPELINE_ARCHITECTURE.md) and [API reference](../04-api/api-reference.md) for server-side details and limits.

## Client-side selection and queueing

`PdfUploadService.pickAndQueue`:

1. Opens the Android file picker for one `.pdf` file.
2. Requires an accessible path, non-zero size, the account's file-size limit (25 MiB Standard, 50 MiB Pro; administrators have no cap), a `.pdf` filename, and `%PDF-` header. Limits come from `/api/pro/capabilities`; offline queueing uses the conservative Standard limits until refreshed. The backend permits two Standard or ten Pro uploads per rolling 24 hours, with one active job at a time.
3. Asks the user to confirm; the prompt warns that transfer may use mobile data.
4. Copies the file into app-private `pending_pdfs/` and records filename, byte size, processing mode, account ID, state and local path in `pending_pdf_uploads`.
5. Starts synchronization if the API is configured.

The local extension/header checks are convenience checks, not complete safety or content validation. Flask and the worker remain responsible for processing validation and job policy. The worker automatically detects whether the PDF is Amharic or English and rejects unsupported languages.

## Network protocol

1. `POST /api/uploads/presign` includes `filename`, `file_size_bytes`, `content_type: application/pdf`, and `processing_mode`.
2. Flask creates an owned job and returns `job_id` and `upload_url` (plus backend metadata such as size limit and destination). Remote upload URLs currently expire after 900 seconds.
3. The client streams a `PUT` to the exact returned URL, reports progress, and uses `Content-Type: application/pdf`. In a remote-storage deployment, the URL is a presigned storage request. A local runtime may return the Flask local-upload route instead.
4. `POST /api/uploads/<job_id>/start` tells Flask to verify the stored byte count matches the declared size before dispatching processing.
5. After the start call succeeds, the app deletes its local PDF copy and retains the remote job ID/state. The server-side source object is then used for retry/processing.
6. The app polls `GET /api/jobs/<job_id>` while active and on app resume. If the job completes with `book_slug`, it downloads and caches the processed book automatically.

The session cookie is sent only to the configured Flask origin. It is not forwarded to a different object-storage host. Do not reconstruct `upload_url` or add backend credentials to the direct PUT.

## Queue and job states

The client stores local states such as `queued`, `uploading`, `starting`, `processing`, `cancelling`, `downloading_book`, `complete`, `download_failed`, `failed`, and `cancelled`. These UI/cache states wrap the backend's job states; they are not all server statuses.

The app processes queued work while active/resumed and polls about every 25 seconds. Processing can continue on the backend if the app is closed, but the Flutter client does not use WorkManager, a foreground service, or Android-managed background transfer. Status refresh and follow-up downloads happen when the app runs again.

## What “resume” means

The queue persists the local file path and remote job ID. If the backend still reports an `uploading` job, the app can request a fresh presigned URL and retry the PUT. This is not chunked or byte-range upload: the client sends the file from the beginning again. The local source copy must still exist until the upload has been started successfully. If it is missing, the user must select the PDF again.

Once the server job is queued/processing, a retry can use the retained backend source if Flask permits it; it does not require the local PDF copy. Backend quotas, current job state, ownership, source retention, and availability still apply.

## Retry, cancel, and failure handling

- Network and temporary server errors are left retryable by the client; validation/authorization errors generally require correction or attention.
- An expired upload URL is refreshed through `/api/uploads/<job_id>/presign` while the backend job accepts uploads.
- Retry on a failed/cancelled remote job uses `/api/jobs/<job_id>/retry`; retrying an upload before it is started requires the retained local file.
- Cancel calls `/api/jobs/<job_id>/cancel`. Backend cancellation may wait for OCR/AI work to stop safely; already persisted chapters may remain in the draft.
- After remote completion, a separate local download stage can fail. The server book may already be ready even when the local state says `download_failed`; retrying that stage fetches the book rather than uploading the source again.

See [Troubleshooting](troubleshooting.md) for common `401`, `409`, `429`, storage, dispatcher, and missing-file cases.