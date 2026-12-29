"""Reader engagement APIs: chapter/book likes and reading progress tracking."""

from __future__ import annotations

from flask import current_app, jsonify, request, session

from app.request_context import viewer_context as _viewer_context
from app.web import bp


def _bookmark_access(slug: str):
    db_available, username, is_admin = _viewer_context()
    if not db_available:
        return None, (jsonify({'error': 'Database offline'}), 503)
    if not username:
        return None, (jsonify({'error': 'Sign in required.', 'auth_required': True}), 401)
    book = current_app.book_service.get_book(
        slug, viewer_username=username, is_admin=is_admin
    )
    if not book:
        return None, (jsonify({'error': 'Book not found.'}), 404)
    if not current_app.pro_service.has_feature(username, 'bookmarks'):
        return None, (jsonify({
            'error': 'Chapter bookmarks are a Pro feature.',
            'pro_required': True,
        }), 403)
    return (username, is_admin), None


@bp.route('/api/books/<slug>/bookmarks')
def list_bookmarks_api(slug):
    access, error = _bookmark_access(slug)
    if error:
        return error
    username, _ = access
    chapter_ids = current_app.bookmark_service.list_chapter_ids(username, slug)
    return jsonify({'book_slug': slug, 'chapter_ids': chapter_ids})


@bp.route('/api/books/<slug>/bookmarks/<int:chapter_id>', methods=['PUT', 'DELETE'])
def update_bookmark_api(slug, chapter_id):
    access, error = _bookmark_access(slug)
    if error:
        return error
    username, is_admin = access
    if request.method == 'PUT':
        chapter = current_app.book_service.get_chapter(
            slug,
            chapter_id,
            viewer_username=username,
            is_admin=is_admin,
        )
        if not chapter:
            return jsonify({'error': 'Chapter not found.'}), 404
        current_app.bookmark_service.add(username, slug, chapter_id)
        bookmarked = True
    else:
        current_app.bookmark_service.remove(username, slug, chapter_id)
        bookmarked = False
    return jsonify({
        'book_slug': slug,
        'chapter_id': chapter_id,
        'bookmarked': bookmarked,
    })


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


@bp.route('/api/books/<slug>/progress')
def get_progress(slug):
    if not current_app.db_service.check_availability():
        return jsonify({'error': 'Database offline'}), 503
    username = session.get('username')
    if not username:
        return jsonify({'error': 'Unauthorized'}), 401
    completed = current_app.user_service.get_progress(username, book_slug=slug)
    return jsonify({'completed_chapters': completed, 'book_slug': slug})


@bp.route('/api/books/<slug>/progress/complete', methods=['POST'])
def complete_chapter(slug):
    if not current_app.db_service.check_availability():
        return jsonify({'error': 'Database offline'}), 503
    username = session.get('username')
    if not username:
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json() or {}
    try:
        chapter_id = int(data.get('chapter_id'))
    except (ValueError, TypeError):
        return jsonify({'error': 'Invalid chapter_id'}), 400

    success = current_app.user_service.save_progress(
        username,
        chapter_id,
        completed=True,
        book_slug=slug
    )
    if success:
        completed = current_app.user_service.get_progress(username, book_slug=slug)
        return jsonify({
            'message': 'Progress saved successfully.',
            'completed_chapters': completed,
            'book_slug': slug
        }), 200
    return jsonify({'error': 'Failed to save progress.'}), 500
