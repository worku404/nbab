# Repository Instructions for AI Agents

These instructions apply to the whole repository. Read this file before changing code. If a nested directory has its own `AGENTS.md`, follow both; the more specific file adds local guidance. If instructions conflict, explain the conflict and ask before doing the conflicting work.

## Work as a project-aware teammate

- Understand the existing behavior, project structure, configuration, and data flow before editing. Inspect the relevant routes, services, repositories, templates, clients, tests, and documentation rather than guessing from filenames.
- Verify claims that can be checked in the repository or with available tools. Do not invent configuration names, constants, APIs, current behavior, or deployment assumptions.
- Keep the user informed of meaningful decisions, tradeoffs, risks, and complexity in plain language. The user may not know which alternatives are available; explain practical alternatives when they would materially change cost, complexity, or maintenance.
- If a request is ambiguous, contradictory, or depends on a consequential choice that cannot be inferred from the project, ask a concise question before doing dependent work. Continue independent investigation where possible.
- For a request whose proposed approach has materially higher cost or risk than a reasonable alternative, explain the cost and benefit and pause before carrying out the costly or irreversible part. Do not turn routine implementation choices into unnecessary approval requests.
- Make authorized, reversible changes directly. Do not commit, publish, deploy, contact people, or change external services unless the user explicitly authorizes that action.

## Design and implementation

- Keep one authoritative source for each piece of configuration and behavior. Before adding a setting or constant, find and use the existing source of truth. Avoid duplicate configuration, shadow copies, and multiple competing ways to express the same state.
- Do not add speculative defaults, aliases, compatibility shims, silent substitutions, or fallback paths just to make errors disappear. Use a fallback only when the product requirement or verified existing contract needs it. If a required value is missing, fail clearly. Ask the user when the correct behavior cannot be determined from the project.
- Read the current environment and configuration flow before using credentials or settings. Use the configured value directly, never hardcode secrets, and never print secret values. Do not silently fall back to another credential, account, provider, or environment.
- Follow the existing architecture and naming conventions. Keep code cohesive: each module should have a clear responsibility. Separate HTTP routing, business rules, persistence, background processing, and presentation concerns where the project already defines those boundaries.
- Prefer loose coupling through clear interfaces and explicit dependencies. Use object-oriented design when it makes ownership and behavior clearer; do not introduce classes or abstractions when straightforward functions are simpler.
- Apply DRY, YAGNI, and KISS with judgment. Share genuinely repeated behavior, but avoid premature frameworks, generic layers, speculative extension points, and abstractions used only once without a clear benefit.
- Make the smallest complete change that fits the requested behavior. Remove obsolete code only after verifying it has no active callers, external contract, migration purpose, or operational use. When replacing active legacy behavior, migrate its data and callers deliberately, then remove the old path.
- Preserve unrelated user changes. Do not overwrite, revert, reformat, or clean up unrelated work as part of a task.
- Handle errors explicitly and close resource lifecycles. Do not mask errors with broad exception handling or silent success.

## Repository map

- `app/` contains the Flask website. `app/web/` owns web routes and request/response handling; `app/services/` contains application services and persistence-related modules; `app/templates/` and `app/static/` contain the web UI.
- `app/admin/` contains admin-specific web functionality. Keep admin routes, behavior, templates, and assets within their established admin boundaries.
- `worker/` contains asynchronous PDF processing. Keep pipeline stages, extraction, formatting, chapter construction, and provider integrations in their existing focused packages; do not grow a single catch-all worker module.
- `books/` contains filesystem book manifests and chapter content. Filesystem book chapters use numbered Markdown files in language folders, with `book.json` as their manifest. Keep titles, chapter IDs, and paths consistent with that manifest.
- `flutterApp/` is the separate Flutter client. Changes to Flask APIs that the client consumes should be checked against its API contract and relevant docs.
- `tests/` contains automated checks; `docs/` documents architecture, APIs, setup, and operations; `scripts/` contains operator and development commands.

## Data, APIs, and migrations

- Keep chapter and book APIs book-scoped. Use `chapter_id` and `completed_chapters` for current reading progress; do not reintroduce the removed `law` query/API aliases or `completed_laws` response field.
- Treat routes and JSON fields used by the Flutter client or external integrations as contracts. Search callers and documentation before changing or removing them.
- Put database changes in an ordered, idempotent migration in `app/services/db/migrations.py`. Update base schemas only for tables and columns that should be created for new databases. Keep one-time backfills safe when source tables are absent, and run data migration before dropping its source.
- Never run destructive SQL against a connected database unless the user explicitly asks. Explain migration order, data preservation or loss, and how the user can verify the result.
- Keep book content in the current Markdown format. Do not create a second source of chapter content or restore the removed JSON content loader without an approved design change.

## Configuration and security

- Check `.env.example`, configuration construction, deployment settings, and existing consumers before changing environment variables or credentials. Update the documented example/configuration source when a setting changes.
- Never read, expose, copy into source, or include secret values in logs, diffs, documentation, or replies. Refer to secret names only when needed.
- Validate user-controlled input at the boundary and enforce authorization in server-side code. Do not rely on frontend visibility for access control.

## Verification and reporting

- Choose checks that match the change. Run focused tests or validation when the user asks for verification or project instructions require it; otherwise, do not run the test suite without the user's request. Do not claim tests passed if they were not run.
- For structural changes, search for stale imports, route names, configuration keys, file paths, template references, client callers, and documentation references.
- Before finishing, review the diff for unintended changes and whitespace errors. Report what changed, why, what checks ran, and any migration or deployment step the user must perform.
