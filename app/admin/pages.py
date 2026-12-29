"""HTML pages for administrator workflows."""

from flask import abort, current_app, render_template, request

from app.admin import bp
from app.request_context import viewer_context


def _ui_language() -> str:
    language = request.args.get('lang') or request.cookies.get('lang') or 'am'
    return 'en' if language == 'en' else 'am'


def _require_admin_page() -> tuple[bool, str, bool]:
    db_available, username, is_admin = viewer_context()
    if not db_available:
        abort(503)
    if not username or not is_admin:
        abort(403)
    return db_available, username, is_admin


@bp.route('/admin')
def dashboard_page():
    db_available, username, is_admin = _require_admin_page()
    return render_template(
        'admin/dashboard.html',
        ui_lang=_ui_language(),
        db_available=db_available,
        username=username,
        is_admin=is_admin,
    )


@bp.route('/admin/usage')
def usage_page():
    db_available, username, is_admin = _require_admin_page()
    return render_template(
        'admin/usage.html',
        ui_lang=_ui_language(),
        db_available=db_available,
        username=username,
        is_admin=is_admin,
    )


@bp.route('/admin/notifications')
def notifications_page():
    db_available, username, is_admin = _require_admin_page()
    return render_template(
        'admin/notifications.html',
        ui_lang=_ui_language(),
        db_available=db_available,
        username=username,
        is_admin=is_admin,
    )


@bp.route('/admin/pro-users')
def pro_users_page():
    db_available, username, is_admin = _require_admin_page()
    return render_template(
        'admin/pro_users.html',
        ui_lang=_ui_language(),
        db_available=db_available,
        username=username,
        is_admin=is_admin,
    )


@bp.route('/admin/users')
def users_page():
    db_available, username, is_admin = _require_admin_page()
    return render_template(
        'admin/users.html',
        ui_lang=_ui_language(),
        db_available=db_available,
        username=username,
        is_admin=is_admin,
    )


@bp.route('/admin/moderation')
def moderation_page():
    db_available, username, is_admin = _require_admin_page()
    return render_template(
        'admin/moderation.html',
        ui_lang=_ui_language(),
        db_available=db_available,
        username=username,
        is_admin=is_admin,
        pending_books=current_app.book_repository.list_pending_books(),
    )


@bp.route('/admin/books')
def books_page():
    db_available, username, is_admin = _require_admin_page()
    return render_template(
        'admin/books.html',
        ui_lang=_ui_language(),
        db_available=db_available,
        username=username,
        is_admin=is_admin,
        books=current_app.book_repository.list_books(
            viewer_username=username,
            is_admin=True,
        ),
    )
