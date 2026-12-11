import json
from pathlib import Path

import pytest
from flask import Flask
from PIL import Image

from app.services.book_repository import BookStatus, DatabaseBookRepository
from app.services.books import BookService
from app.services.db import DatabaseService
from app.services.user import UserService
from scripts.import_ethiopian_orthodox_book import (
    build_import_plan,
    import_book_to_private_database,
)


class MemoryStorage:
    def __init__(self, fail_upload=False):
        self.objects = {}
        self.fail_upload = fail_upload

    def object_exists(self, key):
        return key in self.objects

    def upload_bytes(self, key, data, content_type):
        if self.fail_upload:
            raise RuntimeError("simulated storage outage")
        self.objects[key] = (data, content_type)

    def delete_object(self, key):
        self.objects.pop(key, None)


def _make_source(tmp_path, chapter_count=15):
    books_dir = tmp_path / "books"
    source_dir = books_dir / "Ethiopian Orthodox Church History"
    am_dir = source_dir / "am"
    am_dir.mkdir(parents=True)
    cover_path = source_dir / "cover.webp"
    Image.new("RGB", (12, 18), "white").save(cover_path, format="WEBP")

    manifest = {
        "slug": "ethiopian-orthodox-church-history",
        "title_en": "Ethiopian Orthodox Church History",
        "title_am": "የኢትዮጵያ ኦርቶዶክስ ተዋሕዶ ቤተ ክርስቲያን ታሪክ",
        "author_en": "Abune Gregorios",
        "author_am": "አቡነ ጎርጎርዮስ",
        "description_en": "A history of the Ethiopian Orthodox Tewahedo Church.",
        "description_am": "የቤተ ክርስቲያን ታሪክ።",
        "cover_file": "cover.webp",
        "format": "markdown",
        "languages": ["am"],
    }
    (source_dir / "book.json").write_text(
        json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
    )
    for chapter_id in range(1, chapter_count + 1):
        (am_dir / f"{chapter_id:02d}-section-{chapter_id}.md").write_text(
            f"# ርዕስ {chapter_id}\n\nየሙከራ ይዘት {chapter_id}።\n",
            encoding="utf-8",
        )
    return books_dir, source_dir


def _database_services(tmp_path):
    flask_app = Flask("import_test")
    flask_app.config["DATABASE_URL"] = ""
    db_service = DatabaseService(
        db_path=str(tmp_path / "import-test.sqlite3"), database_url=""
    )
    with flask_app.app_context():
        assert db_service.check_availability()
    user_service = UserService(db_service=db_service)
    repository = DatabaseBookRepository(db_service=db_service)
    return flask_app, db_service, user_service, repository


def test_import_plan_validates_and_reads_numbered_amharic_chapters(tmp_path):
    _, source_dir = _make_source(tmp_path)

    plan = build_import_plan(source_dir)

    assert plan.slug == "ethiopian-orthodox-church-history"
    assert [chapter.chapter_id for chapter in plan.chapters] == list(range(1, 16))
    assert plan.chapters[0].title == "ርዕስ 1"
    assert plan.chapters[0].body_markdown.startswith("# ርዕስ 1")
    assert plan.cover_content_type == "image/webp"


def test_import_archives_files_and_serves_only_private_database_book(tmp_path):
    books_dir, source_dir = _make_source(tmp_path)
    archive_root = tmp_path / "book_sources"
    flask_app, _, user_service, repository = _database_services(tmp_path)
    storage = MemoryStorage()

    with flask_app.app_context():
        assert user_service.create_user("kal", "test-only-password")
        plan = build_import_plan(source_dir)
        imported = import_book_to_private_database(
            plan,
            owner_username="kal",
            books_dir=books_dir,
            archive_root=archive_root,
            book_repository=repository,
            user_service=user_service,
            storage_service=storage,
        )

        service = BookService(str(books_dir), book_repository=repository)
        owner_view = service.get_book(plan.slug, viewer_username="kal")
        assert owner_view is not None
        assert owner_view["source"] == "database"
        assert owner_view["status"] == BookStatus.PRIVATE
        assert owner_view["stats"]["am"]["chapter_count"] == 15
        assert imported["owner_username"] == "kal"
        assert service.get_book(plan.slug) is None
        assert service.get_book(plan.slug, viewer_username="someone-else") is None

    assert not source_dir.exists()
    assert (archive_root / source_dir.name / "book.json").is_file()
    assert storage.object_exists("books/ethiopian-orthodox-church-history/cover.webp")


def test_import_failure_restores_source_and_does_not_create_database_book(tmp_path):
    books_dir, source_dir = _make_source(tmp_path, chapter_count=1)
    archive_root = tmp_path / "book_sources"
    flask_app, _, user_service, repository = _database_services(tmp_path)
    storage = MemoryStorage(fail_upload=True)

    with flask_app.app_context():
        assert user_service.create_user("kal", "test-only-password")
        plan = build_import_plan(source_dir)
        with pytest.raises(RuntimeError, match="simulated storage outage"):
            import_book_to_private_database(
                plan,
                owner_username="kal",
                books_dir=books_dir,
                archive_root=archive_root,
                book_repository=repository,
                user_service=user_service,
                storage_service=storage,
            )
        assert repository.get_book(plan.slug) is None

    assert source_dir.is_dir()
    assert not (archive_root / source_dir.name).exists()
    assert storage.objects == {}
