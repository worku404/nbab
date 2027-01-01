import hashlib
import json
import uuid
from datetime import datetime, timedelta, timezone

from flask import Blueprint, current_app, jsonify, make_response, request, url_for

from app.request_context import viewer_context
from app.services.book_access import BookAccessPolicy
from app.services import mobile_announcements
from app.services.reading_stats import build_reading_stats

bp = Blueprint('mobile', __name__)


def _parse_completion_time(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        timestamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    if timestamp.tzinfo is None:
        return None
    timestamp = timestamp.astimezone(timezone.utc)
    if timestamp > datetime.now(timezone.utc) + timedelta(minutes=5):
        return None
    return timestamp.replace(tzinfo=None).isoformat(sep=' ')


def _book_summary(
    book: dict,
    *,
    username: str | None,
    is_admin: bool,
) -> dict:
    slug = str(book['slug'])
    return {
        'slug': slug,
        'title_en': str(book.get('title_en') or ''),
        'title_am': str(book.get('title_am') or ''),
        'author_en': str(book.get('author_en') or ''),
        'author_am': str(book.get('author_am') or ''),
        'description_en': str(book.get('description_en') or ''),
        'description_am': str(book.get('description_am') or ''),
        'languages': list(book.get('languages') or []),
        'status': str(book.get('status') or 'public'),
        'source': str(book.get('source') or 'filesystem'),
        'stats': book.get('stats') or {},
        'chapter_label_en': str(book.get('chapter_label_en') or 'Chapter'),
        'chapter_label_am': str(book.get('chapter_label_am') or 'ምዕራፍ'),
        'updated_at': str(book.get('updated_at') or ''),
        'cover_url': url_for('main.book_cover', slug=slug, size='display'),
        'cover_thumb_url': url_for('main.book_cover', slug=slug, size='thumb'),
        'can_edit': BookAccessPolicy.can_edit(
            book,
            actor_username=username,
            is_admin=is_admin,
        ),
    }


@bp.route('/api/mobile/v1/stats')
def reading_stats_api():
    db_available, username, is_admin = viewer_context()
    if not db_available:
        return jsonify({'error': 'Database offline'}), 503
    if not username:
        return jsonify({'error': 'Sign in required.', 'auth_required': True}), 401

    language = request.args.get('lang') or request.cookies.get('lang') or 'am'
    if language not in ('am', 'en'):
        return jsonify({'error': 'lang must be am or en.'}), 400

    stats = build_reading_stats(
        current_app.user_service,
        current_app.book_service,
        username=username,
        language=language,
        is_admin=is_admin,
    )
    response = jsonify({'api_version': 1, **stats})
    response.headers['Cache-Control'] = 'private, no-store'
    return response


@bp.route('/api/mobile/v1/stats/completions', methods=['POST'])
def sync_reading_completion_api():
    db_available, username, is_admin = viewer_context()
    if not db_available:
        return jsonify({'error': 'Database offline'}), 503
    if not username:
        return jsonify({'error': 'Sign in required.', 'auth_required': True}), 401

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'A JSON request body is required.'}), 400
    slug = data.get('book_slug')
    chapter_id = data.get('chapter_id')
    language = data.get('language')
    completed_at = _parse_completion_time(data.get('completed_at'))
    if not isinstance(slug, str) or not slug.strip():
        return jsonify({'error': 'book_slug is required.'}), 400
    if isinstance(chapter_id, bool) or not isinstance(chapter_id, int) or chapter_id < 1:
        return jsonify({'error': 'chapter_id must be a positive integer.'}), 400
    if not isinstance(language, str) or language not in ('am', 'en'):
        return jsonify({'error': 'language must be am or en.'}), 400
    if completed_at is None:
        return jsonify({'error': 'completed_at must be a valid, non-future ISO timestamp.'}), 400

    book = current_app.book_service.get_book(
        slug.strip(),
        viewer_username=username,
        is_admin=is_admin,
    )
    if not book:
        return jsonify({'error': 'Book not found.'}), 404
    if current_app.book_service.get_chapter_word_count(
        book, chapter_id, language
    ) is None:
        return jsonify({'error': 'Chapter not found.'}), 404

    saved = current_app.user_service.save_progress(
        username,
        chapter_id,
        slug.strip(),
        completed=True,
        completed_at=completed_at,
    )
    if not saved:
        return jsonify({'error': 'Failed to sync reading progress.'}), 500

    return jsonify({
        'book_slug': slug.strip(),
        'chapter_id': chapter_id,
        'synced': True,
    })


@bp.route('/api/mobile/v1/catalog')
def catalog_api():
    db_available, username, is_admin = viewer_context()
    try:
        page = int(request.args.get('page', '1'))
        per_page = int(request.args.get('per_page', '20'))
    except (TypeError, ValueError):
        return jsonify({'error': 'page and per_page must be integers.'}), 400
    if page < 1 or per_page < 1 or per_page > 50:
        return jsonify({
            'error': 'page must be positive and per_page must be between 1 and 50.'
        }), 400

    books = current_app.book_service.get_all_books(
        viewer_username=username,
        is_admin=is_admin,
    )
    from app.web.helpers import _build_book_card

    ui_lang = request.args.get('lang') or request.cookies.get('lang') or 'am'
    ui_lang = 'en' if ui_lang == 'en' else 'am'
    enrolled_counts = (
        current_app.user_service.get_all_enrollment_counts()
        if db_available
        else {}
    )
    book_likes = (
        current_app.likes_service.get_all_book_likes()
        if db_available
        else {}
    )
    user_states = (
        current_app.user_service.get_user_book_states(username)
        if db_available and username
        else {}
    )
    user_liked_slugs = (
        current_app.likes_service.get_user_liked_books(username)
        if db_available and username
        else set()
    )

    recent_rank_by_slug = {}
    if db_available and username:
        recent_rank_by_slug = {
            row['book_slug']: index
            for index, row in enumerate(
                current_app.user_service.get_recent_enrollments(username, limit=4)
            )
        }

    start = (page - 1) * per_page
    items = books[start:start + per_page]
    catalog_items = []
    for book in items:
        card = _build_book_card(
            book,
            enrolled_counts,
            book_likes,
            user_states,
            user_liked_slugs,
            ui_lang,
        )
        summary = _book_summary(book, username=username, is_admin=is_admin)
        summary.update({
            key: card[key]
            for key in (
                'enrolled_count',
                'likes_count',
                'user_liked',
                'enrolled',
                'last_chapter_id',
                'completed_count',
                'total_chapters',
                'progress_percent',
                'total_seconds_am',
                'total_seconds_en',
                'read_time_am',
                'read_time_en',
            )
        })
        summary['total_chapters_am'] = current_app.book_service.get_chapter_count(
            book,
            'am',
        )
        summary['total_chapters_en'] = current_app.book_service.get_chapter_count(
            book,
            'en',
        )
        if book['slug'] in recent_rank_by_slug:
            summary['recent_rank'] = recent_rank_by_slug[book['slug']]
        catalog_items.append(summary)

    return jsonify({
        'api_version': 1,
        'books': catalog_items,
        'page': page,
        'per_page': per_page,
        'total_books': len(books),
        'has_more': start + per_page < len(books),
    })


@bp.route('/api/mobile/v1/books/<slug>/manifest')
def book_manifest_api(slug: str):
    _, username, is_admin = viewer_context()
    book = current_app.book_service.get_book(
        slug,
        viewer_username=username,
        is_admin=is_admin,
    )
    if not book:
        return jsonify({'error': 'Book not found.'}), 404

    summary = _book_summary(book, username=username, is_admin=is_admin)
    sidebar = current_app.book_service.get_chapters_sidebar(
        slug,
        viewer_username=username,
        is_admin=is_admin,
    )
    chapters: list[dict] = []
    for item in sidebar:
        chapter_id = int(item['id'])
        for language in summary['languages']:
            chapter = current_app.book_service.get_chapter(
                slug,
                chapter_id,
                lang=language,
                viewer_username=username,
                is_admin=is_admin,
            )
            if not chapter:
                continue
            chapters.append({
                'id': chapter_id,
                'language': language,
                'title': str(chapter.get('title') or ''),
                'label': str(
                    (item.get('label_en') if language == 'en' else item.get('label'))
                    or ''
                ),
                'word_count': int(chapter.get('word_count') or 0),
                'reading_seconds': int(chapter.get('reading_seconds') or 0),
                'download_url': url_for(
                    'main.get_book_chapter_api',
                    slug=slug,
                    chapter_id=chapter_id,
                    lang=language,
                ),
            })

    revision_source = {
        'book': summary,
        'chapters': [
            {key: chapter[key] for key in ('id', 'language', 'title', 'word_count')}
            for chapter in chapters
        ],
    }
    revision = hashlib.sha256(
        json.dumps(
            revision_source,
            ensure_ascii=False,
            sort_keys=True,
            separators=(',', ':'),
        ).encode('utf-8')
    ).hexdigest()
    response = make_response(jsonify({
        'api_version': 1,
        'revision': revision,
        'book': summary,
        'chapters': chapters,
    }))
    response.set_etag(revision)
    response.headers['Cache-Control'] = 'private, max-age=0, must-revalidate'
    response.make_conditional(request)
    return response


@bp.route('/api/mobile/v1/app-config')
def mobile_app_config_api():
    settings, _ = mobile_announcements.load_settings(
        current_app.db_service,
        current_app.config,
    )
    announcement = None
    if settings['enabled']:
        error = mobile_announcements.publish_error(settings)
        if error:
            return jsonify({'error': error}), 500
        announcement = {
            field: settings[field]
            for field in mobile_announcements.FIELDS
        }

    response = make_response(jsonify({'announcement': announcement}))
    response.headers['Cache-Control'] = 'no-store'
    return response


@bp.route('/api/mobile/v1/telemetry/launch', methods=['POST'])
def record_mobile_launch():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'A JSON request body is required.'}), 400

    raw_installation_id = data.get('installation_id')
    if not isinstance(raw_installation_id, str):
        return jsonify({'error': 'installation_id must be a UUID v4.'}), 400
    try:
        installation_id = uuid.UUID(raw_installation_id)
    except ValueError:
        return jsonify({'error': 'installation_id must be a UUID v4.'}), 400
    if (
        installation_id.version != 4
        or str(installation_id) != raw_installation_id.lower()
    ):
        return jsonify({'error': 'installation_id must be a UUID v4.'}), 400

    if not current_app.db_service.check_availability():
        return jsonify({'error': 'Usage metrics are temporarily unavailable.'}), 503

    installation_hash = hashlib.sha256(installation_id.bytes).hexdigest()
    cursor = current_app.db_service.execute("""
        INSERT INTO mobile_install_usage (installation_hash, launch_count)
        VALUES (?, 1)
        ON CONFLICT (installation_hash) DO UPDATE SET
            last_seen = CURRENT_TIMESTAMP,
            launch_count = mobile_install_usage.launch_count + 1
    """, (installation_hash,))
    cursor.close()
    current_app.db_service.commit()
    return jsonify({'recorded': True}), 202
