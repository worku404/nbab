# Book content and catalog authoring

**Audience:** developers and content maintainers.

## Sources of catalog data

`BookService` merges two sources and returns a shared book shape:

1. **Built-in filesystem books** discovered under `books/` from `book.json` manifests.
2. **User-uploaded books** stored in `books` and `book_chapters` database tables.

Filesystem book changes are code/content changes and should be reviewed and deployed with the website. Database books are created and maintained through the PDF worker and editor workflow.

## Filesystem Markdown book layout

```text
books/
  Example Book/
    book.json
    cover-page.png
    am/
      01-First Chapter.md
      02-Second Chapter.md
    en/                         # optional
      01-First Chapter.md
```

The manifest must include non-empty `slug`, `title_en`, `title_am`, `format`, and `languages`. For Markdown books set `format` to `markdown`. Common optional fields include authors, descriptions, a cover filename/static cover URL, chapter labels, and cached `stats`/chapter metadata. See existing manifests in `books/*/book.json` for the exact shape in use.

Rules enforced by `BookService`:

- The slug must be unique across discovered manifests.
- Language folders recognized for Markdown chapters are `am/` and `en/`.
- Markdown files must begin with a numeric chapter ID and a separator, for example `01-Title.md` or `02_Title.md`.
- Chapter IDs must be unique within a language. Files are sorted by chapter ID for the reader.
- A first-level to third-level Markdown heading supplies the chapter title when available; otherwise the filename title is used.
- Word counts and reading times are computed from chapter content when cached stats are not reusable. Filesystem Markdown reading-time estimates use 200 words per minute.
- `languages` is recalculated from language folders that contain Markdown files.

The 48 Laws of Power uses the same numbered Markdown structure as other filesystem books: `books/the-48-laws-of-power/am/` and `books/the-48-laws-of-power/en/`. Each chapter has a numbered Markdown file and its title and reading statistics are indexed in `book.json`.

## Markdown rendering

The site renders Markdown with the Python `Markdown` package, then sanitizes the generated HTML through `bleach`. Supported behavior includes tables, fenced code, line breaks, strikethrough, task-list styling, `<details>` blocks, and GitHub-style NOTE/TIP/IMPORTANT/WARNING/CAUTION callouts.

Use Markdown source rather than hand-authored HTML for chapters. Sanitization intentionally limits HTML tags and attributes; arbitrary scripts or inline event handlers are not supported. Do not bypass `render_markdown()` when adding an editor or import path.

## Cover handling

- Built-in books can use a `cover_file` in the book folder and/or a static cover in `app/static/covers/`.
- Uploaded database books store a cover object key. The cover editor accepts PNG, JPEG, or WebP up to 5 MiB and writes optimized display and thumbnail WebP variants.
- Public and private cover access follows the same visibility rules as the book. Remote assets are returned through a protected book route and short-lived storage URLs.

## Adding or changing a filesystem book

1. Create/update the manifest and chapter files following the layout above.
2. Confirm the slug is unique and each chapter filename has a unique numeric ID per language.
3. Run the book tests: `python -m pytest tests/test_books.py -v`.
4. Run the full suite before merging: `python -m pytest -v`.
5. Update the current-catalog summary in `README.md` and this guide if the checked-in catalog or language availability changes.

## Uploaded book content

PDF uploads create database-backed books as private drafts; they do not create a filesystem folder. Owners/admins edit metadata and per-language chapter content at `/books/<slug>/edit`. Submitted books move to `pending_approval`; administrators approve to `public` or reject with a reason. See the [PDF user guide](../07-user-guide/pdf-upload-and-drafts.md) and [PDF processing technical guide](pdf-processing.md).
