# Nebab project documentation

This documentation covers the Flask website/backend and the native Flutter Android client under `flutterApp/`. The website/backend guides explain server behavior; [section 08](08-flutter/README.md) documents the mobile app and its integration with the same APIs.

## Start here

| Reader | Start with |
|---|---|
| New to the project | [Project overview](01-overview/project-overview.md) |
| Wants the system map | [System architecture](02-architecture/system-architecture.md) and [Module reference](03-technical/module-reference.md) |
| Needs to run or test the site | [Development setup](05-development/setup.md), then [Testing and change workflow](05-development/testing-and-changes.md) |
| Needs environment settings | [Backend configuration reference](05-development/configuration.md) |
| Works on the Flutter Android client | [Flutter documentation index](08-flutter/README.md) |
| Integrating with the site | [HTTP API reference](04-api/api-reference.md) |
| Needs schema details | [Data model](03-technical/data-model.md) |
| Adding/changing catalog content | [Book content authoring](03-technical/book-content.md) |
| Operating the PDF workflow | [PDF processing](03-technical/pdf-processing.md) and [Deployment](06-operations/deployment.md) |
| Using the website | [Reader guide](07-user-guide/reader-guide.md), [PDF upload and draft guide](07-user-guide/pdf-upload-and-drafts.md) |
| Diagnosing an issue | [Troubleshooting](06-operations/troubleshooting.md), [Monitoring and recovery notes](06-operations/monitoring-and-recovery.md) |

## Existing in-depth documents

- [PDF upload, processing, and publishing architecture](PDF_PIPELINE_ARCHITECTURE.md)
- [PDF pipeline engineering learning guide](PDF_PIPELINE_LEARNING_GUIDE.md) — a historical engineering walkthrough with code references checked at the commit named in that document
- [Version 2 roadmap and implementation status](VERSION_2_ROADMAP.md)

## Documentation policy

The guides describe the current checked-in implementation of the website/backend and Flutter client, not planned features. Website and mobile responsibilities are kept distinct where behavior differs (for example, the mobile app's local-only reading progress). When behavior depends on external provider configuration, the relevant guide says so. The repository does not define a complete production backup, monitoring, or incident-response service; those operational responsibilities are called out rather than assumed.
