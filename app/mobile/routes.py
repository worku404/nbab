import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse

from flask import Blueprint, current_app, jsonify, make_response, request, url_for

from app.request_context import viewer_context
from app.services.book_repository import BookAccessPolicy

bp = Blueprint('mobile', __name__)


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
        'has_audio': bool(book.get('has_audio', False)),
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
    from app.routes import _build_book_card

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


def _announcement_value(key: str, max_length: int) -> str:
    value = current_app.config[key]
    if not isinstance(value, str):
        raise TypeError(f"{key} must be a string.")
    value = value.strip()
    if len(value) > max_length:
        raise RuntimeError(f"{key} must be at most {max_length} characters.")
    return value


@bp.route('/api/mobile/v1/app-config')
def mobile_app_config_api():
    announcement_id = _announcement_value('MOBILE_ANNOUNCEMENT_ID', 80)
    title_en = _announcement_value('MOBILE_ANNOUNCEMENT_TITLE_EN', 120)
    title_am = _announcement_value('MOBILE_ANNOUNCEMENT_TITLE_AM', 120)
    body_en = _announcement_value('MOBILE_ANNOUNCEMENT_BODY_EN', 600)
    body_am = _announcement_value('MOBILE_ANNOUNCEMENT_BODY_AM', 600)
    action_url = _announcement_value('MOBILE_ANNOUNCEMENT_URL', 2048)

    configured = any((announcement_id, title_en, title_am, body_en, body_am, action_url))
    announcement = None
    if configured:
        if not announcement_id:
            return jsonify({'error': 'MOBILE_ANNOUNCEMENT_ID is required.'}), 500
        if not (title_en or title_am) or not (body_en or body_am):
            return jsonify({
                'error': 'Configure at least one announcement title and body.'
            }), 500
        if action_url:
            parsed_url = urlparse(action_url)
            if (
                parsed_url.scheme != 'https'
                or not parsed_url.netloc
                or parsed_url.username is not None
                or parsed_url.password is not None
            ):
                return jsonify({
                    'error': 'MOBILE_ANNOUNCEMENT_URL must be an HTTPS URL.'
                }), 500
        announcement = {
            'id': announcement_id,
            'title_en': title_en,
            'title_am': title_am,
            'body_en': body_en,
            'body_am': body_am,
            'action_url': action_url,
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


@bp.route('/api/mobile/v1/admin/usage')
def admin_mobile_usage_api():
    db_available, username, is_admin = viewer_context()
    if not db_available:
        return jsonify({'error': 'Usage metrics are temporarily unavailable.'}), 503
    if not username:
        return jsonify({'error': 'Authentication required.'}), 401
    if not is_admin:
        return jsonify({'error': 'Administrator access required.'}), 403

    db_service = current_app.db_service
    now = datetime.now(UTC)
    if not db_service.is_postgres():
        now = now.replace(tzinfo=None)
    cutoffs = (
        now - timedelta(hours=24),
        now - timedelta(days=7),
        now - timedelta(days=30),
    )
    cursor = db_service.execute("""
        SELECT
            COUNT(*) AS total_installations,
            COALESCE(SUM(CASE WHEN last_seen >= ? THEN 1 ELSE 0 END), 0)
                AS active_installations_24h,
            COALESCE(SUM(CASE WHEN last_seen >= ? THEN 1 ELSE 0 END), 0)
                AS active_installations_7d,
            COALESCE(SUM(CASE WHEN last_seen >= ? THEN 1 ELSE 0 END), 0)
                AS active_installations_30d,
            COALESCE(SUM(launch_count), 0) AS app_opens
        FROM mobile_install_usage
    """, cutoffs)
    row = cursor.fetchone()
    cursor.close()
    if row is None:
        raise RuntimeError('The mobile usage query returned no aggregate row.')
    return jsonify({
        'tracked_installations': int(row['total_installations']),
        'active_installations_24h': int(row['active_installations_24h']),
        'active_installations_7d': int(row['active_installations_7d']),
        'active_installations_30d': int(row['active_installations_30d']),
        'app_opens': int(row['app_opens']),
    })
