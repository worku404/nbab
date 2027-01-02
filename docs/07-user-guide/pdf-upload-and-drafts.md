# PDF upload and draft guide

**Audience:** signed-in contributors and site administrators.

## Before you upload

- Sign in; PDF uploads require an account.
- Select a `.pdf` within your plan's limit. Standard allows up to 25 MiB and 250 pages; Pro allows up to 50 MiB and 400 pages. The browser checks the file extension, size, and `%PDF-` header before upload.
- Standard accounts may create two eligible jobs per rolling 24 hours; Pro accounts may create ten. Both plans allow one active job at a time. Administrators bypass upload limits.
- Use `/summarize` (or the **Summarize book instead** button on `/upload` and mobile) to generate a new book where each chapter is condensed into key takeaways with on-demand GitHub callouts.
- Only **Amharic** and **English** books are supported. The worker detects the language automatically and rejects PDFs that are neither Amharic nor English.
- The upload page shows the remaining 24-hour quota for your plan. Pro limits are 10 uploads per rolling 24 hours, 50 MiB, and 400 pages per PDF.

## Upload and monitor

1. Open `/upload` and choose a PDF.
2. Start the upload. The browser requests an upload slot, sends the PDF directly to the configured remote storage or local storage, then asks the app to start processing.
3. The site opens a job status page. It displays the current stage, progress estimate, event history, and any chapters already available.
4. Keep the page/link if you need to return. You can cancel an active job, or retry a failed/cancelled job if the source PDF remains available and the current limits permit it.

In the hosted remote path, the file is stored in Backblaze B2 and processing runs in GitHub Actions. In local mode, the app writes to the configured local storage root and starts a worker process on the same computer.

## Review your private draft

When processing succeeds, the worker creates a database-backed book in private draft status. Use the job status links or your book page to:

- Preview the book as a reader.
- Edit title, author, bilingual descriptions, cover, chapter titles, and chapter Markdown.
- Review OCR/formatting, chapter order, missing text, and language completeness before publishing.
- Delete a chapter or the full book if needed.

Only the owner and an administrator can view/edit a non-public database book. Filesystem catalog books are not editable through this workflow.

## Request public review

1. Finish editing and verify the preview in all available languages.
2. Submit the book for review. Its status changes to `pending_approval`.
3. An administrator can preview/edit the book, then approve and publish it or reject it with a required reason.
4. Rejected books remain private to their owner/admin and can be corrected and submitted again.

Submission is not automatic publication; an administrator's approval is required.

## Administrator review

Administrators are configured through `ADMIN_USERNAMES` and/or a database user role of `admin`.

- `/admin/moderation` lists books awaiting review.
- Preview the public-facing book and check metadata, cover, chapter sequence, OCR artifacts, and language variants.
- Approve to make the book public, or reject with a clear reason the owner can act on.
- `/admin/books` lists database-backed books for management.

## Data handling note

A remote upload sends the PDF to configured object storage and the worker processes extracted text through configured Groq/Gemini APIs. Successful jobs delete the temporary source PDF after completion; failed/cancelled jobs may retain it so retry is possible. The repository does not define an automatic source-file retention/expiry policy for every terminal state. Upload only documents you are authorized to process and follow the site's applicable privacy policy.
