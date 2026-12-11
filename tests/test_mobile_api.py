from __future__ import annotations

from app.services.book_repository import BookStatus


def test_mobile_catalog_and_manifest_reuse_private_book_access(app):
    client = app.test_client()
    with app.app_context():
        assert app.user_service.create_user("mobile_author", "test-password")
        assert app.user_service.create_user("mobile_reader", "test-password")
        app.book_repository.create_book(
            slug="mobile-offline-book",
            owner_username="mobile_author",
            title_en="Offline Book",
            title_am="ከመስመር ውጭ መጽሐፍ",
            languages=["am", "en"],
            status=BookStatus.PRIVATE,
        )
        app.book_repository.upsert_chapters(
            "mobile-offline-book",
            [
                {
                    "id": 1,
                    "language": "am",
                    "title": "የመጀመሪያ ምዕራፍ",
                    "body_markdown": "ይህ ለአካባቢያዊ ማከማቻ የሚያገለግል የሙከራ ይዘት ነው።",
                },
                {
                    "id": 1,
                    "language": "en",
                    "title": "First Chapter",
                    "body_markdown": "This is sample chapter content for local storage.",
                },
            ],
        )

    anonymous_catalog = client.get("/api/mobile/v1/catalog")
    assert anonymous_catalog.status_code == 200
    assert "mobile-offline-book" not in {
        book["slug"] for book in anonymous_catalog.get_json()["books"]
    }
    assert client.get("/api/mobile/v1/books/mobile-offline-book/manifest").status_code == 404

    login = client.post(
        "/api/auth/login",
        json={"username": "mobile_author", "password": "test-password"},
    )
    assert login.status_code == 200

    catalog = client.get("/api/mobile/v1/catalog?page=1&per_page=50")
    assert catalog.status_code == 200
    catalog_books = catalog.get_json()["books"]
    assert "mobile-offline-book" in {
        book["slug"] for book in catalog_books
    }
    catalog_book = next(
        book for book in catalog_books if book["slug"] == "mobile-offline-book"
    )
    assert {
        "enrolled_count",
        "likes_count",
        "enrolled",
        "last_chapter_id",
        "completed_count",
        "total_chapters",
        "progress_percent",
        "read_time_am",
        "read_time_en",
        "total_chapters_am",
        "total_chapters_en",
    } <= catalog_book.keys()

    manifest_url = "/api/mobile/v1/books/mobile-offline-book/manifest"
    manifest_response = client.get(manifest_url)
    assert manifest_response.status_code == 200
    manifest_etag = manifest_response.headers["ETag"]
    assert client.get(
        manifest_url,
        headers={"If-None-Match": manifest_etag},
    ).status_code == 304
    manifest = manifest_response.get_json()
    assert manifest["api_version"] == 1
    assert manifest["book"]["languages"] == ["am", "en"]
    assert manifest["book"]["can_edit"] is True
    assert [(chapter["id"], chapter["language"]) for chapter in manifest["chapters"]] == [
        (1, "am"),
        (1, "en"),
    ]
    assert all(chapter["download_url"].startswith("/api/books/") for chapter in manifest["chapters"])

    chapter_url = manifest["chapters"][0]["download_url"]
    chapter_response = client.get(chapter_url)
    assert chapter_response.status_code == 200
    etag = chapter_response.headers["ETag"]
    assert chapter_response.get_json()["body"].startswith("ይህ")
    assert client.get(chapter_url, headers={"If-None-Match": etag}).status_code == 304

    edit_response = client.put(
        "/api/books/mobile-offline-book/chapters/1?lang=am",
        json={
            "language": "am",
            "title": "የተሻሻለ ምዕራፍ",
            "body_markdown": "የአካባቢ አርትዖት ሙከራ።",
        },
    )
    assert edit_response.status_code == 200
    updated_chapter = client.get(chapter_url)
    assert updated_chapter.status_code == 200
    assert updated_chapter.get_json()["body"] == "የአካባቢ አርትዖት ሙከራ።"
    updated_manifest = client.get(manifest_url)
    assert updated_manifest.status_code == 200
    assert updated_manifest.headers["ETag"] != manifest_etag

    other_login = client.post(
        "/api/auth/login",
        json={"username": "mobile_reader", "password": "test-password"},
    )
    assert other_login.status_code == 200
    assert client.get(manifest_url).status_code == 404
    forbidden_edit = client.put(
        "/api/books/mobile-offline-book/chapters/1?lang=am",
        json={
            "language": "am",
            "title": "Unauthorized",
            "body_markdown": "Must not replace the owner's chapter.",
        },
    )
    assert forbidden_edit.status_code == 403
    assert client.get(chapter_url).status_code == 404


def test_mobile_catalog_rejects_invalid_pagination(app):
    response = app.test_client().get("/api/mobile/v1/catalog?page=0&per_page=20")
    assert response.status_code == 400
