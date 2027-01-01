from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone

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


def test_mobile_stats_syncs_timestamped_completions_and_requires_auth(app):
    client = app.test_client()
    stats_url = "/api/mobile/v1/stats?lang=en"
    completion_url = "/api/mobile/v1/stats/completions"
    assert client.get(stats_url).status_code == 401

    registration = client.post(
        "/api/auth/register",
        json={"username": "mobile_stats_reader", "password": "test-password"},
    )
    assert registration.status_code == 200

    completed_at = datetime.now(timezone.utc) - timedelta(days=3)
    sync_response = client.post(
        completion_url,
        json={
            "book_slug": "the-48-laws-of-power",
            "chapter_id": 1,
            "language": "en",
            "completed_at": completed_at.isoformat(),
        },
    )
    assert sync_response.status_code == 200
    assert sync_response.get_json()["synced"] is True

    with app.app_context():
        book = app.book_service.get_book(
            "the-48-laws-of-power",
            viewer_username="mobile_stats_reader",
        )
        word_count = app.book_service.get_chapter_word_count(book, 1, "en")
    stats = client.get(stats_url)
    assert stats.status_code == 200
    assert stats.headers["Cache-Control"] == "private, no-store"
    payload = stats.get_json()
    assert payload["completed_chapters"] == 1
    assert payload["estimated_reading_seconds"] == round(word_count * 60 / 200)
    assert len(payload["activity"]) == 1
    assert datetime.fromisoformat(
        payload["activity"][0]["completed_at"]
    ) == completed_at

    older_sync = client.post(
        completion_url,
        json={
            "book_slug": "the-48-laws-of-power",
            "chapter_id": 1,
            "language": "en",
            "completed_at": (completed_at - timedelta(days=1)).isoformat(),
        },
    )
    assert older_sync.status_code == 200
    latest_stats = client.get(stats_url).get_json()
    assert datetime.fromisoformat(
        latest_stats["activity"][0]["completed_at"]
    ) == completed_at

    invalid_timestamp = client.post(
        completion_url,
        json={
            "book_slug": "the-48-laws-of-power",
            "chapter_id": 2,
            "language": "en",
            "completed_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
        },
    )
    assert invalid_timestamp.status_code == 400


def test_mobile_app_config_is_optional_and_validates_announcement(app):
    client = app.test_client()
    app.config.update(
        MOBILE_ANNOUNCEMENT_ID="",
        MOBILE_ANNOUNCEMENT_TITLE_EN="",
        MOBILE_ANNOUNCEMENT_TITLE_AM="",
        MOBILE_ANNOUNCEMENT_BODY_EN="",
        MOBILE_ANNOUNCEMENT_BODY_AM="",
        MOBILE_ANNOUNCEMENT_URL="",
    )

    response = client.get("/api/mobile/v1/app-config")
    assert response.status_code == 200
    assert response.get_json() == {"announcement": None}
    assert response.headers["Cache-Control"] == "no-store"

    app.config.update(
        MOBILE_ANNOUNCEMENT_ID="spring-update",
        MOBILE_ANNOUNCEMENT_TITLE_EN="New books",
        MOBILE_ANNOUNCEMENT_TITLE_AM="አዳዲስ መጽሐፍት",
        MOBILE_ANNOUNCEMENT_BODY_EN="A new collection is available.",
        MOBILE_ANNOUNCEMENT_BODY_AM="አዲስ ስብስብ ይገኛል።",
        MOBILE_ANNOUNCEMENT_URL="https://nbab.vercel.app/",
    )
    response = client.get("/api/mobile/v1/app-config")
    assert response.status_code == 200
    assert response.get_json()["announcement"] == {
        "id": "spring-update",
        "title_en": "New books",
        "title_am": "አዳዲስ መጽሐፍት",
        "body_en": "A new collection is available.",
        "body_am": "አዲስ ስብስብ ይገኛል።",
        "action_url": "https://nbab.vercel.app/",
    }

    app.config["MOBILE_ANNOUNCEMENT_URL"] = "http://nbab.vercel.app/"
    assert client.get("/api/mobile/v1/app-config").status_code == 500


def test_mobile_launch_metrics_hash_installation_and_require_admin(app):
    client = app.test_client()
    installation_id = str(uuid.uuid4())
    launch_url = "/api/mobile/v1/telemetry/launch"

    assert client.post(launch_url, json={}).status_code == 400
    first_launch = client.post(
        launch_url,
        json={"installation_id": installation_id},
    )
    second_launch = client.post(
        launch_url,
        json={"installation_id": installation_id},
    )
    assert first_launch.status_code == 202
    assert second_launch.status_code == 202
    assert client.get("/api/mobile/v1/admin/usage").status_code == 401

    expected_hash = hashlib.sha256(uuid.UUID(installation_id).bytes).hexdigest()
    with app.app_context():
        cursor = app.db_service.execute(
            "SELECT installation_hash, launch_count FROM mobile_install_usage"
        )
        rows = cursor.fetchall()
        cursor.close()
    assert len(rows) == 1
    assert rows[0]["installation_hash"] == expected_hash
    assert rows[0]["installation_hash"] != installation_id
    assert rows[0]["launch_count"] == 2

    with app.app_context():
        assert app.user_service.create_user("metrics_reader", "test-password")
        assert app.user_service.create_user("metrics_admin", "test-password")
        app.user_service._admin_usernames = {"metrics_admin"}

    assert client.post(
        "/api/auth/login",
        json={"username": "metrics_reader", "password": "test-password"},
    ).status_code == 200
    assert client.get("/api/mobile/v1/admin/usage").status_code == 403

    admin_client = app.test_client()
    assert admin_client.post(
        "/api/auth/login",
        json={"username": "metrics_admin", "password": "test-password"},
    ).status_code == 200
    metrics = admin_client.get("/api/mobile/v1/admin/usage")
    assert metrics.status_code == 200
    assert metrics.get_json() == {
        "tracked_installations": 1,
        "active_installations_24h": 1,
        "active_installations_7d": 1,
        "active_installations_30d": 1,
        "app_opens": 2,
    }


def test_admin_announcement_ui_api_publishes_hides_and_restores_environment(app):
    app.config.update(
        MOBILE_ANNOUNCEMENT_ID="env-default",
        MOBILE_ANNOUNCEMENT_TITLE_EN="Environment title",
        MOBILE_ANNOUNCEMENT_TITLE_AM="",
        MOBILE_ANNOUNCEMENT_BODY_EN="Environment message",
        MOBILE_ANNOUNCEMENT_BODY_AM="",
        MOBILE_ANNOUNCEMENT_URL="",
    )
    guest = app.test_client()
    settings_url = "/api/mobile/v1/admin/announcement"
    assert guest.get(settings_url).status_code == 401

    with app.app_context():
        assert app.user_service.create_user("announcement_reader", "test-password")
        assert app.user_service.create_user("announcement_admin", "test-password")
        app.user_service._admin_usernames = {"announcement_admin"}

    reader = app.test_client()
    assert reader.post(
        "/api/auth/login",
        json={"username": "announcement_reader", "password": "test-password"},
    ).status_code == 200
    assert reader.get(settings_url).status_code == 403

    admin = app.test_client()
    assert admin.post(
        "/api/auth/login",
        json={"username": "announcement_admin", "password": "test-password"},
    ).status_code == 200

    environment_settings = admin.get(settings_url)
    assert environment_settings.status_code == 200
    assert environment_settings.get_json()["source"] == "environment"
    assert environment_settings.get_json()["enabled"] is True

    published = admin.put(
        settings_url,
        json={
            "enabled": True,
            "id": "mobile-update-1",
            "title_en": "New feature",
            "title_am": "አዲስ ባህሪ",
            "body_en": "A new announcement from the admin page.",
            "body_am": "ከአስተዳደር ገጽ የተላከ ማስታወቂያ።",
            "action_url": "https://nbab.vercel.app/",
        },
    )
    assert published.status_code == 200
    assert published.get_json()["source"] == "database"
    assert admin.get("/api/mobile/v1/app-config").get_json()["announcement"]["id"] == "mobile-update-1"

    invalid_link = admin.put(
        settings_url,
        json={
            "enabled": True,
            "id": "bad-link",
            "title_en": "Title",
            "body_en": "Body",
            "action_url": "javascript:alert(1)",
        },
    )
    assert invalid_link.status_code == 400

    hidden = admin.put(
        settings_url,
        json={"enabled": False, "id": "mobile-update-1"},
    )
    assert hidden.status_code == 200
    assert hidden.get_json()["enabled"] is False
    assert admin.get("/api/mobile/v1/app-config").get_json()["announcement"] is None

    restored = admin.delete(settings_url)
    assert restored.status_code == 200
    assert restored.get_json()["source"] == "environment"
    assert admin.get("/api/mobile/v1/app-config").get_json()["announcement"]["id"] == "env-default"


def test_admin_pages_are_protected_and_separate_management_workflows(app):
    guest = app.test_client()
    assert guest.get("/admin").status_code == 403

    with app.app_context():
        assert app.user_service.create_user("dashboard_admin", "test-password")
        app.user_service._admin_usernames = {"dashboard_admin"}

    admin = app.test_client()
    assert admin.post(
        "/api/auth/login",
        json={"username": "dashboard_admin", "password": "test-password"},
    ).status_code == 200
    response = admin.get("/admin")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert "admin-dashboard" in html
    assert 'href="/admin/moderation"' in html
    assert 'href="/admin/books"' in html
    assert 'href="/admin/usage"' in html
    assert 'href="/admin/notifications"' in html
    assert 'href="/admin/pro-users"' in html
    assert 'href="/admin/users"' in html
    assert 'id="admin-announcement-form"' not in html
    assert 'id="usage-installations"' not in html

    page_expectations = {
        "/admin/usage": 'id="usage-installations"',
        "/admin/notifications": 'id="admin-announcement-form"',
        "/admin/pro-users": 'id="admin-pro-form"',
        "/admin/users": 'id="admin-users-list"',
    }
    for path, expected_content in page_expectations.items():
        page = admin.get(path)
        assert page.status_code == 200
        assert expected_content in page.get_data(as_text=True)
        assert guest.get(path).status_code == 403

    desktop_nav = html.split('<nav class="platform-nav"', 1)[1].split(
        '</nav>', 1
    )[0]
    mobile_nav = html.split('<nav class="bottom-nav"', 1)[1].split(
        '</nav>', 1
    )[0]
    for nav in (desktop_nav, mobile_nav):
        assert 'href="/admin"' in nav
        assert 'href="/admin/moderation"' not in nav
        assert 'href="/admin/books"' not in nav
