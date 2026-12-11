# Project overview

**Audience:** developers, maintainers, site operators, and readers learning how the website behaves.

## Purpose

Nebab is a bilingual reading platform. Its central experience is a distraction-reduced book reader backed by a catalog. Public books are readable without an account; accounts add saved reading state and allow book contributions through the PDF-to-draft workflow.

The deployed website is a Python/Flask application. `flutterApp/` is a separate client and is outside this documentation's scope.

## Main capabilities

### Reading and catalog

- Home page recommendations and, for signed-in readers, recently read books.
- Paginated book catalog and book overview pages.
- One reader for filesystem JSON books, filesystem Markdown books, and database-backed Markdown books.
- Reader options include Amharic/English UI language, available chapter-language switching, appearance controls, chapter navigation, sharing, and audio controls where audio is available.
- Readers can enroll, save completed chapters, and like a book or chapter when signed in.

### Account and contribution features

- Registration and login use Flask's signed cookie session. Passwords are stored as Werkzeug password hashes.
- Signed-in users can upload a PDF, view a job's progress, cancel/retry eligible jobs, edit a resulting database-backed draft, and submit it for review.
- A configured administrator can view all database books and approve or reject books awaiting review.

### Audio and assets

- Reader audio routes look up a pre-generated audio file using a SHA-256 hash of the section body. A missing cache entry returns an unavailable response; a web request does not call a TTS provider.
- Remote background music and protected book assets are served through object-storage URLs. The local PDF runtime uses local storage instead.

## Current filesystem catalog

The app scans `books/` for folders with `book.json`. The manifests checked into this repository describe:

| Slug | Format | Languages | Manifest chapter totals |
|---|---|---|---|
| `the-48-laws-of-power` | `sections_json` | `am`, `en` | English 48; Amharic 40 populated (the manifest also contains IDs through 48) |
| `how-to-win-friends-and-influence-people` | `markdown` | `am` | 30 |
| `rich-dad-poor-dad` | `markdown` | `am` | 9 |
| `how-to-develop-self-confidence` | `markdown` | `am` | 12 |

Uploaded or edited books are database records and do not need a filesystem `book.json`.

## System boundary

Inside this repository:

- Flask pages, API routes, reader/editor UI, and service layer.
- SQLite/PostgreSQL schema initialization and repositories.
- Filesystem book content and pre-generated local audio cache.
- A command-line PDF worker and one GitHub Actions workflow that can run it.

External dependencies used by configured paths:

- Neon/PostgreSQL for hosted persistent data.
- Backblaze B2 (S3-compatible API) for hosted uploads and assets.
- GitHub Actions for remote asynchronous PDF processing.
- Groq and Gemini APIs for the worker's text processing/translation.
- Tesseract OCR installed on the worker host.
- Vercel for the deployed web entry point.

These integrations are not all needed to browse the built-in catalog locally. Their credentials and provider-side setup are needed for the corresponding production workflow.

## Known boundaries and caveats

- The web application defaults to `PDF_RUNTIME=remote`; selecting the local PDF workflow is an explicit configuration step.
- SQLite under a serverless `/tmp` directory is not a durable production database. Configure PostgreSQL for deployed user state.
- The code provides schema initialization and migrations, but a full backup/restore or monitoring runbook is not implemented in the repository.
- The audio generation utility is separate from reader serving, and the repository currently has no checked-in `generate-audio` GitHub Actions workflow.
- `VERSION_2_ROADMAP.md` is a planning document. Check code and the API reference before treating a roadmap item as available.

## Further reading

- [System architecture](../02-architecture/system-architecture.md)
- [Feature and module map](../02-architecture/system-architecture.md#module-map)
- [Data model](../03-technical/data-model.md)
- [HTTP API reference](../04-api/api-reference.md)
- [Local and remote configuration](../05-development/configuration.md)
