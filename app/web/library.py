"""Bookshelf catalog and personal library APIs."""

from __future__ import annotations

import math

from flask import current_app, jsonify, render_template, request

from app.request_context import viewer_context as _viewer_context
from app.services.library import LibraryProRequired, LibraryValidationError
from app.services.library.designs import DEFAULT_DESIGN_ID, DESIGNS
from app.web import _get_ui_lang, bp
from app.web.helpers import _build_book_card

BOOKS_PER_PAGE = 12


def _layout_for(username: str | None, all_cards: list[dict]) -> dict:
    book_slugs = [book["slug"] for book in all_cards]
    if username:
        return current_app.library_service.get_layout(username, book_slugs)
    return current_app.library_service.default_layout(book_slugs)


def _ordered_cards(all_cards: list[dict], layout: dict) -> list[dict]:
    shelf_order = {
        shelf["id"]: index for index, shelf in enumerate(layout["shelves"])
    }
    book_layout = layout["books"]
    original_order = {
        book["slug"]: index for index, book in enumerate(all_cards)
    }
    return sorted(
        all_cards,
        key=lambda book: (
            shelf_order.get(book_layout[book["slug"]]["shelf_id"], len(shelf_order)),
            book_layout[book["slug"]]["position"],
            original_order[book["slug"]],
        ),
    )


def _shelves_for_page(layout: dict, books: list[dict]) -> list[dict]:
    by_shelf: dict[int, list[dict]] = {
        shelf["id"]: [] for shelf in layout["shelves"]
    }
    for book in books:
        shelf_id = layout["books"][book["slug"]]["shelf_id"]
        by_shelf.setdefault(shelf_id, []).append(book)

    shelves = []
    for shelf in layout["shelves"]:
        shelf_id = shelf["id"]
        shelves.append({
            "id": shelf_id,
            "books": by_shelf.get(shelf_id, []),
        })
    return shelves


def _all_visible_book_slugs(username: str, is_admin: bool) -> list[str]:
    books = current_app.book_service.get_all_books(
        viewer_username=username, is_admin=is_admin
    )
    return [book["slug"] for book in books]


def _api_access():
    db_available, username, is_admin = _viewer_context()
    if not db_available:
        return None, None, None, (jsonify({"error": "Database offline."}), 503)
    if not username:
        return None, None, None, (
            jsonify({"error": "Sign in required.", "auth_required": True}),
            401,
        )
    return username, bool(current_app.pro_service.is_pro(username)), is_admin, None


def _json_object():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return None, (jsonify({"error": "A JSON object is required."}), 400)
    return data, None


def _layout_error_response(error: LibraryValidationError):
    status = 403 if isinstance(error, LibraryProRequired) else 400
    return jsonify({
        "error": str(error),
        "pro_required": status == 403,
    }), status


@bp.route("/books")
def books_catalog():
    ui_lang = _get_ui_lang()
    db_available, username, is_admin = _viewer_context()

    page_str = request.args.get("page", "1")
    try:
        page = max(1, int(page_str))
    except ValueError:
        page = 1

    books = current_app.book_service.get_all_books(
        viewer_username=username, is_admin=is_admin
    )
    enrolled_counts = (
        current_app.user_service.get_all_enrollment_counts() if db_available else {}
    )
    book_likes = current_app.likes_service.get_all_book_likes() if db_available else {}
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

    all_cards = [
        _build_book_card(book, enrolled_counts, book_likes, user_states, user_liked_slugs, ui_lang)
        for book in books
    ]
    layout = _layout_for(username, all_cards)
    all_cards = _ordered_cards(all_cards, layout)

    total_books = len(all_cards)
    total_pages = max(1, math.ceil(total_books / BOOKS_PER_PAGE))
    if page > total_pages:
        page = total_pages

    start = (page - 1) * BOOKS_PER_PAGE
    paginated_books = all_cards[start:start + BOOKS_PER_PAGE]
    is_pro = bool(username and current_app.pro_service.is_pro(username))
    shelves = _shelves_for_page(layout, paginated_books)
    layout_books = layout["books"]
    for shelf in shelves:
        for book in shelf["books"]:
            book["shelf_id"] = layout_books[book["slug"]]["shelf_id"]
            book["shelf_position"] = layout_books[book["slug"]]["position"]

    selected_design_id = layout["design_id"] if is_pro else DEFAULT_DESIGN_ID
    selected_design = DESIGNS[selected_design_id]
    return render_template(
        "library/books.html",
        books=paginated_books,
        shelves=shelves,
        designs=DESIGNS,
        selected_design_id=selected_design_id,
        selected_design=selected_design,
        total_books=total_books,
        page=page,
        total_pages=total_pages,
        username=username,
        db_available=db_available,
        is_pro=is_pro,
        ui_lang=ui_lang,
    )


@bp.route("/api/library/design", methods=["POST"])
def save_library_design():
    username, is_pro, is_admin, error = _api_access()
    if error:
        return error
    data, error = _json_object()
    if error:
        return error
    try:
        book_slugs = _all_visible_book_slugs(username, is_admin)
        layout = current_app.library_service.save_design(
            username, data.get("design_id"), book_slugs, is_pro=is_pro
        )
    except LibraryValidationError as validation_error:
        return _layout_error_response(validation_error)
    return jsonify({"design_id": layout["design_id"]})


@bp.route("/api/library/move", methods=["POST"])
def move_library_books():
    username, _, is_admin, error = _api_access()
    if error:
        return error
    data, error = _json_object()
    if error:
        return error
    try:
        layout = current_app.library_service.move_books(
            username,
            data.get("book_slugs"),
            data.get("shelf_id"),
            _all_visible_book_slugs(username, is_admin),
        )
    except LibraryValidationError as validation_error:
        return _layout_error_response(validation_error)
    return jsonify({
        "shelf_id": data.get("shelf_id"),
        "moved": len(set(data["book_slugs"])),
        "shelves": layout["shelves"],
    })


