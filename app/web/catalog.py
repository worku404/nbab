"""Platform catalog pages: home, books directory, book overview, and enrollment."""

from __future__ import annotations

import math

from flask import abort, current_app, redirect, render_template, request, url_for

from app.request_context import viewer_context as _viewer_context
from app.services.book_access import BookAccessPolicy
from app.services.books import format_reading_time
from app.services.reading_stats import build_reading_stats
from app.web import _get_ui_lang, bp
from app.web.helpers import _book_cover_url, _build_book_card

BOOKS_PER_PAGE = 12


def _recommendation_score(card: dict) -> float:
    """
    Simple deterministic recommendation score:
    rewards book likes, enrolled readers, and approachable reading time.
    """
    secs = card['total_seconds_am'] or card['total_seconds_en'] or 0
    quick_bonus = 4 if 0 < secs <= 3600 else (2 if secs <= 12000 else 0)
    return (card['likes_count'] * 3) + (card['enrolled_count'] * 2) + quick_bonus


@bp.route('/stats')
def stats_page():
    ui_lang = _get_ui_lang()
    db_available, username, is_admin = _viewer_context()
    stats = (
        build_reading_stats(
            current_app.user_service,
            current_app.book_service,
            username=username,
            language=ui_lang,
            is_admin=is_admin,
        )
        if db_available and username
        else {'activity': [], 'completed_chapters': 0, 'estimated_reading_seconds': 0}
    )

    return render_template(
        'stats.html',
        ui_lang=ui_lang,
        username=username,
        db_available=db_available,
        activity=stats['activity'],
        total_chapters=stats['completed_chapters'],
        estimated_reading_time=format_reading_time(
            stats['estimated_reading_seconds'], ui_lang
        ),
    )


@bp.route('/')
def home():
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
