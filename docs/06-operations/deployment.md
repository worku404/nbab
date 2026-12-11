# Deployment guide

**Audience:** site operators. This describes the repository's checked-in Vercel and GitHub Actions configuration; provider-side setup must be completed separately.

## Web application deployment

`vercel.json` configures the `@vercel/python` runtime for `api/index.py` and routes all paths to it. `api/index.py` imports `create_app()` and exposes the Flask application as `app`.

Typical deployment sequence:

1. Connect the repository to the Vercel project and deploy the intended Git branch.
2. Configure a persistent PostgreSQL database and set `NEON_DB` (or `DATABASE_URL`) in the Vercel project environment.
3. Set a unique strong `SECRET_KEY` and `SESSION_COOKIE_SECURE=true`.
4. Deploy and inspect Vercel logs for startup/import and database initialization errors.
5. Smoke-test `/`, `/books`, a public reader route, login/register with a test account, and catalog APIs.

Do not rely on the code's `/tmp/likes.sqlite3` fallback for production. Serverless local files are not a durable shared database.

## PDF and uploaded-asset deployment

The web application's PDF upload features need all of the following:

### Storage provider

- Configure `S3_BUCKET`, `S3_ENDPOINT_URL`, `S3_REGION`, `ACCESS_KEY_ID`, and `SECRET_ACCESS_KEY` in the web app and GitHub Actions repository secrets.
- Configure bucket CORS for the production website origin so the browser can upload using the signed URL. Add localhost origins only when needed for development.
- The application uses short-lived signed upload/download URLs. Keep buckets and credentials private; do not make user PDFs publicly readable.

### GitHub Actions dispatcher

Configure `GITHUB_ACTIONS_TOKEN`, `GITHUB_REPO`, and optionally `GITHUB_PDF_WORKFLOW` / `GITHUB_WORKFLOW_REF` in Vercel. The default workflow filename is `process-pdf.yml`; the default ref is `main`.

The checked-in `.github/workflows/process-pdf.yml` uses `workflow_dispatch` with a `job_id` input, installs worker dependencies and English/Amharic Tesseract packages, then runs `python -m worker.run_job --job-id ...`. It has a 45-minute job timeout. Configure its repository secrets for `NEON_DB`, storage, Groq, and Gemini. The workflow's secrets list is the exact source for what the currently checked-in workflow passes.

The repository has no checked-in CI workflow for tests and no checked-in scheduled audio generation workflow.

## Runtime mode selection

- **Hosted web/PDF mode:** `PDF_RUNTIME=remote` (default), persistent PostgreSQL, B2, and GitHub Actions dispatcher.
- **Local PDF mode:** `PDF_RUNTIME=local`, local SQLite path, local storage path, and a child process on the same machine. Do not deploy local mode to Vercel; its local filesystem is ephemeral and not shared between functions.

See [Configuration reference](../05-development/configuration.md) for the complete variable list and [Development setup](../05-development/setup.md) for local commands.

## Schema initialization and release checks

The first database availability check initializes tables and applies marker-tracked schema upgrades. The repository does not include a standalone migration command. Before a production deploy that changes `app/services/db.py`:

1. Back up the production database using the database provider's supported mechanism.
2. Test initialization against a disposable database using both SQLite and PostgreSQL-compatible behavior where possible.
3. Deploy and check application logs/route smoke tests.
4. Verify account login, book list, and an already existing record after the deploy.

## Storage, backups, and retention

- Successful PDF jobs delete their temporary source object after processing; failed/cancelled jobs may retain source files to support retry.
- Book assets are kept in object storage and referenced by database keys.
- The repository does not define scheduled database backups, restore procedures, object-storage lifecycle/retention rules, or a formal incident response. Configure and test these through the relevant providers before production use.
- Deleting a database-backed book invokes application cleanup for its book objects and related job keys. This is a destructive operation; verify ownership, storage credentials, and backup posture first.

## Post-deploy smoke test

- [ ] Home/catalog render and built-in book reader loads.
- [ ] Database-backed session persists across requests.
- [ ] `SECRET_KEY` remains stable and secure cookie flags are set over HTTPS.
- [ ] Remote cover/assets resolve from B2.
- [ ] Upload page is available to a test account.
- [ ] A disposable small PDF can be uploaded and the workflow receives the expected job ID.
- [ ] Job events/status update, and a successful job creates an editable private draft.
- [ ] Admin can approve/reject a test submission.
- [ ] Vercel and GitHub Actions logs contain no leaked credentials or user document text.
