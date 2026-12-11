# Testing and change workflow

**Audience:** contributors.

## Test suite

The project uses pytest. Install the root requirements, then run:

```powershell
python -m pytest tests -v
```

A focused test can be run by module or test name:

```powershell
python -m pytest tests/test_books.py -v
python -m pytest tests/test_routes.py -k progress -v
```

`tests/conftest.py` creates temporary SQLite databases and generated JSON fixtures for the test app. Worker and integration tests generally mock external services; inspect the specific test before assuming it is safe to run against a real account or provider.

## Test map

| Area | Representative tests |
|---|---|
| Reader, auth, page routes, and APIs | `test_routes.py`, `test_content.py`, `test_mobile_api.py` |
| Book discovery, manifests, access, and database books | `test_books.py`, `test_phase1_architecture.py` |
| Likes and account progress | `test_likes.py`, `test_routes.py` |
| PDF upload and worker architecture | `test_phase2_uploads.py`, `test_phase3_worker.py`, `test_bilingual_worker.py`, `test_book_translation.py` |
| Moderation/editor flow | `test_phase4_editor_moderation.py` |
| PDF extraction/chapter formatting | `test_chapter_split.py`, `test_back_matter.py`, `test_gemini_retry_cycle.py` |
| Background music and audio lookup | `test_background_music.py`, `test_tts.py` |
| Content import script | `test_import_ethiopian_orthodox_book.py` |

Test file names evolve; use `tests/` as the source of truth.

## Before changing code

1. Find the route, service, template/browser script, tests, and relevant documentation for the behavior.
2. Check whether the book is filesystem-backed or database-backed; they use different persistence paths.
3. Check auth/access behavior through `BookAccessPolicy` and `viewer_context()` before changing a route.
4. For a PDF change, inspect status transitions, cancellation/retry behavior, both dispatch modes, and tests that mock provider/storage calls.
5. Make the smallest targeted change and add a regression test where practical.

## Before opening a change

- Run the focused tests, then the maintained `python -m pytest tests -v` suite when practical. Avoid unscoped root discovery because `scratch/` includes a standalone test-like file with an optional dependency.
- Check both language variants for reader-facing changes.
- Check SQLite and PostgreSQL SQL behavior for data-model changes; table initialization runs on first connection.
- Update relevant docs in the same change: API contract, schema, environment variables, user workflow, deployment behavior, and this README/catalog index as applicable.
- Do not claim tests pass unless the command completed successfully.

## Code and content guidance

- Keep route handlers thin and put persistence/business rules in service/repository modules.
- Continue to sanitize all Markdown using `render_markdown()`; do not mark untrusted input safe directly.
- Avoid embedding credentials or private environment values in fixtures, output, screenshots, or docs.
- Do not silently broaden a user-facing book's supported languages. Manifest availability and actual chapter files must agree.
- There is no contribution CI workflow in the checked-in `.github/workflows/` directory; run the local test suite before relying on a change.
