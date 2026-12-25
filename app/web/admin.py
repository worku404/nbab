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


@bp.route('/api/admin/pro-users', methods=['GET', 'POST'])
def admin_pro_users_api():
    db_available, username, is_admin = _viewer_context()
    if not db_available:
        return jsonify({'error': 'Database offline.'}), 503
    if not username:
        return jsonify({'error': 'Authentication required.'}), 401
    if not is_admin:
        return jsonify({'error': 'Administrator access required.'}), 403

    if request.method == 'GET':
        return jsonify({'users': current_app.pro_service.list_pro_users()}), 200

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'JSON request body is required.'}), 400

    target_username = data.get('username')
    action = str(data.get('action') or '').strip().lower()
    if not isinstance(target_username, str) or not target_username.strip():
        return jsonify({'error': 'A username is required.'}), 400
    target_username = target_username.strip()
    if len(target_username) > 255:
        return jsonify({'error': 'Username must be 255 characters or fewer.'}), 400
    if action not in {'grant', 'revoke'}:
        return jsonify({'error': "action must be 'grant' or 'revoke'."}), 400
    if not current_app.user_service.user_exists(target_username):
        return jsonify({'error': 'That user account does not exist.'}), 404

    if action == 'grant':
        changed = current_app.pro_service.grant_pro(target_username, granted_by=username)
    else:
        changed = current_app.pro_service.revoke_pro(target_username)

    return jsonify({
        'username': target_username,
        'is_pro': action == 'grant',
        'changed': changed,
    }), 200
