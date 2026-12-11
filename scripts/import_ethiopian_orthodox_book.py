from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, UnidentifiedImageError

from app.services.book_repository import BookStatus
from app.services.books import BookService


REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = REPO_ROOT / "books" / "Ethiopian Orthodox Church History"
DEFAULT_ARCHIVE_ROOT = REPO_ROOT / "book_sources"
OWNER_USERNAME = "kal"
CHAPTER_FILENAME_RE = re.compile(r"^(\d+)[-_.\s]+(.+)$")
MARKDOWN_HEADING_RE = re.compile(r"^#{1,3}\s+(.+?)\s*#*\s*$", re.MULTILINE)
MARKDOWN_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]*\)|<img\b", re.IGNORECASE)
SAFE_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


@dataclass(frozen=True)
class ChapterImport:
    chapter_id: int
    title: str
    body_markdown: str
    source_path: Path

    def as_repository_row(self) -> dict[str, Any]:
        return {
            "id": self.chapter_id,
            "title": self.title,
            "body_markdown": self.body_markdown,
            "language": "am",
        }


@dataclass(frozen=True)
class BookImportPlan:
    source_dir: Path
    slug: str
    manifest: dict[str, Any]
    cover_path: Path
    cover_key: str
    cover_content_type: str
    chapters: tuple[ChapterImport, ...]


def _safe_child_path(root: Path, relative_path: str, description: str) -> Path:
    if not relative_path.strip():
        raise ValueError(f"{description} is missing from book.json.")
    candidate = (root / relative_path).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"{description} must stay inside the book directory.") from exc
    if not candidate.is_file():
        raise FileNotFoundError(f"{description} does not exist: {candidate}")
    return candidate


def _chapter_title(markdown: str, filename_title: str) -> str:
    heading = MARKDOWN_HEADING_RE.search(markdown)
    if heading and heading.group(1).strip():
        return heading.group(1).strip()
    return re.sub(r"[-_]+", " ", filename_title).strip()


def build_import_plan(source_dir: Path) -> BookImportPlan:
    source_dir = source_dir.resolve()
    manifest_path = source_dir / "book.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Book manifest not found: {manifest_path}")

    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError(f"Could not read {manifest_path}: {exc}") from exc

    if not isinstance(manifest, dict):
        raise ValueError("book.json must contain a JSON object.")
    slug = str(manifest.get("slug") or "").strip()
    if not SAFE_SLUG_RE.fullmatch(slug):
        raise ValueError("book.json must contain a lowercase hyphenated slug.")
    if manifest.get("format") != "markdown":
        raise ValueError("This importer only accepts Markdown books.")
    for field in ("title_en", "title_am"):
        if not str(manifest.get(field) or "").strip():
            raise ValueError(f"book.json is missing required field '{field}'.")

    languages = {
        str(language).strip().lower()
        for language in manifest.get("languages", [])
        if str(language).strip()
    }
    if languages != {"am"}:
        raise ValueError("This one-time importer expects an Amharic-only book.")

    cover_path = _safe_child_path(
        source_dir, str(manifest.get("cover_file") or ""), "cover_file"
    )
    suffix = cover_path.suffix.lower()
    content_types = {
        ".webp": "image/webp",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
    }
    if suffix not in content_types:
        raise ValueError("The cover must be a WebP, PNG, or JPEG image.")
    try:
        with Image.open(cover_path) as image:
            if image.format not in {"WEBP", "PNG", "JPEG"}:
                raise ValueError("The cover file is not a supported image.")
            image.verify()
    except (UnidentifiedImageError, OSError) as exc:
        raise ValueError(f"The cover image is invalid: {cover_path}") from exc

    am_dir = source_dir / "am"
    if not am_dir.is_dir():
        raise FileNotFoundError(f"Amharic chapter directory not found: {am_dir}")

    chapters: list[ChapterImport] = []
    seen_ids: set[int] = set()
    for path in sorted(am_dir.glob("*.md"), key=lambda item: item.name.casefold()):
        match = CHAPTER_FILENAME_RE.match(path.stem)
        if not match:
            raise ValueError(
                f"Chapter filename must start with a number: {path.relative_to(source_dir)}"
            )
        chapter_id = int(match.group(1))
        if chapter_id < 1 or chapter_id in seen_ids:
            raise ValueError(f"Invalid or duplicate chapter number {chapter_id}: {path.name}")
        seen_ids.add(chapter_id)

        body = path.read_text(encoding="utf-8")
        if not body.strip():
            raise ValueError(f"Chapter is empty: {path}")
        if MARKDOWN_IMAGE_RE.search(body):
            raise ValueError(
                f"Chapter contains an image reference that this importer does not transfer: {path.name}"
            )
        title = _chapter_title(body, match.group(2))
        if not title:
            raise ValueError(f"Could not determine a title for {path.name}")
        chapters.append(
            ChapterImport(
                chapter_id=chapter_id,
                title=title,
                body_markdown=body,
                source_path=path,
            )
        )

    if not chapters:
        raise ValueError(f"No numbered Amharic Markdown chapters found in {am_dir}")
    ids = [chapter.chapter_id for chapter in chapters]
    if ids != list(range(1, len(ids) + 1)):
        raise ValueError(f"Chapter IDs must be sequential from 1; found {ids}.")

    return BookImportPlan(
        source_dir=source_dir,
        slug=slug,
        manifest=manifest,
        cover_path=cover_path,
        cover_key=f"books/{slug}/cover{suffix}",
        cover_content_type=content_types[suffix],
        chapters=tuple(chapters),
    )


def import_book_to_private_database(
    plan: BookImportPlan,
    *,
    owner_username: str,
    books_dir: Path,
    archive_root: Path,
    book_repository: Any,
    user_service: Any,
    storage_service: Any,
) -> dict[str, Any]:
    source_dir = plan.source_dir.resolve()
    books_dir = books_dir.resolve()
    archive_root = archive_root.resolve()
    if source_dir.parent != books_dir:
        raise ValueError(
            f"Source must be a direct child of BOOKS_DIR ({books_dir}); got {source_dir}."
        )
    if archive_root == books_dir or books_dir in archive_root.parents:
        raise ValueError("Archive directory must be outside BOOKS_DIR.")
    if not source_dir.is_dir():
        raise FileNotFoundError(f"Source book directory is missing: {source_dir}")
    archive_path = archive_root / source_dir.name
    if archive_path.exists():
        raise FileExistsError(f"Archive destination already exists: {archive_path}")
    if not user_service.user_exists(owner_username):
        raise ValueError(
            f"Database account '{owner_username}' does not exist; no data was changed."
        )
    if book_repository.get_book(plan.slug) is not None:
        raise ValueError(
            f"Database already contains slug '{plan.slug}'; refusing to overwrite it."
        )
    if storage_service.object_exists(plan.cover_key):
        raise ValueError(
            f"Storage already contains '{plan.cover_key}'; refusing to overwrite it."
        )
    cover_bytes = plan.cover_path.read_bytes()

    archive_root.mkdir(parents=True, exist_ok=True)
    source_dir.rename(archive_path)
    upload_attempted = False
    book_created = False
    try:
        upload_attempted = True
        storage_service.upload_bytes(
            plan.cover_key, cover_bytes, plan.cover_content_type
        )

        manifest = plan.manifest
        book_repository.create_book(
            slug=plan.slug,
            owner_username=owner_username,
            title_en=str(manifest["title_en"]),
            title_am=str(manifest["title_am"]),
            author_en=str(manifest.get("author_en") or ""),
            author_am=str(manifest.get("author_am") or ""),
            description_en=str(manifest.get("description_en") or ""),
            description_am=str(manifest.get("description_am") or ""),
            cover_key=plan.cover_key,
            languages=["am"],
            chapter_label_en=str(manifest.get("chapter_label_en") or "Chapter"),
            chapter_label_am=str(manifest.get("chapter_label_am") or "ምዕራፍ"),
            status=BookStatus.PRIVATE,
        )
        book_created = True
        book_repository.append_chapters(
            plan.slug, [chapter.as_repository_row() for chapter in plan.chapters]
        )

        verifier = BookService(str(books_dir), book_repository=book_repository)
        owner_view = verifier.get_book(plan.slug, viewer_username=owner_username)
        if (
            not owner_view
            or owner_view.get("source") != "database"
            or owner_view.get("status") != BookStatus.PRIVATE
            or owner_view.get("stats", {}).get("am", {}).get("chapter_count")
            != len(plan.chapters)
        ):
            raise RuntimeError("Imported book failed owner-view verification.")
        if verifier.get_book(plan.slug) is not None:
            raise RuntimeError("Imported private book is visible without an owner account.")
        if verifier.get_book(plan.slug, viewer_username="__private_import_probe__") is not None:
            raise RuntimeError("Imported private book is visible to a different account.")
        return owner_view
    except Exception as exc:
        cleanup_errors: list[str] = []
        if book_created:
            try:
                book_repository.delete_book(plan.slug, actor_username=owner_username)
            except Exception as cleanup_exc:
                cleanup_errors.append(f"database cleanup failed: {cleanup_exc}")
        if upload_attempted:
            try:
                if storage_service.object_exists(plan.cover_key):
                    storage_service.delete_object(plan.cover_key)
            except Exception as cleanup_exc:
                cleanup_errors.append(f"cover cleanup failed: {cleanup_exc}")
        try:
            if archive_path.exists() and not source_dir.exists():
                archive_path.rename(source_dir)
        except OSError as cleanup_exc:
            cleanup_errors.append(f"source restore failed: {cleanup_exc}")
        if cleanup_errors:
            raise RuntimeError(
                f"Import failed ({exc}); cleanup needs attention: {'; '.join(cleanup_errors)}"
            ) from exc
        raise


def _print_plan(plan: BookImportPlan) -> None:
    print(f"Book: {plan.manifest['title_en']} / {plan.manifest['title_am']}")
    print(f"Slug: {plan.slug}")
    print(f"Owner: {OWNER_USERNAME}; visibility: private")
    print(f"Amharic chapters: {len(plan.chapters)}")
    print(f"Cover: {plan.cover_path.name} ({plan.cover_path.stat().st_size:,} bytes)")
    print(f"After a successful import, source moves to: {DEFAULT_ARCHIVE_ROOT / plan.source_dir.name}")


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Import the Ethiopian Orthodox Church History Markdown book into the private "
            "database book store, owned by kal."
        )
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="write to the configured remote database/storage and archive the filesystem copy",
    )
    args = parser.parse_args()

    try:
        plan = build_import_plan(DEFAULT_SOURCE)
        _print_plan(plan)
        if not args.apply:
            print("Dry run only; no database, storage, or source files were changed.")
            print("Run again with --apply to perform the migration.")
            return 0

        from dotenv import load_dotenv

        load_dotenv(REPO_ROOT / ".env", override=False)
        from app import create_app

        app = create_app()
        if not app.config.get("DATABASE_URL"):
            raise RuntimeError(
                "NEON_DB or DATABASE_URL must point to the deployed PostgreSQL database."
            )
        db_service = getattr(app, "db_service")
        book_repository = getattr(app, "book_repository")
        user_service = getattr(app, "user_service")
        storage_service = getattr(app, "storage_service")
        with app.app_context():
            if not db_service.check_availability() or not db_service.is_postgres():
                raise RuntimeError(
                    "Could not connect to the configured PostgreSQL database; no import was made."
                )
            result = import_book_to_private_database(
                plan,
                owner_username=OWNER_USERNAME,
                books_dir=Path(app.config["BOOKS_DIR"]),
                archive_root=DEFAULT_ARCHIVE_ROOT,
                book_repository=book_repository,
                user_service=user_service,
                storage_service=storage_service,
            )
        print(
            f"Imported {len(result['chapters_am'])} chapters as a private database book "
            f"owned by {OWNER_USERNAME}."
        )
        print(
            "The source is now outside BOOKS_DIR. Commit and deploy this move so the "
            "website stops loading the public filesystem copy."
        )
        return 0
    except Exception as exc:
        parser.exit(1, f"Import failed: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
