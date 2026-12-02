import hashlib
import math
import os
from flask import Blueprint, render_template, current_app, request, jsonify, send_file, session, redirect, url_for, abort
from app.services.books import DEFAULT_BOOK_SLUG, format_reading_time

bp = Blueprint('main', __name__)

BOOKS_PER_PAGE = 12


def _get_ui_lang() -> str:
    lang = request.args.get('lang') or request.cookies.get('lang') or 'am'
    return 'en' if lang == 'en' else 'am'


def _build_book_card(book: dict, enrolled_counts: dict, book_likes: dict, user_states: dict, user_liked_slugs: set, ui_lang: str) -> dict:
    slug = book['slug']
    secs_am = current_app.book_service.get_total_seconds(book, 'am')
    secs_en = current_app.book_service.get_total_seconds(book, 'en')
    total_chapters = current_app.book_service.get_chapter_count(book, ui_lang)

    user_state = user_states.get(slug)
    completed_count = user_state['completed_count'] if user_state else 0
    percent = min(100, round((completed_count / total_chapters) * 100)) if total_chapters > 0 else 0

    cover_url = book.get('cover_static') or url_for('main.book_cover', slug=slug)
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
    db_available = current_app.db_service.check_availability()
    username = session.get('username') if db_available else None

    books = current_app.book_service.get_all_books()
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

    return render_template(
        'home.html',
        recent_books=recent_books,
        recommended_books=recommended_books,
        username=username,
        db_available=db_available,
        ui_lang=ui_lang
    )


@bp.route('/books')
def books_catalog():
    ui_lang = _get_ui_lang()
    db_available = current_app.db_service.check_availability()
    username = session.get('username') if db_available else None

    page_str = request.args.get('page', '1')
    try:
        page = max(1, int(page_str))
    except ValueError:
        page = 1

    books = current_app.book_service.get_all_books()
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
    book = current_app.book_service.get_book(slug)
    if not book:
        abort(404)

    ui_lang = _get_ui_lang()
    db_available = current_app.db_service.check_availability()
    username = session.get('username') if db_available else None

    enrolled_count = current_app.user_service.get_enrollment_count(slug) if db_available else 0
    likes_count = current_app.likes_service.get_book_likes(slug) if db_available else 0
    user_liked = current_app.likes_service.has_liked_book(username, slug) if (db_available and username) else False

    enrollment = current_app.user_service.get_enrollment(username, slug) if (db_available and username) else None
    completed_chapters = set(current_app.user_service.get_progress(username, book_slug=slug)) if (db_available and username) else set()

    chapters = current_app.book_service.get_chapters_sidebar(slug)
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
        'cover_url': book.get('cover_static') or url_for('main.book_cover', slug=slug),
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
    book = current_app.book_service.get_book(slug)
    if not book:
        abort(404)

    db_available = current_app.db_service.check_availability()
    username = session.get('username') if db_available else None

    if username and db_available:
        current_app.user_service.enroll_book(username, slug, chapter_id=1)

    return redirect(url_for('main.read_book', slug=slug, chapter=1))


@bp.route('/books/<slug>/cover')
def book_cover(slug):
    book = current_app.book_service.get_book(slug)
    if not book:
        abort(404)

    cover_path = current_app.book_service.get_book_cover_file(slug)
    if not cover_path or not os.path.exists(cover_path):
        abort(404)

    ext = os.path.splitext(cover_path)[1].lower()
    mimetype = {
        '.png': 'image/png',
        '.jpg': 'image/jpeg',
        '.jpeg': 'image/jpeg',
        '.webp': 'image/webp'
    }.get(ext, 'image/jpeg')

    response = send_file(cover_path, mimetype=mimetype, max_age=31536000, conditional=True)
    response.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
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
    book = current_app.book_service.get_book(slug)
    if not book:
        abort(404)

    ui_lang = _get_ui_lang()
    db_available = current_app.db_service.check_availability()
    username = session.get('username') if db_available else None

    sections = current_app.book_service.get_chapters_sidebar(slug)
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

    active_section = current_app.book_service.get_chapter(slug, chapter_id, lang=ui_lang)
    if not active_section:
        chapter_id = sections[0]['id'] if sections else 1
        active_section = current_app.book_service.get_chapter(slug, chapter_id, lang=ui_lang)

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
        db_available=db_available,
        ui_lang=ui_lang
    )


# --- Multi-Book APIs ---

def _chapter_json_payload(slug: str, chapter_id: int, lang: str):
    book = current_app.book_service.get_book(slug)
    if not book:
        return jsonify({'error': 'Book not found'}), 404

    chapter = current_app.book_service.get_chapter(slug, chapter_id, lang=lang)
    if not chapter:
        return jsonify({'error': 'Section not found'}), 404

    db_available = current_app.db_service.check_availability()
    username = session.get('username') if db_available else None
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

    # Audio duration estimation for audio-enabled books (48 Laws of Power)
    body_text = (chapter.get('body') or '').strip()
    audio_duration = 0
    if book.get('has_audio') and body_text:
        text_hash = hashlib.sha256(body_text.encode('utf-8')).hexdigest()
        cache_dir = current_app.config['AUDIO_CACHE_DIR_EN'] if chapter['language'] == 'en' else current_app.config['AUDIO_CACHE_DIR']
        cache_file_path = os.path.join(cache_dir, f"{text_hash}.mp3")
        if os.path.exists(cache_file_path):
            try:
                file_size = os.path.getsize(cache_file_path)
                bytes_per_sec = 8000.0 if chapter['language'] == 'en' else 6000.0
                audio_duration = file_size / bytes_per_sec
            except OSError:
                pass
        if not audio_duration:
            words_count = len(body_text.split())
            audio_duration = max(10, words_count / 2.0)
    else:
        audio_duration = max(10, chapter.get('reading_seconds', 30))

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
        'reading_seconds': chapter.get('reading_seconds', 0),
        'audio_duration': audio_duration
    })


@bp.route('/api/books/<slug>/chapters/<int:chapter_id>')
def get_book_chapter_api(slug, chapter_id):
    lang = request.args.get('lang', 'am')
    return _chapter_json_payload(slug, chapter_id, lang)


@bp.route('/api/books/<slug>/chapters/<int:chapter_id>/like', methods=['POST'])
def like_book_chapter_api(slug, chapter_id):
    if not current_app.db_service.check_availability():
        return jsonify({'error': 'የውሂብ ጎታው መስመር ላይ አይደለም። (Database is offline. Liking is temporarily unavailable.)'}), 503

    chapter = current_app.book_service.get_chapter(slug, chapter_id)
    if not chapter:
        return jsonify({'error': 'Section not found'}), 404

    username = session.get('username')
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
    if not current_app.db_service.check_availability():
        return jsonify({'error': 'የውሂብ ጎታው መስመር ላይ አይደለም። (Database is offline.)'}), 503

    book = current_app.book_service.get_book(slug)
    if not book:
        return jsonify({'error': 'Book not found'}), 404

    username = session.get('username')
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
