# Monitoring and recovery notes

**Audience:** maintainers operating the deployed website. This is a scope statement and practical checklist, not a claim that an observability or backup system is configured.

## Available diagnostic sources

| Component | Where to investigate |
|---|---|
| Flask/Vercel request and startup failures | Vercel deployment/function logs |
| Remote PDF job dispatch and worker failures | GitHub Actions run for `Process Uploaded PDF`; `GET /api/jobs/<job_id>` event history |
| Database connection/schema initialization | Web or worker logs; the database provider console |
| Object-storage failures | Web/worker logs plus B2 bucket/object inspection |
| Client-side upload/reader errors | Browser developer console/network panel; avoid copying signed URLs or document contents into public tickets |

There is no health endpoint, metrics exporter, alert configuration, or central log aggregation defined in this repository.

## Recovery checklist

1. Identify the affected layer (web, database, B2, dispatcher, worker, or AI provider).
2. Preserve the job ID and relevant event/status messages; redact signed URLs, credentials, usernames where appropriate, and document text.
3. Check provider availability and environment-variable presence without printing secret values.
4. For PDF jobs, confirm whether the source object and worker checkpoint still exist before retrying. Retry reuses the job ID and may resume from saved progress.
5. For database incidents, use provider-supported point-in-time restore/backup procedures. Test restoration in a separate database before pointing the application at it.
6. For missing book assets, verify object keys and DB metadata. Do not manually delete prefixes unless the affected book/job is understood.

## Backup and retention requirements to configure externally

- Schedule PostgreSQL backups and document restore ownership/RPO/RTO with the database provider.
- Choose object-storage retention/versioning/lifecycle rules for source PDFs, generated images/covers, and resumable worker artifacts.
- Decide how long failed/cancelled source PDFs should remain available for retry.
- Test restore of both database records and their referenced object assets. A database-only backup may leave cover/image keys pointing to missing objects.

These requirements are not automated or validated by this codebase.
