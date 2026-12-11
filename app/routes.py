import hashlib
import io
import math
import os
import re
import uuid
from functools import lru_cache
from pathlib import Path
from datetime import datetime, timezone
from flask import Blueprint, render_template, current_app, request, jsonify, send_file, session, redirect, url_for, abort, make_response
from html import escape as html_escape
from urllib.parse import unquote, urlsplit
from app.services.background_music import (
    BACKGROUND_MUSIC_CONTENT_TYPE,
    BACKGROUND_MUSIC_OBJECT_KEY,
)
from app.services.books import DEFAULT_BOOK_SLUG, format_reading_time
from app.services.book_repository import (
    BookAccessError,
    BookAccessPolicy,
    BookNotFoundError,
    BookRepositoryError,
    BookStatus,
)
from app.services.dispatcher import DispatcherConfigError, DispatcherError
from app.services.image_optimizer import (
    CoverVariant,
    ImageOptimizationError,
    optimize_cover_image,
    optimize_cover_variants,
)
from app.services.pdf_jobs import (
    ActiveJobExistsError,
    JobStatus,
    PdfJobError,
    PdfJobRepository,
    PdfJobValidationError,
    UploadQuotaExceededError,
)
from app.services.storage import StorageConfigurationError, StorageOperationError

bp = Blueprint('main', __name__)

BOOKS_PER_PAGE = 12


def _get_ui_lang() -> str:
    lang = request.args.get('lang') or request.cookies.get('lang') or 'am'
    return 'en' if lang == 'en' else 'am'


def _viewer_context() -> tuple[bool, str | None, bool]:
    """Returns (db_available, username, is_admin) for the current request."""
    db_available = current_app.db_service.check_availability()
    username = session.get('username') if db_available else None
    is_admin = current_app.user_service.is_admin(username) if (db_available and username) else False
    return db_available, username, is_admin


@bp.app_context_processor
def inject_viewer_flags():
    _, username, is_admin = _viewer_context()
    return {'nav_is_admin': is_admin, 'nav_logged_in': bool(username)}


def _build_book_card(book: dict, enrolled_counts: dict, book_likes: dict, user_states: dict, user_liked_slugs: set, ui_lang: str) -> dict:
    slug = book['slug']
    secs_am = current_app.book_service.get_total_seconds(book, 'am')
    secs_en = current_app.book_service.get_total_seconds(book, 'en')
    total_chapters = current_app.book_service.get_chapter_count(book, ui_lang)

    user_state = user_states.get(slug)
    completed_count = user_state['completed_count'] if user_state else 0
    percent = min(100, round((completed_count / total_chapters) * 100)) if total_chapters > 0 else 0

    cover_url = _book_cover_url(book, 'display')
    cover_thumb_url = _book_cover_url(book, 'thumb')
    languages = book.get('languages', [])

    return {
        'slug': slug,
        'title_en': book['title_en'],
        'title_am': book['title_am'],
        'author_en': book.get('author_en', ''),
        'author_am': book.get('author_am', book.get('author_en', '')),
        'description_en': book.get('description_en', ''),
        'description_am': book.get('description_am', ''),
        'cover_url': cover_url,
        'cover_thumb_url': cover_thumb_url,
        'languages': languages,
        'has_audio': bool(book.get('has_audio', False)),
        'enrolled_count': enrolled_counts.get(slug, 0),
        'likes_count': book_likes.get(slug, 0),
        'user_liked': slug in user_liked_slugs,
        'enrolled': bool(user_state),
        'last_chapter_id': user_state['last_chapter_id'] if user_state else 1,
        'completed_count': completed_count,
        'total_chapters': total_chapters,
        'progress_percent': percent,
        'total_seconds_am': secs_am,
        'total_seconds_en': secs_en,
        'read_time_am': format_reading_time(secs_am, 'am'),
        'read_time_en': format_reading_time(secs_en, 'en'),
    }


def _recommendation_score(card: dict) -> float:
    """
    Simple deterministic recommendation score:
    rewards book likes, enrolled readers, and approachable reading time.
    """
    secs = card['total_seconds_am'] or card['total_seconds_en'] or 0
    quick_bonus = 4 if 0 < secs <= 3600 else (2 if secs <= 12000 else 0)
    return (card['likes_count'] * 3) + (card['enrolled_count'] * 2) + quick_bonus


# --- Platform Pages: Home, Books Catalog, Book Overview/Enrollment ---

@bp.route('/')
def home():
    # Preserve shared legacy deep links like /?law=3
    if 'law' in request.args:
        return redirect(url_for('main.read_book', slug=DEFAULT_BOOK_SLUG, law=request.args.get('law')))

    ui_lang = _get_ui_lang()
    db_available, username, is_admin = _viewer_context()

    books = current_app.book_service.get_all_books(viewer_username=username, is_admin=is_admin)
    enrolled_counts = current_app.user_service.get_all_enrollment_counts() if db_available else {}
    book_likes = current_app.likes_service.get_all_book_likes() if db_available else {}
    user_states = current_app.user_service.get_user_book_states(username) if (db_available and username) else {}
    user_liked_slugs = current_app.likes_service.get_user_liked_books(username) if (db_available and username) else set()

    cards_by_slug = {}
    all_cards = []
    for book in books:
        card = _build_book_card(book, enrolled_counts, book_likes, user_states, user_liked_slugs, ui_lang)
        cards_by_slug[card['slug']] = card
        all_cards.append(card)

    # Most recent 4 books for logged-in user
    recent_books = []
    if db_available and username:
        recent_rows = current_app.user_service.get_recent_enrollments(username, limit=4)
        for row in recent_rows:
            card = cards_by_slug.get(row['book_slug'])
            if card:
                recent_books.append(card)

    # Simple recommendation algorithm: top 4-6 books (prioritize unread books first)
    unread_cards = [c for c in all_cards if not c['enrolled']]
    pool = unread_cards if unread_cards else all_cards
    recommended_books = sorted(pool, key=_recommendation_score, reverse=True)[:6]

    featured_book = (
        recent_books[0]
        if recent_books
        else (recommended_books[0] if recommended_books else None)
    )

    return render_template(
        'home.html',
        recent_books=recent_books,
        recommended_books=recommended_books,
        featured_book=featured_book,
        username=username,
        db_available=db_available,
        ui_lang=ui_lang
    )


@bp.route('/books')
def books_catalog():
    ui_lang = _get_ui_lang()
    db_available, username, is_admin = _viewer_context()

    page_str = request.args.get('page', '1')
    try:
        page = max(1, int(page_str))
    except ValueError:
        page = 1

    books = current_app.book_service.get_all_books(viewer_username=username, is_admin=is_admin)
    enrolled_counts = current_app.user_service.get_all_enrollment_counts() if db_available else {}
    book_likes = current_app.likes_service.get_all_book_likes() if db_available else {}
    user_states = current_app.user_service.get_user_book_states(username) if (db_available and username) else {}
    user_liked_slugs = current_app.likes_service.get_user_liked_books(username) if (db_available and username) else set()

    all_cards = [
        _build_book_card(book, enrolled_counts, book_likes, user_states, user_liked_slugs, ui_lang)
        for book in books
    ]

    total_books = len(all_cards)
    total_pages = max(1, math.ceil(total_books / BOOKS_PER_PAGE))
    if page > total_pages:
        page = total_pages

    start = (page - 1) * BOOKS_PER_PAGE
    end = start + BOOKS_PER_PAGE
    paginated_books = all_cards[start:end]

    return render_template(
        'books.html',
        books=paginated_books,
        total_books=total_books,
        page=page,
        total_pages=total_pages,
        username=username,
        db_available=db_available,
        ui_lang=ui_lang
    )


@bp.route('/books/<slug>')
def book_overview(slug):
    ui_lang = _get_ui_lang()
    db_available, username, is_admin = _viewer_context()
    book = current_app.book_service.get_book(slug, viewer_username=username, is_admin=is_admin)
    if not book:
        abort(404)

    enrolled_count = current_app.user_service.get_enrollment_count(slug) if db_available else 0
    likes_count = current_app.likes_service.get_book_likes(slug) if db_available else 0
    user_liked = current_app.likes_service.has_liked_book(username, slug) if (db_available and username) else False

    enrollment = current_app.user_service.get_enrollment(username, slug) if (db_available and username) else None
    completed_chapters = set(current_app.user_service.get_progress(username, book_slug=slug)) if (db_available and username) else set()

    chapters = current_app.book_service.get_chapters_sidebar(slug, viewer_username=username, is_admin=is_admin)
    total_chapters = len(chapters)
    completed_count = len(completed_chapters)
    progress_percent = min(100, round((completed_count / total_chapters) * 100)) if total_chapters > 0 else 0

    secs_am = current_app.book_service.get_total_seconds(book, 'am')
    secs_en = current_app.book_service.get_total_seconds(book, 'en')

    book_card = {
        'slug': slug,
        'title_en': book['title_en'],
        'title_am': book['title_am'],
        'author_en': book.get('author_en', ''),
        'author_am': book.get('author_am', book.get('author_en', '')),
        'description_en': book.get('description_en', ''),
        'description_am': book.get('description_am', ''),
        'cover_url': _book_cover_url(book, 'display'),
        'cover_thumb_url': _book_cover_url(book, 'thumb'),
        'languages': book.get('languages', []),
        'has_audio': bool(book.get('has_audio', False)),
        'enrolled_count': enrolled_count,
        'likes_count': likes_count,
        'user_liked': user_liked,
        'enrolled': bool(enrollment),
        'last_chapter_id': enrollment['last_chapter_id'] if enrollment else 1,
        'completed_count': completed_count,
        'total_chapters': total_chapters,
        'progress_percent': progress_percent,
        'read_time_am': format_reading_time(secs_am, 'am'),
        'read_time_en': format_reading_time(secs_en, 'en'),
        'source': book.get('source', 'filesystem'),
        'status': book.get('status', 'public'),
        'rejection_reason': book.get('rejection_reason'),
        'can_edit': bool(
            username
            and book.get('source') == 'database'
            and BookAccessPolicy.can_edit(book, username, is_admin=is_admin)
        ),
    }

    return render_template(
        'book_detail.html',
        book=book_card,
        chapters=chapters,
        completed_chapters=completed_chapters,
        username=username,
        db_available=db_available,
        ui_lang=ui_lang
    )


@bp.route('/books/<slug>/enroll', methods=['POST'])
def enroll_book(slug):
    db_available, username, is_admin = _viewer_context()
    book = current_app.book_service.get_book(slug, viewer_username=username, is_admin=is_admin)
    if not book:
        abort(404)

    if username and db_available:
        current_app.user_service.enroll_book(username, slug, chapter_id=1)

    return redirect(url_for('main.read_book', slug=slug, chapter=1))


_SAFE_ASSET_FILENAME_RE = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.(?:webp|png|jpe?g)$', re.IGNORECASE)
_SHA256_RE = re.compile(r'^[0-9a-f]{64}$')


def _cover_version(cover_key: str) -> str:
    return hashlib.sha256(cover_key.encode('utf-8')).hexdigest()[:16]


def _static_cover_path(book: dict) -> Path | None:
    cover_static = book.get('cover_static')
    if not isinstance(cover_static, str):
        return None

    static_path = unquote(urlsplit(cover_static).path)
    if not static_path.startswith('/static/') or not current_app.static_folder:
        return None

    static_root = Path(current_app.static_folder).resolve()
    cover_path = (static_root / static_path.removeprefix('/static/')).resolve()
    try:
        cover_path.relative_to(static_root)
    except ValueError:
        return None
    return cover_path if cover_path.is_file() else None


def _static_cover_version(cover_path: Path) -> str:
    digest = hashlib.sha256(cover_path.read_bytes()).hexdigest()
    return _cover_version(f'{cover_path}:{digest}')


def _book_cover_url(book: dict, size: str = 'display') -> str:
    slug = book['slug']
    cover_key = book.get('cover_key')
    if cover_key:
        return url_for(
            'main.book_cover', slug=slug, size=size, v=_cover_version(str(cover_key))
        )

    cover_path = _static_cover_path(book)
    if cover_path:
        return url_for(
            'main.book_cover',
            slug=slug,
            size=size,
            v=_static_cover_version(cover_path),
        )

    cover_static = book.get('cover_static')
    if cover_static:
        return cover_static
    return url_for('main.book_cover', slug=slug, size=size)


def _cover_variant_key(cover_key: str, size: str) -> str:
    directory, filename = os.path.split(cover_key)
    stem, _ = os.path.splitext(filename)
    if stem.endswith('-display'):
        stem = stem[:-len('-display')]
    variant_name = f'{stem}-{size}.webp'
    return f'{directory}/{variant_name}' if directory else variant_name


def _apply_asset_cache_headers(response, book: dict):
    if book.get('status') == 'public':
        if request.args.get('v'):
            response.headers['Cache-Control'] = (
                'public, max-age=31536000, s-maxage=31536000, immutable'
            )
        else:
            response.headers['Cache-Control'] = (
                'public, max-age=3600, s-maxage=3600, stale-while-revalidate=86400'
            )
    else:
        response.headers['Cache-Control'] = 'private, max-age=300'
    return response


@lru_cache(maxsize=64)
def _optimized_cover_file(
    cover_path: str, modified_ns: int, file_size: int, variant: CoverVariant
) -> bytes:
    del modified_ns, file_size
    return optimize_cover_image(Path(cover_path).read_bytes(), variant)


def _optimized_cover_response(
    image_bytes: bytes, book: dict, variant: CoverVariant
):
    etag = hashlib.sha256(image_bytes).hexdigest()
    response = send_file(
        io.BytesIO(image_bytes),
        mimetype='image/webp',
        download_name=f'cover-{variant}.webp',
        conditional=True,
        etag=etag,
    )
    return _apply_asset_cache_headers(response, book)


@bp.route('/books/<slug>/cover')
def book_cover(slug):
    _, username, is_admin = _viewer_context()
    book = current_app.book_service.get_book(slug, viewer_username=username, is_admin=is_admin)
    if not book:
        abort(404)

    requested_variant = request.args.get('size', 'display')
    if requested_variant == 'display':
        variant: CoverVariant = 'display'
    elif requested_variant == 'thumb':
        variant = 'thumb'
    else:
        abort(400)

    if book.get('source') == 'database':
        cover_key = book.get('cover_key')
        if not cover_key:
            return _generated_cover_response(book)

        requested_version = request.args.get('v')
        if requested_version and requested_version != _cover_version(str(cover_key)):
            abort(404)

        variant_key = _cover_variant_key(str(cover_key), variant)
        if variant == 'display' and str(cover_key).endswith('-display.webp'):
            variant_key = str(cover_key)
        try:
            storage = current_app.storage_service
            if storage.object_exists(variant_key):
                image_bytes = storage.download_bytes(variant_key)
            else:
                if not storage.object_exists(str(cover_key)):
                    return _generated_cover_response(book)
                source_bytes = storage.download_bytes(str(cover_key))
                if str(cover_key).endswith('-display.webp'):
                    image_bytes = optimize_cover_image(source_bytes, variant)
                    storage.upload_bytes(variant_key, image_bytes, 'image/webp')
                else:
                    # Migrate legacy originals in one read for both page and card sizes.
                    variants = optimize_cover_variants(source_bytes)
                    display_key = _cover_variant_key(str(cover_key), 'display')
                    thumb_key = _cover_variant_key(str(cover_key), 'thumb')
                    if not storage.object_exists(display_key):
                        storage.upload_bytes(
                            display_key, variants['display'], 'image/webp'
                        )
                    if not storage.object_exists(thumb_key):
                        storage.upload_bytes(
                            thumb_key, variants['thumb'], 'image/webp'
                        )
                    image_bytes = variants[variant]
        except ImageOptimizationError as exc:
            current_app.logger.warning('Could not optimize cover for %s: %s', slug, exc)
            return _generated_cover_response(book)
        except (StorageConfigurationError, StorageOperationError) as exc:
            current_app.logger.exception('Could not load cover image for %s', slug)
            abort(503, description=str(exc))
        return _optimized_cover_response(image_bytes, book, variant)

    cover_path = _static_cover_path(book)
    if cover_path:
        requested_version = request.args.get('v')
        if requested_version and requested_version != _static_cover_version(cover_path):
            abort(404)
    else:
        cover_path = current_app.book_service.get_book_cover_file(slug)
    if not cover_path or not os.path.exists(cover_path):
        return _generated_cover_response(book)

    try:
        stat = os.stat(cover_path)
        image_bytes = _optimized_cover_file(
            str(cover_path), stat.st_mtime_ns, stat.st_size, variant
        )
        return _optimized_cover_response(image_bytes, book, variant)
    except ImageOptimizationError:
        current_app.logger.warning('Could not optimize filesystem cover for %s', slug)
        response = send_file(cover_path, conditional=True)
        return _apply_asset_cache_headers(response, book)
    except OSError:
        return _generated_cover_response(book)


def _generated_cover_response(book: dict):
    """Serve a lightweight designed cover when an older draft has no stored cover asset."""
    title = str(book.get('title_en') or book.get('title_am') or book.get('title') or 'Untitled book').strip()
    author = str(book.get('author_en') or book.get('author_am') or '').strip()
    title = html_escape(title[:54] + ('…' if len(title) > 54 else ''), quote=True)
    author = html_escape(author[:48], quote=True)
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 640" role="img" aria-label="Cover for {title}">
<defs><linearGradient id="paper" x1="0" y1="0" x2="1" y2="1"><stop stop-color="#172831"/><stop offset="1" stop-color="#263d49"/></linearGradient></defs>
<rect width="480" height="640" fill="url(#paper)"/><rect x="24" y="24" width="432" height="592" fill="none" stroke="#d9b46b" stroke-opacity=".72"/>
<path d="M64 104h352" stroke="#d9b46b" stroke-opacity=".6"/><text x="64" y="84" fill="#d9b46b" font-family="sans-serif" font-size="15" letter-spacing="4">NEBAB</text>
<text x="64" y="270" fill="#f5f1e8" font-family="serif" font-size="34" font-weight="600">{title}</text>
<text x="64" y="320" fill="#becbd0" font-family="sans-serif" font-size="18">{author}</text>
<path d="M64 548h352" stroke="#d9b46b" stroke-opacity=".6"/></svg>'''
    response = make_response(svg)
    response.mimetype = 'image/svg+xml'
    response.headers['Cache-Control'] = 'private, max-age=60'
    return response


@bp.route('/favicon.ico')
def favicon():
    ico_path = os.path.join(current_app.static_folder, 'favicon.ico')
    response = send_file(ico_path, mimetype='image/x-icon', max_age=31536000, conditional=True)
    response.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
    return response


# --- Unified Reader Page ---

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


# --- Multi-Book APIs ---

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

    return jsonify({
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
    })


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


# --- Legacy Single-Book API Endpoints (Scoped to 48 Laws of Power) ---

@bp.route('/api/sections/<int:section_id>')
def get_section_api(section_id):
    lang = request.args.get('lang', 'am')
    return _chapter_json_payload(DEFAULT_BOOK_SLUG, section_id, lang)


@bp.route('/api/sections/<int:section_id>/like', methods=['POST'])
def like_section_api(section_id):
    return like_book_chapter_api(DEFAULT_BOOK_SLUG, section_id)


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


# --- Authentication APIs ---

@bp.route('/api/auth/register', methods=['POST'])
def register():
    if not current_app.db_service.check_availability():
        return jsonify({'error': 'የውሂብ ጎታው መስመር ላይ አይደለም። (Database is offline. Registration is temporarily unavailable.)'}), 503
    data = request.get_json() or {}
    username = data.get('username', '').strip()
    password = data.get('password', '')

    if not username or not password:
        return jsonify({'error': 'Username and password are required.'}), 400

    if current_app.user_service.user_exists(username):
        return jsonify({'error': 'ይህ ተጠቃሚ ቀድሞ ተመዝግቧል። እባክዎ ይግቡ። (Username already exists. Please log in.)'}), 400

    success = current_app.user_service.create_user(username, password)
    if success:
        session.permanent = True
        session['username'] = username
        return jsonify({'message': 'Registration successful.', 'username': username}), 200
    return jsonify({'error': 'Failed to create user.'}), 500


@bp.route('/api/auth/login', methods=['POST'])
def login():
    if not current_app.db_service.check_availability():
        return jsonify({'error': 'የውሂብ ጎታው መስመር ላይ አይደለም። (Database is offline. Login is temporarily unavailable.)'}), 503
    data = request.get_json() or {}
    username = data.get('username', '').strip()
    password = data.get('password', '')

    if not username or not password:
        return jsonify({'error': 'Username and password are required.'}), 400

    if not current_app.user_service.user_exists(username):
        return jsonify({'error': 'ይህ ተጠቃሚ አልተመዘገበም። እባክዎ አዲስ አካውንት ይፍጠሩ። (Username does not exist. Please register.)'}), 404

    if current_app.user_service.verify_user(username, password):
        session.permanent = True
        session['username'] = username
        return jsonify({'message': 'Login successful.', 'username': username}), 200
    return jsonify({'error': 'የተጠቃሚ ስም ወይም የይለፍ ቃል የተሳሳተ ነው:: (Incorrect username or password)'}), 401


@bp.route('/api/auth/logout', methods=['POST'])
def logout():
    session.pop('username', None)
    return jsonify({'message': 'Logged out successfully.'}), 200


# --- Progress Tracking APIs ---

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


# --- Protected Book Assets & PDF Upload / Job APIs ---

@bp.route('/api/books/<slug>/assets/<path:filename>')
def book_asset(slug, filename):
    db_available, username, is_admin = _viewer_context()
    book = current_app.book_service.get_book(slug, viewer_username=username, is_admin=is_admin)
    if not book:
        abort(404)

    if (
        not filename
        or '/' in filename
        or '\\' in filename
        or '..' in filename
        or not _SAFE_ASSET_FILENAME_RE.match(filename)
    ):
        abort(400)

    object_key = f"books/{slug}/images/{filename}"
    if current_app.config['PDF_RUNTIME'] == 'local':
        asset_path = current_app.storage_service.path_for_key(object_key)
        if not asset_path.is_file():
            abort(404)
        return _apply_asset_cache_headers(send_file(asset_path), book)
    try:
        signed_url = current_app.storage_service.create_presigned_download_url(
            object_key,
            expires_in=3600,
        )
    except (StorageConfigurationError, StorageOperationError):
        abort(503)

    response = make_response(redirect(signed_url, code=302))
    return _apply_asset_cache_headers(response, book)


@bp.route('/upload')
def upload_page():
    db_available, username, is_admin = _viewer_context()
    ui_lang = _get_ui_lang()
    recent_jobs = []
    used_today = 0
    active_job = None
    remaining_today = PdfJobRepository.DAILY_USER_LIMIT

    if db_available and username:
        recent_jobs = current_app.pdf_job_repository.list_user_jobs(username, limit=10)
        used_today = current_app.pdf_job_repository.count_recent_jobs(username, hours=24)
        active_job = next((j for j in recent_jobs if j.get('status') in JobStatus.ACTIVE), None)
        remaining_today = None if is_admin else max(0, PdfJobRepository.DAILY_USER_LIMIT - used_today)

    return render_template(
        'upload.html',
        ui_lang=ui_lang,
        db_available=db_available,
        username=username,
        is_admin=is_admin,
        recent_jobs=recent_jobs,
        used_today=used_today,
        remaining_today=remaining_today,
        daily_limit=PdfJobRepository.DAILY_USER_LIMIT,
        max_size_mb=PdfJobRepository.MAX_FILE_SIZE_BYTES // (1024 * 1024),
        max_pages=PdfJobRepository.MAX_PAGES,
        active_job=active_job,
    )


@bp.route('/api/uploads/presign', methods=['POST'])
def presign_pdf_upload():
    db_available, username, is_admin = _viewer_context()
    if not db_available:
        return jsonify({'error': 'Database offline'}), 503
    if not username:
        return jsonify({'error': 'Unauthorized'}), 401

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'JSON request body is required.'}), 400

    filename = str(data.get('filename') or '').strip()
    if not filename or not filename.lower().endswith('.pdf'):
        return jsonify({'error': 'Only .pdf files are supported.'}), 400

    content_type = str(data.get('content_type') or '').strip().lower()
    if content_type != 'application/pdf':
        return jsonify({'error': 'content_type must be application/pdf.'}), 400

    raw_size = data.get('file_size_bytes')
    if isinstance(raw_size, bool) or not isinstance(raw_size, int):
        return jsonify({'error': 'file_size_bytes must be an integer.'}), 400

    raw_sha256 = data.get('sha256')
    pdf_sha256 = None
    if raw_sha256 is not None and str(raw_sha256).strip() != '':
        pdf_sha256 = str(raw_sha256).strip().lower()
        if not _SHA256_RE.match(pdf_sha256):
            return jsonify({'error': 'sha256 must be a 64-character hex digest.'}), 400

    if data.get('translate_to_amharic') not in (None, False):
        return jsonify({
            'error': 'Translation is selected automatically from the PDF language.'
        }), 400

    pdf_b2_key = f"uploads/{username}/{uuid.uuid4().hex}.pdf"

    try:
        job = current_app.pdf_job_repository.create_job(
            owner_username=username,
            pdf_b2_key=pdf_b2_key,
            file_size_bytes=raw_size,
            pdf_sha256=pdf_sha256,
            is_admin=is_admin,
            source_language=data.get('source_language', 'auto'),
        )
    except PdfJobValidationError as exc:
        return jsonify({'error': str(exc)}), 400
    except ActiveJobExistsError as exc:
        return jsonify({'error': str(exc)}), 409
    except UploadQuotaExceededError as exc:
        return jsonify({'error': str(exc)}), 429

    try:
        upload_url = current_app.storage_service.create_presigned_upload_url(
            pdf_b2_key,
            content_type='application/pdf',
            expires_in=900,
        )
    except (StorageConfigurationError, StorageOperationError) as exc:
        current_app.pdf_job_repository.update_job(
            job['job_id'],
            status=JobStatus.FAILED,
            error_message=str(exc),
        )
        return jsonify({'error': str(exc)}), 503

    return jsonify({
        'job_id': job['job_id'],
        'upload_url': upload_url,
        'pdf_b2_key': pdf_b2_key,
        'max_size_bytes': PdfJobRepository.MAX_FILE_SIZE_BYTES,
        'upload_destination': 'local filesystem' if current_app.config['PDF_RUNTIME'] == 'local' else 'cloud storage',
    }), 200


@bp.route('/api/local-storage/upload', methods=['PUT'])
def local_pdf_upload():
    if current_app.config['PDF_RUNTIME'] != 'local':
        abort(404)
    db_available, username, is_admin = _viewer_context()
    if not db_available:
        return jsonify({'error': 'Database offline'}), 503
    if not username:
        return jsonify({'error': 'Unauthorized'}), 401

    object_key = request.args.get('object_key', '')
    try:
        job = current_app.pdf_job_repository.get_job_by_storage_key(object_key)
    except PdfJobValidationError as exc:
        return jsonify({'error': str(exc)}), 400
    if not job or (job['owner_username'] != username and not is_admin):
        return jsonify({'error': 'Job not found'}), 404
    if job['status'] != JobStatus.UPLOADING:
        return jsonify({'error': f"Job cannot accept an upload from status '{job['status']}'."}), 409
    if request.mimetype != 'application/pdf':
        return jsonify({'error': 'Content-Type must be application/pdf.'}), 400
    if request.content_length != job['file_size_bytes']:
        return jsonify({'error': 'Uploaded file size does not match the upload request.'}), 400

    pdf_bytes = request.get_data(cache=False, as_text=False)
    if len(pdf_bytes) != job['file_size_bytes']:
        return jsonify({'error': 'Uploaded file size does not match the upload request.'}), 400
    try:
        current_app.storage_service.upload_bytes(object_key, pdf_bytes, 'application/pdf')
    except StorageOperationError as exc:
        return jsonify({'error': str(exc)}), 500
    return '', 204


@bp.route('/api/uploads/<job_id>/start', methods=['POST'])
def start_pdf_upload_job(job_id):
    db_available, username, is_admin = _viewer_context()
    if not db_available:
        return jsonify({'error': 'Database offline'}), 503
    if not username:
        return jsonify({'error': 'Unauthorized'}), 401

    job = current_app.pdf_job_repository.get_job(job_id)
    if not job or (job['owner_username'] != username and not is_admin):
        return jsonify({'error': 'Job not found'}), 404

    if job['status'] != JobStatus.UPLOADING:
        return jsonify({'error': f"Job cannot be started from status '{job['status']}'."}), 409

    upload_data = request.get_json(silent=True) or {}
    original_filename = str(upload_data.get('filename') or '').replace('\\', '/').rsplit('/', 1)[-1].strip()[:255]

    try:
        exists = current_app.storage_service.object_exists(job['pdf_b2_key'])
    except (StorageConfigurationError, StorageOperationError) as exc:
        return jsonify({'error': str(exc)}), 503

    if not exists:
        return jsonify({'error': 'Uploaded PDF was not found in object storage.'}), 400

    current_app.pdf_job_repository.update_job(
        job_id,
        status=JobStatus.QUEUED,
        stage_message='Queued for background worker',
        progress_percent=5,
    )
    current_app.pdf_job_repository.add_event(
        job_id,
        'upload_complete',
        'upload',
        'PDF uploaded and ready for processing',
        {'file_size_bytes': job['file_size_bytes'], 'filename': original_filename},
    )
    current_app.pdf_job_repository.add_event(
        job_id,
        'job_queued',
        'startup',
        'Waiting for a processing worker',
    )

    try:
        current_app.job_dispatcher.dispatch_pdf_job(job_id)
    except DispatcherConfigError as exc:
        current_app.pdf_job_repository.update_job(
            job_id,
            status=JobStatus.FAILED,
            error_message=str(exc),
        )
        return jsonify({'error': str(exc)}), 503
    except DispatcherError as exc:
        current_app.pdf_job_repository.update_job(
            job_id,
            status=JobStatus.FAILED,
            error_message=str(exc),
        )
        return jsonify({'error': str(exc)}), 502

    return jsonify({
        'job_id': job_id,
        'status': JobStatus.QUEUED,
        'status_url': url_for('main.job_status_page', job_id=job_id),
    }), 202


@bp.route('/jobs/<job_id>')
def job_status_page(job_id):
    db_available, username, is_admin = _viewer_context()
    ui_lang = _get_ui_lang()
    if not db_available:
        abort(503)
    if not username:
        return render_template(
            'job_status.html',
            ui_lang=ui_lang,
            db_available=db_available,
            username=None,
            is_admin=False,
            job=None,
            auth_required=True,
        )

    job = current_app.pdf_job_repository.get_job(job_id)
    if not job or (job['owner_username'] != username and not is_admin):
        abort(404)

    ready_chapters = 0
    ready_chapter_list = []
    if job.get('book_slug'):
        sidebar = current_app.book_repository.get_chapters_sidebar(job['book_slug'])
        by_id = {}
        use_amharic = _get_ui_lang() == 'am'
        for chapter in sidebar:
            chapter_id = int(chapter['id'])
            title = (chapter.get('title') if use_amharic else chapter.get('title_en')) or chapter.get('title') or chapter.get('title_en') or f"Chapter {chapter_id}"
            languages = list(chapter.get('languages') or [])
            by_id[chapter_id] = {
                'id': chapter_id,
                'title': title,
                'needs_review': bool(chapter.get('needs_review')),
                'languages': languages,
                'translation_pending': 'en' in languages and 'am' not in languages,
            }
        ready_chapter_list = list(by_id.values())
        ready_chapters = len(ready_chapter_list)

    return render_template(
        'job_status.html',
        ui_lang=ui_lang,
        db_available=db_available,
        username=username,
        is_admin=is_admin,
        job=job,
        ready_chapters=ready_chapters,
        auth_required=False,
    )


@bp.route('/api/jobs/<job_id>')
def get_job_status(job_id):
    db_available, username, is_admin = _viewer_context()
    if not db_available:
        return jsonify({'error': 'Database offline'}), 503
    if not username:
        return jsonify({'error': 'Unauthorized'}), 401

    job = current_app.pdf_job_repository.get_job(job_id)
    if not job or (job['owner_username'] != username and not is_admin):
        return jsonify({'error': 'Job not found'}), 404

    ready_chapter_list = []
    if job.get('book_slug'):
        sidebar = current_app.book_repository.get_chapters_sidebar(job['book_slug'])
        by_id = {}
        use_amharic = _get_ui_lang() == 'am'
        for chapter in sidebar:
            chapter_id = int(chapter['id'])
            title = (chapter.get('title') if use_amharic else chapter.get('title_en')) or chapter.get('title') or chapter.get('title_en') or f"Chapter {chapter_id}"
            languages = list(chapter.get('languages') or [])
            by_id[chapter_id] = {
                'id': chapter_id,
                'title': title,
                'needs_review': bool(chapter.get('needs_review')),
                'languages': languages,
                'translation_pending': 'en' in languages and 'am' not in languages,
            }
        ready_chapter_list = list(by_id.values())
    ready_chapters = len(ready_chapter_list)

    response_payload = {
        'job_id': job['job_id'],
        'owner_username': job['owner_username'],
        'book_slug': job.get('book_slug'),
        'ready_chapters': ready_chapters,
        'ready_chapter_list': ready_chapter_list,
        'status': job['status'],
        'stage_message': job.get('stage_message'),
        'progress_percent': job.get('progress_percent', 0),
        'page_count': job.get('page_count'),
        'file_size_bytes': job.get('file_size_bytes'),
        'error_message': job.get('error_message'),
        'created_at': job.get('created_at'),
        'updated_at': job.get('updated_at'),
    }
    try:
        after_event_id = max(0, int(request.args.get('after_event_id', '0')))
    except (TypeError, ValueError):
        after_event_id = 0
    events = current_app.pdf_job_repository.list_events(
        job_id,
        after_event_id=after_event_id,
        limit=500,
    )
    response_payload['events'] = events
    response_payload['events_last_id'] = events[-1]['event_id'] if events else after_event_id
    return jsonify(response_payload), 200


@bp.route('/api/jobs/<job_id>/cancel', methods=['POST'])
def cancel_job_api(job_id):
    db_available, username, is_admin = _viewer_context()
    if not db_available:
        return jsonify({'error': 'Database offline'}), 503
    if not username:
        return jsonify({'error': 'Unauthorized'}), 401

    try:
        job = current_app.pdf_job_repository.get_job(job_id)
    except Exception as exc:
        return jsonify({'error': f'Could not load the job to cancel it: {exc}'}), 503
    if not job or (job['owner_username'] != username and not is_admin):
        return jsonify({'error': 'Job not found'}), 404

    if job['status'] not in JobStatus.ACTIVE:
        return jsonify({'error': f"Job cannot be cancelled from status '{job['status']}'."}), 409

    already_cancelling = job['status'] == JobStatus.CANCELLING
    try:
        if already_cancelling:
            updated = job
        else:
            updated = current_app.pdf_job_repository.update_job(
                job_id,
                status=JobStatus.CANCELLING,
                stage_message='Cancellation requested; waiting for the worker to stop',
                error_message='Cancellation requested by user',
            )
        cancel_worker = getattr(current_app.job_dispatcher, 'cancel_pdf_job', None)
        try:
            stopped_immediately = bool(cancel_worker(job_id)) if callable(cancel_worker) else False
        except Exception as exc:
            current_app.logger.exception('Could not stop PDF worker for job %s', job_id)
            error_message = f'Could not stop the processing worker: {exc}'[:1000]
            try:
                current_app.pdf_job_repository.update_job(
                    job_id,
                    status=JobStatus.FAILED,
                    stage_message='Cancellation failed',
                    error_message=error_message,
                    allow_from_cancelling=True,
                )
                current_app.pdf_job_repository.add_event(
                    job_id,
                    'job_failed',
                    'startup',
                    error_message,
                    {'failure_kind': type(exc).__name__},
                )
            except Exception as persist_exc:
                current_app.logger.exception(
                    'Could not record cancellation failure for job %s', job_id
                )
                return jsonify({
                    'error': f'{error_message} Could not save failure state: {persist_exc}'
                }), 503
            return jsonify({
                'error': error_message,
                'status': JobStatus.FAILED,
            }), 503
        if stopped_immediately:
            updated = current_app.pdf_job_repository.update_job(
                job_id,
                status=JobStatus.CANCELLED,
                stage_message='Processing cancelled by the user',
                error_message='Cancelled by user',
                allow_from_cancelling=True,
            )
            current_app.pdf_job_repository.add_event(
                job_id,
                'job_cancelled',
                'startup',
                'The processing run was stopped or had already ended',
            )
        elif not already_cancelling:
            current_app.pdf_job_repository.add_event(
                job_id,
                'job_cancel_requested',
                'startup',
                'Cancellation requested; waiting for the current operation to finish',
            )
    except Exception as exc:
        try:
            latest = current_app.pdf_job_repository.get_job(job_id)
        except Exception:
            latest = None
        if latest and latest.get('status') not in JobStatus.ACTIVE:
            return jsonify({
                'error': f"The job became '{latest['status']}' before cancellation could be applied.",
                'status': latest['status'],
            }), 409
        return jsonify({'error': f'Could not confirm the cancellation request: {exc}'}), 503
    return jsonify({
        'job_id': updated['job_id'],
        'status': updated['status'],
        'stage_message': updated.get('stage_message'),
        'error_message': updated.get('error_message'),
        'cancellation_complete': stopped_immediately,
    }), 202


@bp.route('/api/jobs/<job_id>/retry', methods=['POST'])
def retry_job_api(job_id):
    db_available, username, is_admin = _viewer_context()
    if not db_available:
        return jsonify({'error': 'Database offline'}), 503
    if not username:
        return jsonify({'error': 'Unauthorized'}), 401

    try:
        job = current_app.pdf_job_repository.get_job(job_id)
    except Exception as exc:
        return jsonify({'error': f'Could not load the job to retry it: {exc}'}), 503
    if not job or (job['owner_username'] != username and not is_admin):
        return jsonify({'error': 'Job not found'}), 404

    if job['status'] not in {JobStatus.FAILED, JobStatus.CANCELLED}:
        return jsonify({'error': f"Only failed or cancelled jobs can be retried (current: '{job['status']}')."}), 409

    try:
        if not is_admin and current_app.pdf_job_repository.has_active_job(username):
            return jsonify({'error': 'You already have an active PDF processing job.'}), 409
    except Exception as exc:
        return jsonify({'error': f'Could not check the active job limit: {exc}'}), 503

    try:
        exists = current_app.storage_service.object_exists(job['pdf_b2_key'])
    except (StorageConfigurationError, StorageOperationError) as exc:
        return jsonify({'error': str(exc)}), 503

    if not exists:
        return jsonify({'error': 'Source PDF is no longer in storage. Please upload again.'}), 400

    try:
        current_app.pdf_job_repository.update_job(
            job_id,
            status=JobStatus.QUEUED,
            stage_message='Retry queued; resuming from saved progress when available',
            progress_percent=job.get('progress_percent', 5),
            clear_error=True,
            allow_from_failed=True,
            return_updated=False,
        )
    except Exception as exc:
        # update_job commits before it reads the updated row back. If the
        # connection drops during that read, the retry may already be queued.
        # Re-read the authoritative status before returning an error or leaving
        # a queued job without a worker.
        try:
            queued_job = current_app.pdf_job_repository.get_job(job_id)
        except Exception:
            queued_job = None
        if not queued_job or queued_job.get('status') != JobStatus.QUEUED:
            current_app.logger.exception('Could not queue retry for PDF job %s', job_id)
            return jsonify({
                'error': 'The retry could not be confirmed because the job database did not respond. Refresh the job status before trying again; the saved checkpoint is retained.',
                'detail': str(exc),
            }), 503
        current_app.logger.warning(
            'Retry state for PDF job %s was confirmed as queued after an ambiguous database error',
            job_id,
        )

    # Event history is useful to the status page, but it must not prevent an
    # already-queued job from being dispatched if the event insert alone fails.
    try:
        current_app.pdf_job_repository.add_event(
            job_id,
            'job_requeued',
            'startup',
            'Retry queued; the worker will resume from saved progress when available',
        )
    except Exception:
        current_app.logger.exception('Retry was queued but its event could not be recorded for job %s', job_id)

    try:
        current_app.job_dispatcher.dispatch_pdf_job(job_id)
    except DispatcherConfigError as exc:
        try:
            current_app.pdf_job_repository.update_job(
                job_id,
                status=JobStatus.FAILED,
                error_message=str(exc),
            )
            current_app.pdf_job_repository.add_event(
                job_id, 'job_failed', 'startup', 'Could not start the background worker',
                {'failure_kind': type(exc).__name__},
            )
        except Exception:
            current_app.logger.exception('Could not persist retry dispatch failure for job %s', job_id)
        return jsonify({'error': str(exc)}), 503
    except DispatcherError as exc:
        try:
            current_app.pdf_job_repository.update_job(
                job_id,
                status=JobStatus.FAILED,
                error_message=str(exc),
            )
            current_app.pdf_job_repository.add_event(
                job_id, 'job_failed', 'startup', 'Could not start the background worker',
                {'failure_kind': type(exc).__name__},
            )
        except Exception:
            current_app.logger.exception('Could not persist retry dispatch failure for job %s', job_id)
        return jsonify({'error': str(exc)}), 502

    return jsonify({
        'job_id': job_id,
        'status': JobStatus.QUEUED,
        'stage_message': 'Retry queued; resuming from saved progress when available',
    }), 202


@bp.route('/api/jobs/notifications')
def job_notifications_api():
    db_available, username, _ = _viewer_context()
    if not db_available:
        response = make_response(jsonify({'error': 'Database offline'}), 503)
    elif not username:
        response = make_response(jsonify({'error': 'Unauthorized'}), 401)
    else:
        jobs = current_app.pdf_job_repository.list_user_jobs(username, limit=5)
        has_active = any(j.get('status') in JobStatus.ACTIVE for j in jobs)
        response = make_response(jsonify({
            'has_active': has_active,
            'jobs': [
                {
                    'job_id': j['job_id'],
                    'status': j['status'],
                    'book_slug': j.get('book_slug'),
                    'stage_message': j.get('stage_message'),
                    'error_message': j.get('error_message'),
                    'updated_at': j.get('updated_at'),
                }
                for j in jobs
            ],
        }), 200)
    response.headers['Cache-Control'] = 'no-store'
    return response


# --- Draft Editor & Admin Moderation Routes (Phase 4) ---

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
        updated = current_app.book_repository.update_book_metadata(
            slug,
            actor_username=username,
            is_admin=is_admin,
            **updates,
        )
    except BookNotFoundError as exc:
        return jsonify({'error': str(exc)}), 404
    except BookAccessError as exc:
        return jsonify({'error': str(exc)}), 403
    except BookRepositoryError as exc:
        return jsonify({'error': str(exc)}), 400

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

    if 'body_markdown' not in data:
        try:
            updated = current_app.book_repository.update_chapter_title(
                slug,
                chapter_id,
                actor_username=username,
                title=data.get('title', ''),
                is_admin=is_admin,
                language=language,
            )
        except BookNotFoundError as exc:
            return jsonify({'error': str(exc)}), 404
        except BookAccessError as exc:
            return jsonify({'error': str(exc)}), 403
        except BookRepositoryError as exc:
            return jsonify({'error': str(exc)}), 400
        return jsonify({'chapter': updated}), 200

    title = str(data.get('title') or '').strip()
    body_markdown = str(data.get('body_markdown') or '')

    try:
        updated = current_app.book_repository.update_chapter(
            slug,
            chapter_id,
            actor_username=username,
            title=title,
            body_markdown=body_markdown,
            is_admin=is_admin,
            language=language,
        )
    except BookNotFoundError as exc:
        return jsonify({'error': str(exc)}), 404
    except BookAccessError as exc:
        return jsonify({'error': str(exc)}), 403
    except BookRepositoryError as exc:
        return jsonify({'error': str(exc)}), 400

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
    if request.content_length and request.content_length > (5 * 1024 * 1024) + (64 * 1024):
        return jsonify({'error': 'Cover images must be 5 MB or smaller.'}), 413

    uploaded = request.files.get('cover')
    if not uploaded or not uploaded.filename:
        return jsonify({'error': 'Choose a cover image to upload.'}), 400
    image_bytes = uploaded.stream.read(5 * 1024 * 1024 + 1)
    if len(image_bytes) > 5 * 1024 * 1024:
        return jsonify({'error': 'Cover images must be 5 MB or smaller.'}), 413

    image_formats = (
        (b'\x89PNG\r\n\x1a\n', 'png', 'image/png'),
        (b'\xff\xd8\xff', 'jpg', 'image/jpeg'),
    )
    image_type = next((item for item in image_formats if image_bytes.startswith(item[0])), None)
    if image_type is None and len(image_bytes) >= 12 and image_bytes[:4] == b'RIFF' and image_bytes[8:12] == b'WEBP':
        image_type = ('', 'webp', 'image/webp')
    if image_type is None:
        return jsonify({'error': 'Use a valid PNG, JPEG, or WebP image.'}), 400

    try:
        variants = optimize_cover_variants(image_bytes)
    except ImageOptimizationError as exc:
        return jsonify({'error': str(exc)}), 400

    cover_base = f'books/{slug}/cover-{uuid.uuid4().hex}'
    new_key = f'{cover_base}-display.webp'
    thumb_key = f'{cover_base}-thumb.webp'
    uploaded_keys: list[str] = []
    try:
        current_app.storage_service.upload_bytes(new_key, variants['display'], 'image/webp')
        uploaded_keys.append(new_key)
        current_app.storage_service.upload_bytes(thumb_key, variants['thumb'], 'image/webp')
        uploaded_keys.append(thumb_key)
        updated = current_app.book_repository.update_book_metadata(
            slug,
            actor_username=username,
            is_admin=is_admin,
            cover_key=new_key,
        )
    except (BookNotFoundError, BookAccessError, BookRepositoryError) as exc:
        for key in uploaded_keys:
            try:
                current_app.storage_service.delete_object(key)
            except (StorageConfigurationError, StorageOperationError):
                current_app.logger.warning('Could not roll back cover upload: key=%s', key)
        if isinstance(exc, BookNotFoundError):
            return jsonify({'error': str(exc)}), 404
        if isinstance(exc, BookAccessError):
            return jsonify({'error': str(exc)}), 403
        return jsonify({'error': str(exc)}), 400
    except (StorageConfigurationError, StorageOperationError) as exc:
        for key in uploaded_keys:
            try:
                current_app.storage_service.delete_object(key)
            except (StorageConfigurationError, StorageOperationError):
                current_app.logger.warning('Could not roll back cover upload: key=%s', key)
        return jsonify({'error': str(exc)}), 503

    old_key = book.get('cover_key')
    if old_key and old_key != new_key:
        old_variant_keys = {
            str(old_key),
            _cover_variant_key(str(old_key), 'display'),
            _cover_variant_key(str(old_key), 'thumb'),
        }
        for key in old_variant_keys:
            try:
                if current_app.storage_service.object_exists(key):
                    current_app.storage_service.delete_object(key)
            except (StorageConfigurationError, StorageOperationError):
                current_app.logger.warning(
                    'Could not remove replaced cover asset: slug=%s key=%s', slug, key
                )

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
        current_app.book_repository.delete_chapter(
            slug,
            chapter_id,
            actor_username=username,
            is_admin=is_admin,
        )
    except BookNotFoundError as exc:
        return jsonify({'error': str(exc)}), 404
    except BookAccessError as exc:
        return jsonify({'error': str(exc)}), 403
    except BookRepositoryError as exc:
        return jsonify({'error': str(exc)}), 400

    return jsonify({'deleted': chapter_id}), 200


@bp.route('/api/books/<slug>/submit-review', methods=['POST'])
def submit_book_review_api(slug):
    db_available, username, is_admin = _viewer_context()
    if not db_available:
        return jsonify({'error': 'Database offline'}), 503
    if not username:
        return jsonify({'error': 'Unauthorized'}), 401

    try:
        updated = current_app.book_repository.request_public_review(
            slug,
            actor_username=username,
            is_admin=is_admin,
        )
    except BookNotFoundError as exc:
        return jsonify({'error': str(exc)}), 404
    except BookAccessError as exc:
        return jsonify({'error': str(exc)}), 403
    except BookRepositoryError as exc:
        return jsonify({'error': str(exc)}), 400

    return jsonify({'book': updated}), 200


@bp.route('/api/books/<slug>', methods=['DELETE'])
def delete_book_api(slug):
    db_available, username, is_admin = _viewer_context()
    if not db_available:
        return jsonify({'error': 'Database offline'}), 503
    if not username:
        return jsonify({'error': 'Unauthorized'}), 401

    book = current_app.book_repository.get_book(slug)
    if not book:
        return jsonify({'error': f"Book '{slug}' not found."}), 404
    if not BookAccessPolicy.can_edit(book, username, is_admin=is_admin):
        return jsonify({'error': 'You do not have permission to delete this book.'}), 403

    try:
        jobs = current_app.pdf_job_repository.mark_book_deleted(slug)
    except PdfJobError as exc:
        current_app.logger.exception('Could not mark jobs for deleted book %s', slug)
        return jsonify({'error': str(exc)}), 503

    for job in jobs:
        if job['needs_stop']:
            try:
                current_app.job_dispatcher.cancel_pdf_job(job['job_id'])
            except (DispatcherConfigError, DispatcherError) as exc:
                current_app.logger.exception(
                    'Could not stop PDF worker %s for deleted book %s', job['job_id'], slug
                )
                return jsonify({
                    'error': f"Could not confirm the PDF worker stopped. Retry deletion to finish cleanup: {exc}"
                }), 503

    try:
        current_app.storage_service.delete_prefix(f"books/{slug}/")
        for job in jobs:
            pdf_key = job['pdf_b2_key']
            if current_app.storage_service.object_exists(pdf_key):
                current_app.storage_service.delete_object(pdf_key)
            current_app.storage_service.delete_prefix(f"pdf-jobs/{job['job_id']}/")
    except (StorageConfigurationError, StorageOperationError) as exc:
        current_app.logger.exception('Storage cleanup failed for deleted book %s', slug)
        return jsonify({
            'error': f"Book storage cleanup is incomplete. Retry deletion to finish cleanup: {exc}"
        }), 503

    try:
        current_app.book_repository.delete_book(
            slug,
            actor_username=username,
            is_admin=is_admin,
        )
    except BookNotFoundError as exc:
        return jsonify({'error': str(exc)}), 404
    except BookAccessError as exc:
        return jsonify({'error': str(exc)}), 403
    except BookRepositoryError as exc:
        return jsonify({'error': str(exc)}), 400

    return jsonify({'deleted': slug}), 200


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
