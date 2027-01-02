from __future__ import annotations

import pytest

from app.pro import config
from app.services.pdf_jobs import PdfJobRepository
from worker.run_job import _max_pages_for_job
from worker.stages.s3_extract_pdf import PyMuPdfExtractor
from worker.toc_detector import PdfExtractionError


def _login(client, username: str) -> None:
    with client.session_transaction() as session:
        session["username"] = username


def test_pro_page_and_navigation_are_visible_to_guests(app):
    response = app.test_client().get('/pro')
    assert response.status_code == 200
    assert b'class="nav-pill nav-pill-pro' in response.data
    assert b'id="platform-login-btn"' in response.data


def test_signed_out_checkout_has_login_modal_action(app):
    response = app.test_client().get('/pro/checkout?lang=en')
    assert response.status_code == 200
    assert (
        b'class="pro-checkout-primary js-open-auth" data-auth-tab="login"'
        in response.data
    )
    assert b'Sign in to continue' in response.data


def test_entitlements_support_pro_bundle_and_individual_features(app):
    with app.app_context():
        app.user_service.create_user("pro_account", "password")
        assert app.pro_service.is_pro("pro_account") is False

        assert app.pro_service.grant_pro("pro_account", granted_by="staff") is True
        assert app.pro_service.grant_pro("pro_account", granted_by="staff") is False
        assert app.pro_service.is_pro("pro_account") is True
        assert app.pro_service.has_feature("pro_account", "bookmarks") is True
        pro_users = app.pro_service.list_pro_users()
        assert len(pro_users) == 1
        assert pro_users[0]["username"] == "pro_account"
        assert pro_users[0]["granted_by"] == "staff"
        assert pro_users[0]["granted_at"]

        assert app.pro_service.revoke_pro("pro_account") is True
        assert app.pro_service.is_pro("pro_account") is False
        assert app.pro_service.has_feature("pro_account", "bookmarks") is False

        assert app.pro_service.grant_entitlement(
            "pro_account", "bookmarks", granted_by="staff"
        ) is True
        assert app.pro_service.has_feature("pro_account", "bookmarks") is True
        assert app.pro_service.is_pro("pro_account") is False
        assert app.pro_service.revoke_entitlement("pro_account", "bookmarks") is True


def test_admin_can_grant_and_revoke_pro_and_only_pro_users_see_badge(
    app, monkeypatch
):
    monkeypatch.setenv("ADMIN_USERNAMES", "staff")
    with app.app_context():
        app.user_service.create_user("staff", "password")
        app.user_service.create_user("reader", "password")
        app.user_service.enroll_book("reader", "book-one")
        app.user_service.enroll_book("reader", "book-two")

    anonymous = app.test_client()
    reader = app.test_client()
    staff = app.test_client()
    _login(reader, "reader")
    _login(staff, "staff")

    assert anonymous.get("/api/admin/pro-users").status_code == 401
    assert anonymous.get("/api/admin/users").status_code == 401
    assert reader.get("/api/admin/pro-users").status_code == 403
    assert reader.get("/api/admin/users").status_code == 403
    assert reader.get("/admin").status_code == 403

    dashboard = staff.get("/admin")
    assert dashboard.status_code == 200
    assert b'href="/admin/pro-users"' in dashboard.data
    assert b'href="/admin/users"' in dashboard.data
    assert b"admin-pro-form" not in dashboard.data
    assert b"admin-users-list" not in dashboard.data
    pro_page = staff.get("/admin/pro-users")
    assert b"admin-pro-form" in pro_page.data
    assert b"admin-pro-user-list" in pro_page.data
    assert staff.get("/api/admin/pro-users").get_json() == {"users": []}
    directory = staff.get("/api/admin/users").get_json()["users"]
    assert [user["username"] for user in directory] == ["reader", "staff"]
    assert directory[0]["role"] == "user"
    assert directory[0]["is_pro"] is False
    assert directory[1]["role"] == "admin"
    assert directory[1]["is_pro"] is False
    assert directory[0]["enrolled_book_count"] == 2
    assert staff.get("/api/admin/users").get_json()["summary"] == {
        "total_users": 2,
        "enrolled_users": 1,
        "admins": 1,
        "pro_users": 0,
        "standard_users": 1,
    }

    assert staff.post(
        "/api/admin/pro-users", json={"username": "", "action": "grant"}
    ).status_code == 400
    assert staff.post(
        "/api/admin/pro-users", json={"username": "missing", "action": "grant"}
    ).status_code == 404

    granted = staff.post(
        "/api/admin/pro-users", json={"username": "reader", "action": "grant"}
    )
    assert granted.status_code == 200
    assert granted.get_json()["is_pro"] is True
    assert granted.get_json()["changed"] is True
    reader_record = next(
        user for user in staff.get("/api/admin/users").get_json()["users"]
        if user["username"] == "reader"
    )
    assert reader_record["is_pro"] is True
    assert reader_record["pro_granted_by"] == "staff"
    assert staff.get("/api/admin/users").get_json()["summary"] == {
        "total_users": 2,
        "enrolled_users": 1,
        "admins": 1,
        "pro_users": 1,
        "standard_users": 0,
    }

    pro_home = reader.get("/").data
    assert b'class="account-menu-role"' in pro_home
    assert b'data-en="Pro"' in pro_home
    assert b"data-en=\"Admin\"" not in pro_home

    pro_upload = reader.get("/upload?lang=en").data
    assert b"Up to 50 MB and 400 pages" in pro_upload
    assert b"10 / 10" in pro_upload
    assert b'data-max-bytes="52428800"' in pro_upload
    pro_upload_limits = reader.get("/api/pro/capabilities").get_json()["upload_limits"]
    assert pro_upload_limits == {
        "daily_limit": 10,
        "max_size_bytes": 50 * 1024 * 1024,
        "max_pages": 400,
    }
    admin_upload_limits = staff.get("/api/pro/capabilities").get_json()["upload_limits"]
    assert admin_upload_limits == {
        "daily_limit": None,
        "max_size_bytes": None,
        "max_pages": None,
    }

    revoked = staff.post(
        "/api/admin/pro-users", json={"username": "reader", "action": "revoke"}
    )
    assert revoked.status_code == 200
    assert revoked.get_json()["is_pro"] is False
    assert staff.get("/api/admin/pro-users").get_json() == {"users": []}

    regular_home = reader.get("/").data
    assert b'class="account-menu-role"' not in regular_home
    regular_upload = reader.get("/upload").data
    assert b"2 / 2" in regular_upload
    assert b'data-max-bytes="26214400"' in regular_upload
    assert b'data-en="Pro: 10 uploads/24h, 50 MB &amp; 400 pages"' in regular_upload
    assert b'href="/pro"' in regular_upload

    comparison = reader.get("/pro?lang=en")
    assert comparison.status_code == 200
    assert b"Standard and Pro" in comparison.data
    assert b"Bilingual book narration" in comparison.data
    assert b"Chapter bookmarks" in comparison.data
    assert b"Synced chapter completion stats" in comparison.data
    assert b"Cross-device reading position" in comparison.data
    assert b"Reading stats (all plans)" in comparison.data
    assert b"Reading goals and streaks" in comparison.data
    assert b"Passage highlights and notes" in comparison.data
    assert b"Every tool for deeper reading" not in comparison.data
    assert b"A focused suite built" not in comparison.data
    assert b'class="pro-feature-tag pro-tag-live"' not in comparison.data
    assert comparison.data.count(b'data-en="Available now"') == 1
    assert b"Get Pro" in comparison.data
    assert b"/pro/checkout" in comparison.data
    assert b"$0" in comparison.data
    assert b"Coming soon" in comparison.data

    checkout = reader.get("/pro/checkout?lang=en")
    assert checkout.status_code == 200
    assert f"Nebab Pro: {config.PRO_PRICE_ETB} ETB".encode() in checkout.data
    assert b"Pay once, keep Pro for life." in checkout.data


def test_worker_resolves_admin_and_pro_page_limits_from_owner_entitlements():
    class UserService:
        def is_admin(self, username: str) -> bool:
            return username == "admin"

    class ProService:
        def is_pro(self, username: str) -> bool:
            return username == "pro"

        def has_entitlement(self, username: str, feature_code: str) -> bool:
            return username == "unlimited" and feature_code == "unlimited_pdf_pages"

    class FakeApp:
        user_service = UserService()
        pro_service = ProService()

    assert _max_pages_for_job(FakeApp(), {"owner_username": "admin"}) is None
    assert (
        _max_pages_for_job(FakeApp(), {"owner_username": "pro"})
        == PdfJobRepository.PRO_MAX_PAGES
    )
    assert _max_pages_for_job(FakeApp(), {"owner_username": "unlimited"}) is None
    assert (
        _max_pages_for_job(FakeApp(), {"owner_username": "ordinary"})
        == PdfJobRepository.MAX_PAGES
    )
    assert _max_pages_for_job(FakeApp(), {}) == PdfJobRepository.MAX_PAGES


def test_standard_and_pro_page_limits():
    standard_extractor = PyMuPdfExtractor()
    with pytest.raises(PdfExtractionError, match="250-page limit"):
        standard_extractor.validate_page_count(PdfJobRepository.MAX_PAGES + 1)

    pro_extractor = PyMuPdfExtractor(max_pages=PdfJobRepository.PRO_MAX_PAGES)
    pro_extractor.validate_page_count(PdfJobRepository.PRO_MAX_PAGES)
    with pytest.raises(PdfExtractionError, match="400-page limit"):
        pro_extractor.validate_page_count(PdfJobRepository.PRO_MAX_PAGES + 1)
