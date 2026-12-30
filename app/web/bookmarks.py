"""Pages for a reader's saved chapters."""

from __future__ import annotations

from flask import abort, current_app, jsonify, redirect, render_template, request, url_for

from app.request_context import viewer_context as _viewer_context
from app.web import _get_ui_lang, bp


def _bookmark_access():
    db_available, username, is_admin = _viewer_context()
    if not db_available:
        return None, (jsonify({'error': 'Database offline'}), 503)
    if not username:
        return None, (jsonify({'error': 'Sign in required.', 'auth_required': True}), 401)
    if not current_app.pro_service.has_feature(username, 'bookmarks'):
        return None, (jsonify({
            'error': 'Chapter bookmarks are a Pro feature.',
            'pro_required': True,
        }), 403)
    return (username, is_admin), None


def _bookmarks_for_user(username: str, is_admin: bool, ui_lang: str) -> list[dict]:
    books_by_slug: dict[str, dict | None] = {}
    sidebar_by_book: dict[str, dict[int, dict]] = {}
    items = []

    for saved in current_app.bookmark_service.list_for_user(username):
        slug = saved['book_slug']
        if slug not in books_by_slug:
            books_by_slug[slug] = current_app.book_service.get_book(
                slug,
                viewer_username=username,
                is_admin=is_admin,
            )
        book = books_by_slug[slug]
        if not book:
            continue

        if slug not in sidebar_by_book:
            sidebar_by_book[slug] = {
                chapter['id']: chapter
                for chapter in current_app.book_service.get_chapters_sidebar(
                    slug,
                    viewer_username=username,
                    is_admin=is_admin,
                )
            }

        chapter_id = saved['chapter_id']
        chapter = sidebar_by_book[slug].get(chapter_id)
        chapter_label = (
            chapter.get('label_en' if ui_lang == 'en' else 'label')
            if chapter
            else f"{'Chapter' if ui_lang == 'en' else 'ምዕራፍ'} {chapter_id}"
        )
        language_title = (
            chapter.get('title_en' if ui_lang == 'en' else 'title')
            if chapter
            else None
        )
        available = bool(language_title)
        chapter_title = language_title or chapter_label
        items.append({
            'book_slug': slug,
            'book_title': book['title_en' if ui_lang == 'en' else 'title_am'],
            'chapter_id': chapter_id,
            'chapter_label': chapter_label,
            'chapter_title': chapter_title,
            'available': available,
        })
    return items


@bp.route('/api/bookmarks')
def list_all_bookmarks_api():
    access, error = _bookmark_access()
    if error:
        return error
    username, is_admin = access
    ui_lang = request.args.get('lang', 'am').strip().lower()
    if ui_lang not in {'am', 'en'}:
        return jsonify({'error': 'Language must be am or en.'}), 400
    return jsonify({'bookmarks': _bookmarks_for_user(username, is_admin, ui_lang)})


@bp.route('/bookmarks')
def bookmarks_page():
    db_available, username, is_admin = _viewer_context()
    if not db_available:
        abort(503)
    if not username or not current_app.pro_service.has_feature(username, 'bookmarks'):
        return redirect(url_for('main.pro_comparison_page'))

    ui_lang = _get_ui_lang()
    bookmarks_by_book: dict[str, dict] = {}
    for item in _bookmarks_for_user(username, is_admin, ui_lang):
        slug = item['book_slug']
        group = bookmarks_by_book.setdefault(
            slug,
            {
                'slug': slug,
                'title': item['book_title'],
                'items': [],
            },
        )
        group['items'].append({
            'chapter_id': item['chapter_id'],
            'label': item['chapter_label'],
            'title': item['chapter_title'],
            'available': item['available'],
            'read_url': url_for(
                'main.read_book', slug=slug, chapter=item['chapter_id'], lang=ui_lang
            ) if item['available'] else None,
            'remove_url': url_for(
                'main.update_bookmark_api', slug=slug, chapter_id=item['chapter_id']
            ),
        })

    return render_template(
        'pro/bookmarks.html',
        ui_lang=ui_lang,
        username=username,
        bookmark_groups=list(bookmarks_by_book.values()),
        bookmark_count=sum(len(group['items']) for group in bookmarks_by_book.values()),
    )
