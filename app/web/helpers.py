"""Shared presentation helpers for book cards, cover URLs, and asset caching."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from urllib.parse import unquote, urlsplit

from flask import current_app, request, url_for

from app.services.books import format_reading_time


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


def _build_book_card(
    book: dict,
    enrolled_counts: dict,
    book_likes: dict,
    user_states: dict,
    user_liked_slugs: set,
    ui_lang: str,
) -> dict:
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
