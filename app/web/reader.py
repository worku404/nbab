"""Reader page, chapter JSON APIs, legacy section APIs, and audio endpoints."""

from __future__ import annotations

import hashlib
import json
import os

from flask import abort, current_app, jsonify, make_response, render_template, request, send_file, url_for

from app.request_context import viewer_context as _viewer_context
from app.services.background_music import (
    BACKGROUND_MUSIC_CONTENT_TYPE,
    BACKGROUND_MUSIC_OBJECT_KEY,
)
from app.services.books import DEFAULT_BOOK_SLUG
from app.services.storage import StorageConfigurationError, StorageOperationError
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
        'has_audio': bool(book.get('has_audio', False)),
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


@bp.route('/api/reader/background-music')
def background_music_url():
    if current_app.config['PDF_RUNTIME'] == 'local':
        asset_path = current_app.config['BACKGROUND_MUSIC_PATH']
        if not os.path.isfile(asset_path):
            return jsonify({
                'error': 'Background music file is missing from the local audio directory.',
                'code': 'BACKGROUND_MUSIC_MISSING',
            }), 503
        return jsonify({'url': url_for('main.background_music_file')}), 200

    try:
        if not current_app.storage_service.object_exists(BACKGROUND_MUSIC_OBJECT_KEY):
            return jsonify({
                'error': 'Background music is not uploaded to B2. Run `python -m worker.upload_background_music` after configuring B2 credentials.',
                'code': 'BACKGROUND_MUSIC_MISSING',
            }), 503
        signed_url = current_app.storage_service.create_presigned_download_url(
            BACKGROUND_MUSIC_OBJECT_KEY, expires_in=3600
        )
    except (StorageConfigurationError, StorageOperationError) as exc:
        return jsonify({'error': str(exc), 'code': exc.code}), 503
    return jsonify({'url': signed_url}), 200


@bp.route('/api/reader/background-music/file')
def background_music_file():
    if current_app.config['PDF_RUNTIME'] != 'local':
        return jsonify({'error': 'Local background music route is unavailable in remote runtime.'}), 404
    asset_path = current_app.config['BACKGROUND_MUSIC_PATH']
    if not os.path.isfile(asset_path):
        return jsonify({
            'error': 'Background music file is missing from the local audio directory.',
            'code': 'BACKGROUND_MUSIC_MISSING',
        }), 503
    response = send_file(
        asset_path,
        mimetype=BACKGROUND_MUSIC_CONTENT_TYPE,
        conditional=True,
        max_age=3600,
    )
    response.headers['Accept-Ranges'] = 'bytes'
    return response


@bp.route('/api/sections/<int:section_id>')
def get_section_api(section_id):
    lang = request.args.get('lang', 'am')
    return _chapter_json_payload(DEFAULT_BOOK_SLUG, section_id, lang)


@bp.route('/api/sections/<int:section_id>/audio')
def get_section_audio_api(section_id):
    lang = request.args.get('lang', 'am')
    section = current_app.content_service.get_section(section_id, lang=lang)
    if not section:
        return jsonify({'error': 'Section not found'}), 404

    body_text = section.get('body', '').strip()
    if not body_text:
        return jsonify({'error': 'Cannot play audio for empty content'}), 400

    audio_path = current_app.tts_service.get_audio_path(body_text, lang=lang)
    if audio_path and os.path.exists(audio_path):
        mimetype = 'audio/mpeg' if audio_path.endswith('.mp3') else 'audio/wav'
        response = send_file(
            audio_path,
            mimetype=mimetype,
            as_attachment=False,
            max_age=31536000,
            conditional=True
        )
        response.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
        response.headers['Accept-Ranges'] = 'bytes'
        return response

    error_msg = (
        'English audio for this law has not been generated yet.'
        if lang == 'en'
        else 'የዚህ ሕግ ድምጽ ገና አልተዘጋጀም። በቅርቡ ይደርሳል! (Audio for this law has not been generated yet.)'
    )
    return jsonify({
        'error': error_msg,
        'details': 'AUDIO_NOT_READY'
    }), 503
