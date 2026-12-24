"""Reader engagement APIs: chapter/book likes and reading progress tracking."""

from __future__ import annotations

from flask import current_app, jsonify, request, session

from app.request_context import viewer_context as _viewer_context
from app.services.books import DEFAULT_BOOK_SLUG
from app.web import bp


@bp.route('/api/books/<slug>/chapters/<int:chapter_id>/like', methods=['POST'])
def like_book_chapter_api(slug, chapter_id):
    db_available, username, is_admin = _viewer_context()
    if not db_available:
        return jsonify({'error': 'የውሂብ ጎታው መስመር ላይ አይደለም። (Database is offline. Liking is temporarily unavailable.)'}), 503

    chapter = current_app.book_service.get_chapter(
        slug, chapter_id, viewer_username=username, is_admin=is_admin
    )
    if not chapter:
        return jsonify({'error': 'Section not found'}), 404

    if not username:
        return jsonify({
            'error': 'ሕጉን ለመውደድ እባክዎ ይግቡ (Please log in to like this law.)',
            'auth_required': True
        }), 401

    likes_count, is_liked = current_app.likes_service.toggle_like(username, chapter_id, book_slug=slug)
    return jsonify({
        'likes': likes_count,
        'liked': is_liked
    })


@bp.route('/api/books/<slug>/like', methods=['POST'])
def like_book_api(slug):
    db_available, username, is_admin = _viewer_context()
    if not db_available:
        return jsonify({'error': 'የውሂብ ጎታው መስመር ላይ አይደለም። (Database is offline.)'}), 503

    book = current_app.book_service.get_book(slug, viewer_username=username, is_admin=is_admin)
    if not book:
        return jsonify({'error': 'Book not found'}), 404

    if not username:
        return jsonify({
            'error': 'መጽሐፉን ለመውደድ እባክዎ ይግቡ (Please log in to like this book.)',
            'auth_required': True
        }), 401

    likes_count, is_liked = current_app.likes_service.toggle_book_like(username, slug)
    return jsonify({
        'likes': likes_count,
        'liked': is_liked
    })


@bp.route('/api/sections/<int:section_id>/like', methods=['POST'])
def like_section_api(section_id):
    return like_book_chapter_api(DEFAULT_BOOK_SLUG, section_id)


@bp.route('/api/progress')
@bp.route('/api/books/<slug>/progress')
def get_progress(slug=DEFAULT_BOOK_SLUG):
    if not current_app.db_service.check_availability():
        return jsonify({'error': 'Database offline'}), 503
    username = session.get('username')
    if not username:
        return jsonify({'error': 'Unauthorized'}), 401
    completed = current_app.user_service.get_progress(username, book_slug=slug)
    return jsonify({
        'completed_laws': completed,
        'completed_chapters': completed,
        'book_slug': slug
    })


@bp.route('/api/progress/complete', methods=['POST'])
@bp.route('/api/books/<slug>/progress/complete', methods=['POST'])
def complete_law(slug=None):
    if not current_app.db_service.check_availability():
        return jsonify({'error': 'Database offline'}), 503
    username = session.get('username')
    if not username:
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json() or {}
    target_slug = slug or data.get('book_slug') or DEFAULT_BOOK_SLUG
    raw_id = data.get('chapter_id') if data.get('chapter_id') is not None else data.get('law_id')

    try:
        chapter_id = int(raw_id)
    except (ValueError, TypeError):
        return jsonify({'error': 'Invalid chapter_id'}), 400

    success = current_app.user_service.save_progress(
        username,
        chapter_id,
        completed=True,
        book_slug=target_slug
    )
    if success:
        completed = current_app.user_service.get_progress(username, book_slug=target_slug)
        return jsonify({
            'message': 'Progress saved successfully.',
            'completed_laws': completed,
            'completed_chapters': completed,
            'book_slug': target_slug
        }), 200
    return jsonify({'error': 'Failed to save progress.'}), 500
