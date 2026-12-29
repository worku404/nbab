# Nebab Reading Platform (ንባብ)

**Live site:** [nbab.vercel.app](https://nbab.vercel.app/)

Nebab is a mobile-first Amharic/English reading platform built around a Flask website and a native Flutter Android client. The website serves the public catalog and reader, account features, and an optional PDF-to-draft publishing workflow. The Flutter app reuses the website's session-authenticated APIs and adds device-local reading, downloads, editing, and PDF upload workflows. Both parts are documented; see the [project documentation index](docs/README.md).

## Current website status

The feature list below describes what is implemented in this repository. The live-site link is the configured deployment URL; this README does not monitor uptime or verify which revision is currently deployed.

## What the website does

- Browse public books and read available chapters without an account.
- Register or sign in to save enrollment, last-read chapter, completion progress, and likes.
- Read built-in filesystem books and database-backed books using the same reader.
- Upload a PDF to create a private draft book (standard cleanup or per-chapter `/summarize` mode), monitor processing, edit the draft, and request public review.
- Let configured administrators review submitted books, approve or reject them, and manage Pro account access.
- Serve pre-generated audio where a matching cache file exists. Audio is not synthesized during a reader request.

The checked-in catalog currently includes four filesystem book manifests:

| Slug | Format | Available language(s) in the manifest |
|---|---|---|
| `the-48-laws-of-power` | JSON sections | Amharic, English |
| `how-to-win-friends-and-influence-people` | Markdown chapters | Amharic |
| `rich-dad-poor-dad` | Markdown chapters | Amharic |
| `how-to-develop-self-confidence` | Markdown chapters | Amharic |

For The 48 Laws of Power, the manifest reports 48 English chapters and 40 Amharic chapters with content. Language availability is per book; a title being bilingual does not mean every book has both translations.

## Technology at a glance

- **Web application:** Python 3.11+, Flask, Jinja templates, browser JavaScript, CSS.
- **Persistence:** SQLite for local/default development; PostgreSQL when `NEON_DB` or `DATABASE_URL` is configured.
- **Object storage:** Backblaze B2 through its S3-compatible API for remote PDF and book assets; a filesystem adapter is available for the explicitly selected local PDF runtime.
- **PDF worker:** PyMuPDF, Pillow, and Tesseract OCR; Gemini handles metadata and native Amharic cleanup, Groq structures English source text for bilingual jobs, and Gemini translates those chapters. Automatically detected jobs start with Gemini and use Groq for source structuring only after English is identified.
- **Hosting:** `vercel.json` routes requests to the Flask WSGI application in `api/index.py`.
- **Android client:** Flutter/Dart in `flutterApp/`, calling the same Flask API with session-cookie authentication and maintaining its own device-local SQLite/file cache; see the [Flutter docs](docs/08-flutter/README.md).

## Run the website locally

The basic run mode is suitable for browsing and working on the server-rendered website. It uses the repository's local SQLite fallback unless a database URL is configured. Remote object storage and the PDF worker require additional configuration; see the guides below.

```powershell
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:SECRET_KEY = "replace-with-a-long-random-development-secret"
$env:FLASK_APP = "app"
flask run
```

Open <http://127.0.0.1:5000/>. For PDF processing on the same machine, use the dedicated local runtime instructions in [Development setup](docs/05-development/setup.md); do not assume the default web mode also starts a local PDF worker.

Run the maintained tests under `tests/` with:

```powershell
python -m pytest tests -v
```

The repository also contains a standalone test-like file under `scratch/`; the root-level `python -m pytest -v` may collect it and require optional dependencies not listed in the website requirements.

## Documentation

Start at the [documentation index](docs/README.md). It links to the project overview, website architecture, data model, API, development, operations, and user guides, plus the complete [Flutter Android client guide](docs/08-flutter/README.md). The detailed [PDF pipeline architecture](docs/PDF_PIPELINE_ARCHITECTURE.md) and [PDF engineering guide](docs/PDF_PIPELINE_LEARNING_GUIDE.md) cover the worker in more depth.

## Repository map

```text
api/                 Vercel WSGI entry point
app/                 Flask app factory, templates, static assets
app/web/             Feature-scoped `main` blueprint modules (catalog, reader, auth, engagement, uploads, editor, admin, assets, helpers)
app/mobile/          Versioned JSON routes, announcements/telemetry, and upload API routes
app/services/        Books, access policy, draft editor, auth, storage, PDF jobs, likes, TTS, and `db/` (connection, schema, migrations)
books/               Filesystem book manifests and Markdown chapters
data/                Legacy/flagship bilingual section JSON
worker/              PDF worker entry point, `stages/` (`s1`–`s8`), `prompts/`, `providers/`, and provider clients
scripts/             Content maintenance/import scripts
tests/               Pytest unit and integration tests
docs/                Website, backend, worker, and Flutter documentation
flutterApp/          Native Android client using Flask APIs
```

## Key implementation notes

- `app/__init__.py` is the application factory and registers the website and mobile JSON blueprints.
- Database tables and idempotent schema upgrades are initialized by `DatabaseService` on first connection.
- Built-in books are discovered from `books/<folder>/book.json`; uploaded books are stored in the database.
- The only checked-in GitHub Actions workflow is `.github/workflows/process-pdf.yml`, which is manually dispatched for PDF jobs. There is no checked-in scheduled audio-generation workflow.
- Do not commit `.env`, `.env.local`, API keys, database URLs, or other credentials.
