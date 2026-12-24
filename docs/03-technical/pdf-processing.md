# PDF processing workflow

**Audience:** developers and operators configuring or debugging PDF uploads. This is a current-code overview; see the linked detailed pipeline documents for implementation history and deeper worker internals.

## Components

- Browser upload UI: `app/templates/upload.html`, `app/static/js/upload.js`.
- Upload API: `app/mobile/uploads.py`.
- Upload/status web routes: `app/web/uploads.py` (`/upload`, `/summarize`, `/jobs/<job_id>`, `/api/jobs/*`).
- Job state, quota, processing modes (`ProcessingMode`), and event history: `app/services/pdf_jobs.py` and `app/services/db/`.
- Remote storage: `app/services/storage.py` (S3-compatible Backblaze B2).
- Local storage: `app/services/local_storage.py`.
- Dispatcher: `app/services/dispatcher.py` (GitHub Actions remotely or a child process locally).
- Worker command: `python -m worker.run_job --job-id <UUID>`.
- Worker orchestrators and modular packages: `worker/pdf_pipeline.py`, `worker/pdf_job_resume.py`, `worker/stages/` (`s1`–`s8` + `events.py`), `worker/prompts/` (`schemas`, `policies`, `summarization`, `builders`), `worker/providers/` (shared key pools & JSON utilities), and supporting `worker/` modules.
- Remote workflow: `.github/workflows/process-pdf.yml` (`timeout-minutes: 80`).

## Upload sequence

1. The browser checks the `.pdf` extension, nonzero file size, 25 MiB maximum (skipped for admins), and `%PDF-` header.
2. `POST /api/uploads/presign` creates a job in `uploading` with `processing_mode` (`standard` or `summarize`), checks account limits, and returns an upload URL (`max_size_bytes: null` for admins).
3. The browser PUTs the bytes directly to the upload destination. In remote mode that is the configured B2 bucket; in local mode it is the local storage route.
4. `POST /api/uploads/<job_id>/start` verifies the uploaded object, marks the job queued, and invokes the configured dispatcher.
5. The worker downloads the PDF, checks page count (maximum 250 for non-admins), extracts text/layout and performs Tesseract OCR as needed.
6. It detects/validates chapter structure, saves progressive artifacts/checkpoints, and formats content (standard cleanup or per-chapter summarization). English-source jobs also run the Amharic translation path; Amharic-source jobs do not request a second Amharic translation.
7. The worker saves a database-backed draft and assets, removes the temporary source PDF after successful processing, and marks the job completed.

Regular users are limited to one active job and two non-failed, non-deleted jobs in a rolling 24-hour window. Administrators bypass the file-size, page-count, active-job, and daily limits. Non-admin uploads over 25 MiB are rejected. The worker's 250-page limit is separate and can only be verified after upload.

## Job states and retry/cancel

Statuses are `uploading`, `queued`, `extracting`, `formatting`, `cancelling`, `cancelled`, `completed`, and `failed`. The progress percentage and stage message are user-facing estimates, not a precise measure of remaining wall-clock time.

- A cancellation request sets `cancelling`. The dispatcher/worker must confirm stopping before the job becomes `cancelled`.
- Retry is accepted only for failed or cancelled jobs and requires the source PDF to still exist. It reuses the same job ID and can resume from persisted artifacts/checkpoints.
- Job events are stored in `pdf_job_events` and exposed as a paginated/incremental sequence by the status API.
- Job ownership is checked on status, cancel, retry, presign refresh, and start; administrators may access other users' jobs.

## Source language and providers

The upload UI offers `auto`, `en`, and `am` source-language choices. The worker uses Groq to structure extracted source text. When the source is not Amharic, the bilingual path uses Gemini to create Amharic chapter content. The current upload API does not accept a client-selected `translate_to_amharic=true`; language processing is selected from the source-language path.

The GitHub workflow installs Python dependencies and English/Amharic Tesseract packages. It supplies database, B2, Groq, and Gemini secrets to the worker. For local processing, install `worker/requirements.txt` and the platform's Tesseract engine/language data yourself.

## Remote versus local execution

| Mode | Database | PDF object storage | Dispatcher |
|---|---|---|---|
| `remote` (default) | PostgreSQL recommended (`NEON_DB` or `DATABASE_URL`) | B2/S3-compatible | GitHub Actions `workflow_dispatch` |
| `local` | SQLite at `LOCAL_DATABASE_PATH` | `LOCAL_STORAGE_ROOT` | Child process on the development machine |

Local mode requires `PDF_RUNTIME=local`, `LOCAL_DATABASE_PATH`, `LOCAL_STORAGE_ROOT`, and a non-empty `SECRET_KEY`. The database file must be outside the local storage root. Start the web app with `python local_dev.py` after configuring `.env.local`. The local worker inherits the environment of the web process.

## Failure investigation

1. Check the job page and `GET /api/jobs/<job_id>` for status, stage, error, and event history.
2. In remote mode, locate the matching run in the repository's `Process Uploaded PDF` GitHub Actions workflow and inspect its logs.
3. Check the web deployment logs for dispatch, storage, and database errors.
4. Verify the PDF still exists under the job's source object key before retrying.
5. Check Tesseract language installation, worker dependency versions, provider configuration/quota, and database/storage connectivity.

Never paste source PDFs, secrets, or raw provider credentials into issues or logs. Provider prompts and uploaded text may contain private user content.

## Related documents

- [Detailed PDF pipeline architecture](../PDF_PIPELINE_ARCHITECTURE.md)
- [PDF pipeline engineering learning guide](../PDF_PIPELINE_LEARNING_GUIDE.md)
- [Data model](data-model.md)
- [Configuration reference](../05-development/configuration.md)
- [Deployment guide](../06-operations/deployment.md)
