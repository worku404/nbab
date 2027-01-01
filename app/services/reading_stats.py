"""Shared reading statistics derived from saved chapter completions."""

from __future__ import annotations

from datetime import datetime, timezone

from app.services.books import WORDS_PER_MINUTE


def _utc_isoformat(value) -> str:
    timestamp = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    return timestamp.astimezone(timezone.utc).isoformat()


def build_reading_stats(
    user_service,
    book_service,
    *,
    username: str,
    language: str,
    is_admin: bool,
) -> dict:
    activity = []
    estimated_reading_seconds = 0
    books = {}

    for completion in user_service.get_completed_chapter_activity(username):
        slug = completion['book_slug']
        if slug not in books:
            books[slug] = book_service.get_book(
                slug,
                viewer_username=username,
                is_admin=is_admin,
            )
        book = books[slug]
        if book:
            available_languages = book.get('languages') or ['am']
            selected_language = (
                language if language in available_languages else available_languages[0]
            )
            word_count = book_service.get_chapter_word_count(
                book,
                completion['chapter_id'],
                selected_language,
            )
            if word_count is not None:
                estimated_reading_seconds += round(
                    word_count * 60 / WORDS_PER_MINUTE
                )

        activity.append({'completed_at': _utc_isoformat(completion['updated_at'])})

    return {
        'completed_chapters': len(activity),
        'estimated_reading_seconds': estimated_reading_seconds,
        'activity': activity,
    }
