import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import urlparse

from flask import Blueprint, current_app, jsonify, make_response, request, url_for

from app.request_context import viewer_context
from app.services.book_access import BookAccessPolicy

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


_ANNOUNCEMENT_SETTING_KEY = 'mobile_announcement'
_ANNOUNCEMENT_FIELDS = {
    'id': (80, 'MOBILE_ANNOUNCEMENT_ID'),
    'title_en': (120, 'MOBILE_ANNOUNCEMENT_TITLE_EN'),
    'title_am': (120, 'MOBILE_ANNOUNCEMENT_TITLE_AM'),
    'body_en': (600, 'MOBILE_ANNOUNCEMENT_BODY_EN'),
    'body_am': (600, 'MOBILE_ANNOUNCEMENT_BODY_AM'),
    'action_url': (2048, 'MOBILE_ANNOUNCEMENT_URL'),
}


def _clean_announcement_fields(values: dict) -> dict:
    cleaned = {}
    for field, (max_length, env_key) in _ANNOUNCEMENT_FIELDS.items():
        value = values.get(field, '')
        if not isinstance(value, str):
            raise TypeError(f'{env_key} must be a string.')
        value = value.strip()
        if len(value) > max_length:
            raise ValueError(f'{env_key} must be at most {max_length} characters.')
        cleaned[field] = value
    return cleaned


def _load_announcement_settings() -> tuple[dict, str]:
    db_service = current_app.db_service
    if db_service.check_availability():
        cursor = db_service.execute(
            'SELECT setting_value FROM site_settings WHERE setting_key = ?',
            (_ANNOUNCEMENT_SETTING_KEY,),
        )
        row = cursor.fetchone()
        cursor.close()
        if row is not None:
            try:
                stored = json.loads(row['setting_value'])
            except (TypeError, json.JSONDecodeError) as error:
                raise RuntimeError('Stored mobile announcement settings are invalid.') from error
            if not isinstance(stored, dict) or not isinstance(stored.get('enabled'), bool):
                raise RuntimeError('Stored mobile announcement settings are invalid.')
            try:
                values = _clean_announcement_fields(stored)
            except (TypeError, ValueError) as error:
                raise RuntimeError(str(error)) from error
            return {'enabled': stored['enabled'], **values}, 'database'

    environment_values = {
        field: current_app.config.get(env_key, '')
        for field, (_, env_key) in _ANNOUNCEMENT_FIELDS.items()
    }
    try:
        values = _clean_announcement_fields(environment_values)
    except (TypeError, ValueError) as error:
        raise RuntimeError(str(error)) from error
    return {'enabled': any(values.values()), **values}, 'environment'


def _announcement_publish_error(settings: dict) -> str | None:
    if not settings['id']:
        return 'An announcement ID is required.'
    if not (settings['title_en'] or settings['title_am']):
        return 'Provide a title in English or Amharic.'
    if not (settings['body_en'] or settings['body_am']):
        return 'Provide a message in English or Amharic.'
    if settings['action_url']:
        try:
            parsed_url = urlparse(settings['action_url'])
            port = parsed_url.port
            valid_url = (
                parsed_url.scheme == 'https'
                and parsed_url.hostname is not None
                and parsed_url.username is None
                and parsed_url.password is None
                and (port is None or 1 <= port <= 65535)
            )
        except ValueError:
            valid_url = False
        if not valid_url:
            return 'The announcement link must be a valid HTTPS URL.'
    return None


def _admin_announcement_response(settings: dict, source: str):
    return jsonify({**settings, 'source': source})


@bp.route('/api/mobile/v1/app-config')
def mobile_app_config_api():
    settings, _ = _load_announcement_settings()
    announcement = None
    if settings['enabled']:
        error = _announcement_publish_error(settings)
        if error:
            return jsonify({'error': error}), 500
        announcement = {
            field: settings[field]
            for field in _ANNOUNCEMENT_FIELDS
        }

    response = make_response(jsonify({'announcement': announcement}))
    response.headers['Cache-Control'] = 'no-store'
    return response


@bp.route(
    '/api/mobile/v1/admin/announcement',
    methods=['GET', 'PUT', 'DELETE'],
)
def admin_mobile_announcement_api():
    db_available, username, is_admin = viewer_context()
    if not db_available:
        return jsonify({'error': 'Announcement settings are temporarily unavailable.'}), 503
    if not username:
        return jsonify({'error': 'Authentication required.'}), 401
    if not is_admin:
        return jsonify({'error': 'Administrator access required.'}), 403

    db_service = current_app.db_service
    if request.method == 'GET':
        settings, source = _load_announcement_settings()
        return _admin_announcement_response(settings, source)

    if request.method == 'DELETE':
        cursor = db_service.execute(
            'DELETE FROM site_settings WHERE setting_key = ?',
            (_ANNOUNCEMENT_SETTING_KEY,),
        )
        cursor.close()
        db_service.commit()
        settings, source = _load_announcement_settings()
        return _admin_announcement_response(settings, source)

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'A JSON request body is required.'}), 400
    enabled = data.get('enabled', True)
    if not isinstance(enabled, bool):
        return jsonify({'error': 'enabled must be a boolean.'}), 400
    try:
        values = _clean_announcement_fields(data)
    except (TypeError, ValueError) as error:
        return jsonify({'error': str(error)}), 400
    settings = {'enabled': enabled, **values}
    if enabled:
        error = _announcement_publish_error(settings)
        if error:
            return jsonify({'error': error}), 400

    cursor = db_service.execute("""
        INSERT INTO site_settings (setting_key, setting_value)
        VALUES (?, ?)
        ON CONFLICT (setting_key) DO UPDATE SET
            setting_value = excluded.setting_value,
            updated_at = CURRENT_TIMESTAMP
    """, (
        _ANNOUNCEMENT_SETTING_KEY,
        json.dumps(settings, ensure_ascii=False, separators=(',', ':')),
    ))
    cursor.close()
    db_service.commit()
    return _admin_announcement_response(settings, 'database')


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
