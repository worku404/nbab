"""Draft editor page and book/chapter mutation, cover upload, review, and deletion APIs."""

from __future__ import annotations

from flask import abort, current_app, jsonify, render_template, request

from app.request_context import viewer_context as _viewer_context
from app.services.book_access import (
    BookAccessError,
    BookAccessPolicy,
    BookNotFoundError,
    BookRepositoryError,
)
from app.services.books import format_reading_time
from app.services.draft_editor import DraftEditorError
from app.web import _get_ui_lang, bp
from app.web.helpers import _book_cover_url


def _repo_error_response(exc: Exception):
    if isinstance(exc, BookNotFoundError):
        return jsonify({'error': str(exc)}), 404
    if isinstance(exc, BookAccessError):
        return jsonify({'error': str(exc)}), 403
    if isinstance(exc, DraftEditorError):
        return jsonify({'error': str(exc)}), exc.status_code
    return jsonify({'error': str(exc)}), 400


@bp.route('/books/<slug>/edit')
def draft_editor_page(slug):
    db_available, username, is_admin = _viewer_context()
    ui_lang = _get_ui_lang()
    if not db_available:
        abort(503)

    book = current_app.book_repository.get_book(slug)
    if not book or not username or not BookAccessPolicy.can_edit(book, username, is_admin=is_admin):
        abort(404)

    chapters_sidebar = current_app.book_repository.get_chapters_sidebar(slug)
    available_languages = book.get('languages', ['am'])
    requested_language = request.args.get('lang')
    if requested_language is None:
        selected_language = ui_lang if ui_lang in available_languages else available_languages[0]
    else:
        selected_language = requested_language.strip().lower().replace('_', '-').split('-')[0]
        selected_language = {
            'amh': 'am', 'amharic': 'am', 'eng': 'en', 'english': 'en',
        }.get(selected_language, selected_language)
    selected_language_available = selected_language in available_languages

    raw_chapter = request.args.get('chapter')
    selected_chapter_id = None
    selected_chapter = None
    if chapters_sidebar:
        chapter_ids = [int(ch['id']) for ch in chapters_sidebar]
        try:
            candidate_id = int(raw_chapter) if raw_chapter else chapter_ids[0]
        except (ValueError, TypeError):
            candidate_id = chapter_ids[0]
        selected_chapter_id = candidate_id if candidate_id in chapter_ids else chapter_ids[0]
        if selected_language_available:
            selected_chapter = current_app.book_repository.get_chapter(
                slug, selected_chapter_id, language=selected_language
            )

    secs_am = current_app.book_service.get_total_seconds(book, 'am')
    secs_en = current_app.book_service.get_total_seconds(book, 'en')
    cover_url = _book_cover_url(book, 'display')

    return render_template(
        'draft_editor.html',
        ui_lang=ui_lang,
        db_available=db_available,
        username=username,
        is_admin=is_admin,
        book=book,
        cover_url=cover_url,
        read_time_am=format_reading_time(secs_am, 'am'),
        read_time_en=format_reading_time(secs_en, 'en'),
        total_chapters=len(chapters_sidebar),
        chapters_sidebar=chapters_sidebar,
        selected_chapter=selected_chapter,
        selected_chapter_id=selected_chapter_id,
        selected_language=selected_language,
        selected_language_available=selected_language_available,
    )


@bp.route('/api/books/<slug>/metadata', methods=['PATCH'])
def update_book_metadata_api(slug):
    db_available, username, is_admin = _viewer_context()
    if not db_available:
        return jsonify({'error': 'Database offline'}), 503
    if not username:
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'JSON request body is required.'}), 400

    allowed_fields = ('title_en', 'title_am', 'author_en', 'author_am', 'description_en', 'description_am')
    updates = {}
    for key in allowed_fields:
        if key in data:
            val = str(data[key] or '').strip()
            if key in ('title_en', 'title_am') and not val:
                return jsonify({'error': f'{key} cannot be empty.'}), 400
            updates[key] = val

    try:
        updated = current_app.draft_editor_service.update_metadata(
            slug,
            actor_username=username,
            is_admin=is_admin,
            **updates,
        )
    except (BookNotFoundError, BookAccessError, BookRepositoryError, DraftEditorError) as exc:
        return _repo_error_response(exc)

    return jsonify({'book': updated}), 200


@bp.route('/api/books/<slug>/chapters/<int:chapter_id>', methods=['PUT'])
def update_book_chapter_api(slug, chapter_id):
    db_available, username, is_admin = _viewer_context()
    if not db_available:
        return jsonify({'error': 'Database offline'}), 503
    if not username:
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'JSON request body is required.'}), 400

    language = str(data.get('language') or request.args.get('lang') or '').strip().lower() or None
    has_body = 'body_markdown' in data
    title = str(data.get('title') or '').strip() if has_body else data.get('title', '')
    body_markdown = str(data.get('body_markdown') or '') if has_body else None

    try:
        updated = current_app.draft_editor_service.update_chapter(
            slug,
            chapter_id,
            actor_username=username,
            title=title,
            body_markdown=body_markdown,
            is_admin=is_admin,
            language=language,
        )
    except (BookNotFoundError, BookAccessError, BookRepositoryError, DraftEditorError) as exc:
        return _repo_error_response(exc)

    return jsonify({'chapter': updated}), 200


@bp.route('/api/books/<slug>/cover', methods=['POST'])
def update_book_cover_api(slug):
    db_available, username, is_admin = _viewer_context()
    if not db_available:
        return jsonify({'error': 'Database offline'}), 503
    if not username:
        return jsonify({'error': 'Unauthorized'}), 401

    book = current_app.book_repository.get_book(slug)
    if not book:
        return jsonify({'error': f"Book '{slug}' not found."}), 404
    if not BookAccessPolicy.can_edit(book, username, is_admin=is_admin):
        return jsonify({'error': 'You do not have permission to edit this book.'}), 403

    max_cover = current_app.draft_editor_service.MAX_COVER_BYTES
    if request.content_length and request.content_length > max_cover + (64 * 1024):
        return jsonify({'error': 'Cover images must be 5 MB or smaller.'}), 413

    uploaded = request.files.get('cover')
    if not uploaded or not uploaded.filename:
        return jsonify({'error': 'Choose a cover image to upload.'}), 400
    image_bytes = uploaded.stream.read(max_cover + 1)

    try:
        updated = current_app.draft_editor_service.replace_cover(
            slug,
            actor_username=username,
            image_bytes=image_bytes,
            is_admin=is_admin,
            storage_service=current_app.storage_service,
        )
    except (BookNotFoundError, BookAccessError, BookRepositoryError, DraftEditorError) as exc:
        return _repo_error_response(exc)

    return jsonify({
        'book': updated,
        'cover_url': _book_cover_url(updated, 'display'),
    }), 200


@bp.route('/api/books/<slug>/chapters/<int:chapter_id>', methods=['DELETE'])
def delete_book_chapter_api(slug, chapter_id):
    db_available, username, is_admin = _viewer_context()
    if not db_available:
        return jsonify({'error': 'Database offline'}), 503
    if not username:
        return jsonify({'error': 'Unauthorized'}), 401

    try:
        current_app.draft_editor_service.delete_chapter(
            slug,
            chapter_id,
            actor_username=username,
            is_admin=is_admin,
        )
    except (BookNotFoundError, BookAccessError, BookRepositoryError, DraftEditorError) as exc:
        return _repo_error_response(exc)

    return jsonify({'deleted': chapter_id}), 200


@bp.route('/api/books/<slug>/submit-review', methods=['POST'])
def submit_book_review_api(slug):
    db_available, username, is_admin = _viewer_context()
    if not db_available:
        return jsonify({'error': 'Database offline'}), 503
    if not username:
        return jsonify({'error': 'Unauthorized'}), 401

    try:
        updated = current_app.draft_editor_service.submit_for_review(
            slug,
            actor_username=username,
            is_admin=is_admin,
        )
    except (BookNotFoundError, BookAccessError, BookRepositoryError, DraftEditorError) as exc:
        return _repo_error_response(exc)

    return jsonify({'book': updated}), 200


@bp.route('/api/books/<slug>', methods=['DELETE'])
def delete_book_api(slug):
    db_available, username, is_admin = _viewer_context()
    if not db_available:
        return jsonify({'error': 'Database offline'}), 503
    if not username:
        return jsonify({'error': 'Unauthorized'}), 401

    try:
        current_app.draft_editor_service.delete_book(
            slug,
            actor_username=username,
            is_admin=is_admin,
            storage_service=current_app.storage_service,
            job_dispatcher=current_app.job_dispatcher,
        )
    except (BookNotFoundError, BookAccessError, BookRepositoryError, DraftEditorError) as exc:
        return _repo_error_response(exc)

    return jsonify({'deleted': slug}), 200
