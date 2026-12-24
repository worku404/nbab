"""Admin dashboard, book catalog management, and moderation routes."""

from __future__ import annotations

from flask import abort, current_app, jsonify, render_template, request

from app.request_context import viewer_context as _viewer_context
from app.services.book_access import (
    BookAccessError,
    BookNotFoundError,
    BookRepositoryError,
)
from app.web import _get_ui_lang, bp


@bp.route('/admin')
def admin_dashboard_page():
    db_available, username, is_admin = _viewer_context()
    if not db_available:
        abort(503)
    if not username or not is_admin:
        abort(403)

    return render_template(
        'admin_dashboard.html',
        ui_lang=_get_ui_lang(),
        db_available=db_available,
        username=username,
        is_admin=is_admin,
    )


@bp.route('/admin/moderation')
def admin_moderation_page():
    db_available, username, is_admin = _viewer_context()
    ui_lang = _get_ui_lang()
    if not db_available:
        abort(503)
    if not username or not is_admin:
        abort(403)

    pending_books = current_app.book_repository.list_pending_books()
    return render_template(
        'admin_moderation.html',
        ui_lang=ui_lang,
        db_available=db_available,
        username=username,
        is_admin=is_admin,
        pending_books=pending_books,
    )


@bp.route('/admin/books')
def admin_books_page():
    db_available, username, is_admin = _viewer_context()
    ui_lang = _get_ui_lang()
    if not db_available:
        abort(503)
    if not username or not is_admin:
        abort(403)

    books = current_app.book_repository.list_books(
        viewer_username=username, is_admin=True
    )
    return render_template(
        'admin_books.html',
        ui_lang=ui_lang,
        db_available=db_available,
        username=username,
        is_admin=is_admin,
        books=books,
    )


@bp.route('/api/admin/books/<slug>/moderate', methods=['POST'])
def moderate_book_api(slug):
    db_available, username, is_admin = _viewer_context()
    if not db_available:
        return jsonify({'error': 'Database offline'}), 503
    if not username:
        return jsonify({'error': 'Unauthorized'}), 401
    if not is_admin:
        return jsonify({'error': 'Forbidden'}), 403

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'JSON request body is required.'}), 400

    action = str(data.get('action') or '').strip().lower()
    if action not in ('approve', 'reject'):
        return jsonify({'error': "action must be 'approve' or 'reject'."}), 400

    reason = str(data.get('reason') or '').strip()
    if action == 'reject' and not reason:
        return jsonify({'error': 'Rejection reason is required.'}), 400

    try:
        updated = current_app.book_repository.moderate_book(
            slug,
            approve=(action == 'approve'),
            is_admin=is_admin,
            reason=reason if action == 'reject' else None,
        )
    except BookNotFoundError as exc:
        return jsonify({'error': str(exc)}), 404
    except BookAccessError as exc:
        return jsonify({'error': str(exc)}), 403
    except BookRepositoryError as exc:
        return jsonify({'error': str(exc)}), 400

    return jsonify({'book': updated}), 200
