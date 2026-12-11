# Development setup

**Audience:** contributors and maintainers. Commands below use PowerShell on Windows; equivalent shell commands are noted where useful.

## Requirements

- Python 3.11 or newer.
- Git.
- A virtual environment is recommended.
- For the basic website, install the root `requirements.txt` only.
- For PDF-worker development, also install `worker/requirements.txt` and install the Tesseract OCR engine with English and Amharic language data on the machine. The GitHub Actions workflow installs the Linux OCR packages itself; a local machine must provide its own installation.

## Install and run the basic website

```powershell
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
$env:SECRET_KEY = "replace-with-a-long-random-development-secret"
$env:FLASK_APP = "app"
flask run
```

Open <http://127.0.0.1:5000/>. macOS/Linux activation is `source .venv/bin/activate`; set environment variables using that shell's syntax.

Without `NEON_DB` or `DATABASE_URL`, the default web runtime uses a local SQLite database. This is convenient for development but not a durable hosted database. Configure PostgreSQL for shared/persistent state. The default `PDF_RUNTIME` is `remote`; browsing does not need the remote storage credentials, but PDF upload/processing does.

## Configure local PDF processing

To process a PDF on the development machine, explicitly use the local runtime:

1. Create `.env.local` from `.env.local.example` if that sample is available in your checkout. Never copy a real `.env` file into source control.
2. Set `PDF_RUNTIME=local`, a strong `SECRET_KEY`, an absolute `LOCAL_DATABASE_PATH`, and an absolute `LOCAL_STORAGE_ROOT`. The database file must not be inside the storage root.
3. Configure Groq and Gemini provider keys needed by the selected source-language flow. See [Configuration reference](configuration.md).
4. Install root dependencies, worker dependencies, Tesseract, and both OCR language packs.
5. Start the website with:

   ```powershell
   python local_dev.py
   ```

The app starts at `127.0.0.1:5000`. Local dispatch launches `python -m worker.run_job --job-id ...` as a child process. The worker inherits the web process environment. `flask run` alone does not load `.env.local`; `local_dev.py` is the helper that reads it.

## Run one worker job manually

When a valid job row and source file already exist in the configured database/storage, run:

```powershell
python -m worker.run_job --job-id <JOB_ID>
```

Use the same runtime and environment as the web app. This command is not a substitute for creating an upload job through the site.

## Useful commands

```powershell
python -m pytest tests -v
python -m pytest tests/test_books.py tests/test_routes.py -v
python -m worker.run_job --help
```

For tests, fixtures create temporary SQLite files and mock content. Most tests do not require credentials for real external APIs; do not run integration work against production credentials unless you intend to modify production data. Use `tests/` explicitly: a standalone test-like file under `scratch/` may be discovered by an unscoped pytest invocation and requires optional dependencies.

## Verify your environment

- `flask run` serves the home page locally.
- The database is created/initialized on first request that checks availability.
- Register a throwaway account to exercise cookie-session functionality.
- The PDF upload page may render without remote credentials, but starting a remote upload requires B2 and GitHub Actions configuration.
- For local uploads, confirm `PDF_RUNTIME=local` and required local paths before starting the app.

See [Testing and change workflow](testing-and-changes.md), [Configuration reference](configuration.md), and [Troubleshooting](../06-operations/troubleshooting.md).
