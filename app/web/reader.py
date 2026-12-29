"""Reader pages and book chapter APIs."""

from __future__ import annotations

import hashlib
import json

from flask import abort, current_app, jsonify, make_response, render_template, request

from app.request_context import viewer_context as _viewer_context
from app.web import _get_ui_lang, bp


@bp.route('/books/<slug>/read')
def read_book(slug):
    ui_lang = _get_ui_lang()
    db_available, username, is_admin = _viewer_context()
    book = current_app.book_service.get_book(slug, viewer_username=username, is_admin=is_admin)
    if not book:
        abort(404)

    sections = current_app.book_service.get_chapters_sidebar(slug, viewer_username=username, is_admin=is_admin)
    valid_ids = {s['id'] for s in sections}

    # Resolve requested chapter (?chapter= or legacy ?law=)
    chapter_param = request.args.get('chapter') or request.args.get('law')
    chapter_id = None
    if chapter_param:
        try:
            candidate = int(chapter_param)
            if candidate in valid_ids:
                chapter_id = candidate
        except ValueError:
            chapter_id = None

    if chapter_id is None and username and db_available:
        enrollment = current_app.user_service.get_enrollment(username, slug)
        if enrollment and enrollment['last_chapter_id'] in valid_ids:
            chapter_id = enrollment['last_chapter_id']

    if chapter_id is None:
        chapter_id = sections[0]['id'] if sections else 1

    active_section = current_app.book_service.get_chapter(
        slug, chapter_id, lang=ui_lang, viewer_username=username, is_admin=is_admin
    )
    if not active_section:
        language_unavailable = ui_lang not in book.get('languages', [])
        chapter_version_missing = not language_unavailable
        label_prefix = book.get(
            'chapter_label_en' if ui_lang == 'en' else 'chapter_label_am',
            'Chapter' if ui_lang == 'en' else 'ምዕራፍ',
        )
        active_section = {
            'id': chapter_id,
            'label': f'{label_prefix} {chapter_id}',
            'title': '',
            'body': '',
            'body_html': '',
            'format': book.get('format', 'markdown'),
            'language': ui_lang,
            'exact_language': not language_unavailable,
            'language_unavailable': language_unavailable,
            'chapter_version_missing': chapter_version_missing,
            'reading_seconds': 0,
        }

    chapter_ids = [int(section['id']) for section in sections]
    try:
        active_chapter_index = chapter_ids.index(chapter_id)
    except ValueError:
        active_chapter_index = -1
    previous_chapter_id = (
        chapter_ids[active_chapter_index - 1] if active_chapter_index > 0 else None
    )
    next_chapter_id = (
        chapter_ids[active_chapter_index + 1]
        if 0 <= active_chapter_index < len(chapter_ids) - 1
        else None
    )

    completed_laws = []
    if username and db_available:
        completed_laws = current_app.user_service.get_progress(username, book_slug=slug)
        # Update last_read_at and last_chapter_id if already enrolled
        current_app.user_service.touch_book_activity(username, slug, chapter_id)

    if db_available and username:
        likes_count = current_app.likes_service.get_likes(chapter_id, book_slug=slug)
        has_liked = current_app.likes_service.has_liked(username, chapter_id, book_slug=slug)
    elif db_available:
        likes_count = current_app.likes_service.get_likes(chapter_id, book_slug=slug)
        has_liked = False
    else:
        likes_count = 0
        has_liked = False

    book_meta = {
        'slug': slug,
        'title_en': book['title_en'],
        'title_am': book['title_am'],
        'format': book['format'],
        'languages': book.get('languages', []),
        'chapter_label_en': book.get('chapter_label_en', 'Chapter'),
        'chapter_label_am': book.get('chapter_label_am', 'ምዕራፍ'),
        'total_chapters': len(sections),
    }

    return render_template(
        'index.html',
        book=book_meta,
        sections=sections,
        active_section=active_section,
        likes_count=likes_count,
        has_liked=has_liked,
        username=username,
        completed_laws=completed_laws,
        previous_chapter_id=previous_chapter_id,
        next_chapter_id=next_chapter_id,
        db_available=db_available,
        ui_lang=ui_lang
    )


def _chapter_json_payload(slug: str, chapter_id: int, lang: str):
    db_available, username, is_admin = _viewer_context()
    book = current_app.book_service.get_book(slug, viewer_username=username, is_admin=is_admin)
    if not book:
        return jsonify({'error': 'Book not found'}), 404

    requested_lang = (lang or 'am').strip().lower()
    chapter = current_app.book_service.get_chapter(
        slug, chapter_id, lang=requested_lang, viewer_username=username, is_admin=is_admin
    )
    if not chapter:
        chapter_ids = {
            int(item['id'])
            for item in current_app.book_service.get_chapters_sidebar(
                slug, viewer_username=username, is_admin=is_admin
            )
        }
        if requested_lang not in book.get('languages', []) or chapter_id in chapter_ids:
            return jsonify({
                'error': f"Chapter {chapter_id} is not available in '{requested_lang}'.",
                'code': 'LANGUAGE_UNAVAILABLE',
                'available_languages': book.get('languages', []),
            }), 404
        return jsonify({'error': 'Chapter not found.', 'code': 'CHAPTER_NOT_FOUND'}), 404
    if db_available and username:
        likes_count = current_app.likes_service.get_likes(chapter_id, book_slug=slug)
        has_liked = current_app.likes_service.has_liked(username, chapter_id, book_slug=slug)
        current_app.user_service.touch_book_activity(username, slug, chapter_id)
    elif db_available:
        likes_count = current_app.likes_service.get_likes(chapter_id, book_slug=slug)
        has_liked = False
    else:
        likes_count = 0
        has_liked = False

    payload = {
        'id': chapter['id'],
        'book_slug': slug,
        'label': chapter['label'],
        'title': chapter['title'],
        'body': chapter['body'],
        'body_html': chapter.get('body_html'),
        'format': chapter['format'],
        'language': chapter['language'],
        'exact_language': chapter.get('exact_language', True),
        'available_languages': book.get('languages', []),
        'likes': likes_count,
        'liked': has_liked,
        'reading_seconds': chapter.get('reading_seconds', 0)
    }
    revision = hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')
    ).hexdigest()
    response = make_response(jsonify(payload))
    response.set_etag(revision)
    response.headers['Cache-Control'] = 'private, max-age=0, must-revalidate'
    response.make_conditional(request)
    return response


@bp.route('/api/books/<slug>/chapters/<int:chapter_id>')
def get_book_chapter_api(slug, chapter_id):
    lang = request.args.get('lang', 'am')
    return _chapter_json_payload(slug, chapter_id, lang)
