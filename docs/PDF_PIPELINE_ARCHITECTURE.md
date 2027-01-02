# PDF Upload, Processing & Publishing Architecture

This document explains the end-to-end PDF workflow in **Nebab**. For the current website-wide map and configuration contract, see [System architecture](02-architecture/system-architecture.md) and [PDF processing](03-technical/pdf-processing.md); those guides are maintained against the current source.

---

## 1. High-Level System Containers

```mermaid
flowchart LR
    Browser["User Browser (Mobile / Desktop)"]
    Vercel["Vercel Flask App (Web & APIs)"]
    B2["Backblaze B2 (S3-Compatible Storage)"]
    Neon["Neon PostgreSQL (Database)"]
    GHA["GitHub Actions Worker (ubuntu-latest)"]
    Groq["Groq API (source formatting)"]
    Gemini["Gemini API (Amharic translation when needed)"]

    Browser -- "1. Request upload slot" --> Vercel
    Vercel -- "2. Create job & check quota" --> Neon
    Browser -- "3. Direct PUT (plan file-size limit)" --> B2
    Browser -- "4. Confirm upload & start" --> Vercel
    Vercel -- "5. workflow_dispatch (job_id)" --> GHA
    GHA -- "6. Download raw PDF" --> B2
    GHA -- "7. Extract metadata & structure source text" --> Groq
    GHA -- "8. Translate English-source chapters to Amharic when needed" --> Gemini
    GHA -- "9. Upload book assets" --> B2
    GHA -- "10. Save draft book & chapters" --> Neon
    Browser -- "11. Read / Edit / Asset proxy" --> Vercel
```

### Why This Split Exists
- The browser sends the PDF directly to object storage rather than routing the file through a Flask request. Long OCR/model work runs outside the web request lifecycle.
- **Backblaze B2** handles binary storage (raw PDFs temporarily during processing, and permanent WebP covers & inline figures) via direct browser pre-signed `PUT` and short-lived `302` signed `GET` URLs.
- **GitHub Actions** runs PDF extraction/OCR and provider-backed formatting asynchronously. The checked-in workflow has an 80-minute timeout; its `ubuntu-latest` runner hardware is not pinned by this repository.
- **Neon PostgreSQL** is the single source of truth for users, `pdf_jobs`, `books`, `book_chapters`, progress, and likes.

---

## 2. Step-by-Step Upload & Processing Sequence

```mermaid
sequenceDiagram
    actor User
    participant UI as Browser (/upload)
    participant Web as Flask API (Vercel)
    participant DB as Neon PostgreSQL
    participant B2 as Backblaze B2
    participant GHA as GitHub Actions Worker
    participant Groq as Groq source formatter
    participant Gemini as Gemini translation formatter

    User->>UI: Pick .pdf file
    UI->>UI: Validate extension, plan file-size limit, %PDF- header
    UI->>Web: POST /api/uploads/presign
    Web->>DB: Check active job and plan-specific 24h quota
    DB-->>Web: Quota OK, insert pdf_jobs (status='uploading')
    Web->>B2: Generate 15-min pre-signed PUT URL
    Web-->>UI: { job_id, upload_url, pdf_b2_key }

    UI->>B2: Direct PUT PDF bytes (progress 10% -> 90%)
    B2-->>UI: 200 OK

    UI->>Web: POST /api/uploads/<job_id>/start
    Web->>B2: head_object(pdf_b2_key)
    B2-->>Web: Exists
    Web->>DB: Update job -> 'queued' (5%)
    Web->>GHA: POST workflow_dispatch (inputs: job_id)
    Web-->>UI: 202 Accepted -> Redirect to /jobs/<job_id>

    GHA->>DB: Load job row
    GHA->>B2: Download uploads/<user>/<uuid>.pdf
    GHA->>GHA: Validate %PDF- & plan page limit (250 Standard, 400 Pro; admin unlimited)
    GHA->>DB: Update job -> 'extracting' (15%)
    GHA->>GHA: Classify PDF; extract scanned books as OCR text or retain native-PDF visuals
    GHA->>DB: Update job -> 'formatting' (50%, page_count, is_scanned)
    GHA->>Groq: Infer metadata and structure source-text chunks
    GHA->>Gemini: Translate English-source chapter content to Amharic when applicable
    GHA->>GHA: Accumulate unfinished chapter tails & persist closed chapters progressively
    GHA->>DB: Check job not cancelled; update 'formatting' (85%)
    GHA->>B2: Upload books/<slug>/cover.webp & books/<slug>/images/*.webp
    GHA->>DB: Create 'draft' book & sanitized chapters
    GHA->>B2: Delete temporary uploads/<user>/<uuid>.pdf
    GHA->>DB: Update job -> 'completed' (100%, book_slug)
```

---

## 3. Detailed Stage Breakdown

### Stage 1: Client-Side Validation & Upload Slot (`app/static/js/upload.js`, `POST /api/uploads/presign`)
1. The browser verifies:
   - File extension ends with `.pdf`
   - File size is within the account's plan limit: Standard `25 MiB`, Pro `50 MiB`; administrators have no cap
   - First 5 bytes equal `%PDF-` (using `FileReader` on `file.slice(0, 5)`).
2. `POST /api/uploads/presign` (authenticated users only; guests get `401`) validates `filename`, `content_type == "application/pdf"`, `file_size_bytes`, and optional 64-char hex `sha256`.
3. `PdfJobRepository` (`app/services/pdf_jobs.py`) enforces per-account limits before issuing an upload URL:
   - **Standard users:** Maximum **1 active job** (`uploading`, `queued`, `extracting`, `formatting`, or `cancelling` -> `409 Conflict`) and **2 eligible jobs per rolling 24 hours** (`429 Too Many Requests`), plus the 25 MiB and 250-page caps.
   - **Pro users:** Maximum **1 active job** and **10 eligible jobs per rolling 24 hours**, plus 50 MiB and 400-page caps.
   - **Admins** (`ADMIN_USERNAMES` env var or `users.role == 'admin'`): Bypass all upload limits.
4. A row is created in `pdf_jobs` with `status = 'uploading'`, `progress_percent = 0`, and `pdf_b2_key = 'uploads/<username>/<uuid>.pdf'`.
5. `B2StorageService.create_presigned_upload_url()` signs a `15-minute` (`900s`) S3v4 `PUT` URL. If signing fails, the job is marked `failed` immediately so the user is not stuck.

### Stage 2: Direct Upload to Backblaze B2 (`XMLHttpRequest PUT`)
1. The browser uploads the PDF bytes straight to Backblaze B2 using the pre-signed `PUT` URL (`Content-Type: application/pdf`) and drives the UI progress bar (`10% -> 90%`).
2. Configure the B2 bucket's CORS policy to allow the deployed website origin to make the required browser requests (`PUT`, and the relevant `GET`/`HEAD` methods). Add localhost origins for local browser uploads. The application does not apply this bucket policy automatically.

### Stage 3: Verification & GitHub Actions Dispatch (`POST /api/uploads/<job_id>/start`)
1. Confirms the caller owns the job (or is admin; otherwise `404`) and the job is still in `uploading` (`409` otherwise).
2. Calls `B2StorageService.object_exists(pdf_b2_key)` (`S3 HeadObject`) to ensure the PDF actually reached B2 (`400` if missing).
3. Updates `pdf_jobs` to `status = 'queued'`, `progress_percent = 5`.
4. `GitHubActionsDispatcher` (`app/services/dispatcher.py`) sends a `POST` request (`15s` timeout) to GitHub's `workflow_dispatch` endpoint for `.github/workflows/process-pdf.yml` with `inputs: { "job_id": "<job_id>" }`.
   - If GitHub configuration (`GITHUB_ACTIONS_TOKEN`, `GITHUB_REPO`) or the HTTP call fails, the job is marked `failed` and returns `503`/`502`.
   - On `202 Accepted`, the browser redirects to `/jobs/<job_id>`.

### Stage 4: Background Extraction & OCR (`worker/run_job.py`, `worker/pdf_pipeline.py`)
GitHub Actions (`ubuntu-latest`, 80-minute timeout) installs `tesseract-ocr`, `tesseract-ocr-amh`, `pymupdf`, `pillow`, `pytesseract`, and runs `python -m worker.run_job --job-id <job_id>`:
1. **Cancellation check:** If the user cancelled the job while queued, the worker aborts with `JOB_CANCELLED`.
2. **Download & Boundary Check:** Downloads `uploads/<username>/<uuid>.pdf` from B2 into a temporary directory, verifies the `%PDF-` header, opens with PyMuPDF (`fitz`), and enforces `1 <= page_count <= 250` (`PdfJobRepository.MAX_PAGES`, bypassed for admins).
3. **Cover Rendering:** Renders page 1 at `150 DPI` and converts it to WebP (`max_side=900, quality=85`).
4. **Layout, Figure & OCR Extraction (`worker/pdf_extraction/pdf_extractor.py`):**
   - Samples up to 60 pages to classify the whole PDF as predominantly scanned or native/mixed; detects body font, heading sizes, recurring decorative images, columns, and reading order (recursive XY-cut).
   - Separates margin asides cleanly outside paragraphs.
   - Merges touching raster images and vector drawings into composite diagrams and saves them in `images/`.
   - For predominantly scanned PDFs, OCRs page scans and text-bearing figures, sends extracted text to the formatter/translation providers, and does not persist extracted visual assets in the default text-only mode. Unreadable visual regions are marked in Markdown for review.
   - For native or mixed PDFs, keeps the existing inline visual extraction and converts retained figures to `.webp` (`max_side=1400, quality=82`) with a `filename_map` (`original_name -> final_name.webp`).
   - The worker defaults to `PDF_SCANNED_DOCUMENT_MODE=text_only`. Set it to `preserve_visuals` to retain visuals for scanned PDFs. `PDF_SCANNED_PAGE_RATIO_THRESHOLD` controls the sampled-page ratio used for classification and defaults to `0.60`.

### Stage 5: Source Formatting, Translation & Chapter Building (`worker/stages/`, `worker/prompts/`, `worker/providers/`, `worker/chapters/chapter_builder.py`)
1. The current worker selects Groq for source-text formatting and uses Gemini for Amharic translation when the source is not Amharic. Provider model names and retry behavior are configurable; see [Configuration reference](05-development/configuration.md).
2. The worker splits extracted Markdown into page-aware chunks and processes them sequentially. Chapter contracts/validation and accumulation preserve chapter boundaries and persist closed chapters progressively. The detailed resume implementation may evolve; see [PDF processing](03-technical/pdf-processing.md) for the current high-level behavior.
3. Provider-specific retries and chapter validation are separate concerns. The worker emits stage/event diagnostics; avoid logging uploaded document text or secrets.
3. **Asset Link Rewriting:**
   - `ChapterBuilder.build_slug()` creates a unique URL-safe slug from `title_en`.
   - `ChapterBuilder.rewrite_asset_urls()` maps each valid extracted image in `filename_map` to `/api/books/<slug>/assets/<webp_name>` and strips any placeholder image links (such as hallucinated `image_path.jpg`) that do not exist in `filename_map`.

### Stage 6: Persistence & Cleanup (`85% -> 100%`, `completed`)
1. Re-checks `_ensure_not_cancelled(job_id)` so cancelled jobs never produce orphan books.
2. Uploads `books/<slug>/cover.webp` and every `books/<slug>/images/*.webp` to Backblaze B2.
3. Calls `DatabaseBookRepository.create_book(..., status='draft')` and `upsert_chapters()` — rendering Markdown to HTML (`render_markdown`) and sanitizing HTML with `bleach` while computing `word_count` and `reading_seconds`.
4. Deletes the temporary source PDF (`uploads/<username>/<uuid>.pdf`) from Backblaze B2 so free storage is not wasted.
5. Updates `pdf_jobs` to `status = 'completed'`, `progress_percent = 100`, `book_slug = slug`, `stage_message = 'Ready for draft review'`.
   - Any unhandled exception updates `pdf_jobs` to `status = 'failed'` with `error_message` truncated to `1000` chars.

---

## 4. Job Tracking, Cancel, Retry & Site-Wide Notifications
- **Job Tracker (`/jobs/<job_id>`):** Polls `GET /api/jobs/<job_id>` while the job is active and renders terminal outcomes (`completed`, `failed`, or `cancelled`).
- **Site-Wide Notifications (`GET /api/jobs/notifications` + `platform.js`):**
  - Only active for signed-in users; polls every `8s` only while `has_active` is `true`.
  - Inspects the latest job (`jobs[0]`): automatically marks it dismissed in `localStorage` (`nebab_dismissed_jobs_v2`) if the user is already viewing `/jobs/<job_id>` or `/books/<book_slug>*`; otherwise shows `#job-global-banner` once until clicked or dismissed.
- **Cancel (`POST /api/jobs/<job_id>/cancel`):** Allowed only for active jobs (`uploading`, `queued`, `extracting`, `formatting`, `cancelling`). The job enters `cancelling` and becomes `cancelled` only after the dispatcher/worker confirms that processing stopped.
- **Retry (`POST /api/jobs/<job_id>/retry`):** Allowed for `failed` or `cancelled` jobs when the source PDF still exists and limits allow it; re-queues the same `job_id` and dispatches processing again.

---

## 5. Privacy, Asset Proxy, Draft Editing, Moderation & Deletion

### Visibility & Access Control (`BookAccessPolicy` in `app/services/book_repository.py`)
| Book Status | Visible To | Who Can Edit / Delete | Appears in `/` & `/books` Catalog? |
|---|---|---|---|
| `draft` | Owner + Admin | Owner + Admin | Only for Owner & Admin |
| `pending_approval` | Owner + Admin | Owner + Admin | Only for Owner & Admin |
| `rejected` | Owner + Admin | Owner + Admin | Only for Owner & Admin |
| `public` | Everyone | Owner + Admin | Everyone |

### Protected Asset & Cover Proxy (`app/web/assets.py`)
- Both `GET /books/<slug>/cover` and `GET /api/books/<slug>/assets/<filename>`:
  1. Check `BookService.get_book(slug, viewer_username, is_admin)` — returns `404` if the caller cannot view that book.
  2. Validate `filename` strictly against `^[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.(?:webp|png|jpe?g)$` (`400` on traversal or disallowed extensions).
  3. Redirect (`302`) to a `1-hour` pre-signed B2 GET URL with `Cache-Control: private, max-age=300` for non-public books and `public, max-age=3600` for public books.

### Inline WYSIWYG Draft Editor & Moderation (`/books/<slug>/edit`, `/admin/moderation`)
- `/books/<slug>/edit` reuses the reader edge sidebar, top bar, `.book-hero` metadata card, and `.law-article` / `.law-body` typography.
- Edits are saved in one click via `PATCH /api/books/<slug>/metadata` and `PUT /api/books/<slug>/chapters/<id>` (serializing inline HTML edits back to Markdown via `domToMarkdown()`).
- **Submit for Public Review (`POST /api/books/<slug>/submit-review`)** moves the book to `pending_approval`.
- **Admin Moderation (`GET /admin/moderation`, `POST /api/admin/books/<slug>/moderate`)** lets admins approve (`public`) or reject (`rejected` with a mandatory `reason`).

### Full Book Deletion (`DELETE /api/books/<slug>`)
When an owner or admin deletes a book:
1. Objects under `books/<slug>/` and the source/checkpoint objects for associated jobs are deleted through the selected storage adapter.
2. Associated `pdf_jobs` rows are marked `book_deleted = 1`; active jobs are moved to a cancelled state and the stage message is updated. Job rows retain their identifiers for history, but are omitted from the user's recent-job list and excluded from quota counting.
3. The row in `books` and its chapter/related database records are deleted by the repository.

---

## 6. Storage & Key Layout Summary

### Backblaze B2 Object Keys
- Temporary upload: `uploads/<username>/<uuid>.pdf` (deleted on successful completion)
- Book cover: `books/<slug>/cover.webp`
- Extracted figures: `books/<slug>/images/<filename>.webp`

### Environment Variables & Secrets
- **Vercel Web App:** `NEON_DB`, `SECRET_KEY`, `S3_BUCKET`, `S3_ENDPOINT_URL`, `S3_REGION`, `ACCESS_KEY_ID`, `SECRET_ACCESS_KEY`, `GITHUB_ACTIONS_TOKEN`, `GITHUB_REPO`, `ADMIN_USERNAMES` (optional `GITHUB_PDF_WORKFLOW`, `GITHUB_WORKFLOW_REF`).
- **GitHub Actions Worker:** `NEON_DB`, the five S3/B2 settings, `GROQ_API_KEY` and optional `GROQ_API1_KEY`..`GROQ_API10_KEY`, `GEMINI_API_KEY` and optional `API1_KEY`..`API12_KEY`; optional model/retry settings are listed in the checked-in workflow and [Configuration reference](05-development/configuration.md).
