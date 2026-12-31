"""Administrator APIs for approving or rejecting public book submissions."""

from flask import current_app, jsonify, request

from app.admin import bp
from app.admin.auth import require_admin_api
from app.services.book_access import (
    BookAccessError,
    BookNotFoundError,
    BookRepositoryError,
)


@bp.route('/api/admin/books/<slug>/moderate', methods=['POST'])
def moderate_book_api(slug):
    username, error_response = require_admin_api()
    if error_response:
        return error_response

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'JSON request body is required.'}), 400
    action = str(data.get('action') or '').strip().lower()
    if action not in {'approve', 'reject'}:
        return jsonify({'error': "action must be 'approve' or 'reject'."}), 400
    reason = str(data.get('reason') or '').strip()
    if action == 'reject' and not reason:
        return jsonify({'error': 'Rejection reason is required.'}), 400

    try:
        book = current_app.book_repository.moderate_book(
            slug,
            approve=action == 'approve',
            is_admin=True,
            reason=reason if action == 'reject' else None,
        )
    except BookNotFoundError as error:
        return jsonify({'error': str(error)}), 404
    except BookAccessError as error:
        return jsonify({'error': str(error)}), 403
    except BookRepositoryError as error:
        return jsonify({'error': str(error)}), 400
    return jsonify({'book': book}), 200


@bp.route('/api/admin/books/<slug>/slug', methods=['PATCH'])
def rename_book_slug_api(slug):
    username, error_response = require_admin_api()
    if error_response:
        return error_response

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'JSON request body is required.'}), 400
    new_slug = data.get('slug')
    if not isinstance(new_slug, str):
        return jsonify({'error': 'slug must be a string.'}), 400

    try:
        existing = current_app.book_service.get_book(
            new_slug.strip().lower(),
            viewer_username=username,
            is_admin=True,
        )
        if existing and existing.get('slug') != slug.strip().lower():
            return jsonify({'error': f"The slug '{new_slug.strip().lower()}' is already in use."}), 409
        book = current_app.book_repository.rename_book_slug(slug, new_slug)
    except BookNotFoundError as error:
        return jsonify({'error': str(error)}), 404
    except BookRepositoryError as error:
        status = 409 if error.code in {'DUPLICATE_SLUG', 'ACTIVE_PDF_JOB'} else 400
        return jsonify({'error': str(error)}), status
    return jsonify({'book': book}), 200
