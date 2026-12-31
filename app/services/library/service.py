"""Validation and operations for personal library layouts."""

from __future__ import annotations

from typing import Any

from app.services.library.access import LibraryAccessPolicy
from app.services.library.designs import DEFAULT_DESIGN_ID, DESIGNS
from app.services.library.repository import LibraryRepository


class LibraryValidationError(ValueError):
    """A requested layout change contains invalid or unavailable data."""


class LibraryProRequired(LibraryValidationError):
    """A requested library action is available to Pro users only."""


class LibraryStateError(RuntimeError):
    """Persisted library state is invalid and cannot be served safely."""


class LibraryService:
    FREE_SHELVES = (
        {"id": 1, "name": "Shelf 1"},
        {"id": 2, "name": "Shelf 2"},
    )

    def __init__(self, db_service: Any):
        self.repository = LibraryRepository(db_service)

    @classmethod
    def _default_layout(cls, book_slugs: list[str]) -> dict:
        return {
            "design_id": DEFAULT_DESIGN_ID,
            "shelves": [dict(shelf) for shelf in cls.FREE_SHELVES],
            "books": {
                slug: {"shelf_id": 1, "position": index}
                for index, slug in enumerate(book_slugs)
            },
        }

    @classmethod
    def _validate_layout(cls, layout: Any) -> dict:
        if not isinstance(layout, dict):
            raise LibraryStateError("Stored library layout must be an object.")
        design_id = layout.get("design_id")
        shelves = layout.get("shelves")
        books = layout.get("books")
        if (
            not isinstance(design_id, str)
            or design_id not in DESIGNS
            or not isinstance(shelves, list)
            or not isinstance(books, dict)
        ):
            raise LibraryStateError("Stored library layout is invalid.")

        seen_ids = set()
        for shelf in shelves:
            if not isinstance(shelf, dict):
                raise LibraryStateError("Stored shelf entry is invalid.")
            shelf_id = shelf.get("id")
            name = shelf.get("name")
            if (
                not isinstance(shelf_id, int)
                or isinstance(shelf_id, bool)
                or shelf_id < 1
                or shelf_id in seen_ids
                or not isinstance(name, str)
                or not name.strip()
                or len(name) > 80
            ):
                raise LibraryStateError("Stored shelf entry is invalid.")
            seen_ids.add(shelf_id)
        if not {1, 2}.issubset(seen_ids):
            raise LibraryStateError("Stored library is missing its default shelves.")
        validated_shelves = [dict(shelf) for shelf in cls.FREE_SHELVES]

        books_by_shelf: dict[int, list[tuple[str, int]]] = {1: [], 2: []}
        legacy_shelf_books: list[tuple[int, str, int]] = []
        for slug, entry in books.items():
            if not isinstance(slug, str) or not isinstance(entry, dict):
                raise LibraryStateError("Stored book entry is invalid.")
            shelf_id = entry.get("shelf_id")
            position = entry.get("position")
            if (
                not isinstance(shelf_id, int)
                or isinstance(shelf_id, bool)
                or shelf_id not in seen_ids
                or not isinstance(position, int)
                or isinstance(position, bool)
                or position < 0
            ):
                raise LibraryStateError("Stored book entry is invalid.")
            if shelf_id in (1, 2):
                books_by_shelf[shelf_id].append((slug, position))
            else:
                legacy_shelf_books.append((shelf_id, slug, position))

        validated_books = {}
        for shelf_id in (1, 2):
            ordered_books = sorted(books_by_shelf[shelf_id], key=lambda item: (item[1], item[0]))
            if shelf_id == 1:
                ordered_books.extend(
                    (slug, position)
                    for _, slug, position in sorted(
                        legacy_shelf_books,
                        key=lambda item: (item[0], item[2], item[1]),
                    )
                )
            for position, (slug, _) in enumerate(ordered_books):
                validated_books[slug] = {"shelf_id": shelf_id, "position": position}

        return {
            "design_id": design_id,
            "shelves": validated_shelves,
            "books": validated_books,
        }

    def get_layout(self, username: str, book_slugs: list[str]) -> dict:
        clean_username = self._clean_username(username)
        unique_slugs = self._clean_slugs(book_slugs)
        layout = self.repository.load(clean_username)
        if layout is None:
            layout = self._default_layout(unique_slugs)
        else:
            layout = self._validate_layout(layout)

        assigned = layout["books"]
        next_position = max(
            (
                entry["position"]
                for entry in assigned.values()
                if entry["shelf_id"] == 1
            ),
            default=-1,
        ) + 1
        for slug in unique_slugs:
            if slug not in assigned:
                assigned[slug] = {"shelf_id": 1, "position": next_position}
                next_position += 1
        return layout

    def default_layout(self, book_slugs: list[str]) -> dict:
        return self._default_layout(self._clean_slugs(book_slugs))

    def save_design(
        self,
        username: str,
        design_id: Any,
        book_slugs: list[str],
        *,
        is_pro: bool,
    ) -> dict:
        if not LibraryAccessPolicy.can_select_design(is_pro=is_pro):
            raise LibraryProRequired("Changing the shelf design is a Pro feature.")
        if not isinstance(design_id, str) or design_id not in DESIGNS:
            raise LibraryValidationError("Unknown library design.")
        layout = self.get_layout(username, book_slugs)
        layout["design_id"] = design_id
        self.repository.save(self._clean_username(username), layout)
        return layout

    def move_books(
        self,
        username: str,
        book_slugs: Any,
        shelf_id: Any,
        all_book_slugs: list[str],
    ) -> dict:
        clean_slugs = self._clean_slugs(book_slugs)
        clean_shelf_id = self._clean_shelf_id(shelf_id)
        if not clean_slugs:
            raise LibraryValidationError("Select at least one book to move.")
        if not LibraryAccessPolicy.can_move_to_shelf(clean_shelf_id):
            raise LibraryValidationError("Books can only be moved between the two existing shelves.")

        layout = self.get_layout(username, all_book_slugs)
        shelves = {shelf["id"] for shelf in layout["shelves"]}
        if clean_shelf_id not in shelves:
            raise LibraryValidationError("The selected shelf does not exist.")
        available_slugs = set(self._clean_slugs(all_book_slugs))
        if any(slug not in available_slugs for slug in clean_slugs):
            raise LibraryValidationError("A selected book is no longer available.")

        target_books = self._books_on_shelf(layout, clean_shelf_id)
        target_position = len(target_books)
        for slug in clean_slugs:
            if slug not in target_books:
                layout["books"][slug] = {
                    "shelf_id": clean_shelf_id,
                    "position": target_position,
                }
                target_position += 1
        self._normalize_positions(layout)
        self.repository.save(self._clean_username(username), layout)
        return layout

    @classmethod
    def _books_on_shelf(cls, layout: dict, shelf_id: int) -> list[str]:
        return [
            slug
            for slug, entry in sorted(
                layout["books"].items(),
                key=lambda item: (item[1]["position"], item[0]),
            )
            if entry["shelf_id"] == shelf_id
        ]

    @classmethod
    def _normalize_positions(cls, layout: dict) -> None:
        for shelf in layout["shelves"]:
            for position, slug in enumerate(cls._books_on_shelf(layout, shelf["id"])):
                layout["books"][slug]["position"] = position

    @staticmethod
    def _clean_username(username: Any) -> str:
        if not isinstance(username, str) or not username.strip():
            raise LibraryValidationError("A signed-in account is required.")
        return username.strip()

    @classmethod
    def _clean_slugs(cls, slugs: Any) -> list[str]:
        if not isinstance(slugs, list):
            raise LibraryValidationError("Book identifiers must be a list.")
        cleaned = []
        seen = set()
        for slug in slugs:
            value = cls._clean_slug(slug)
            if value not in seen:
                cleaned.append(value)
                seen.add(value)
        return cleaned

    @staticmethod
    def _clean_slug(slug: Any) -> str:
        if not isinstance(slug, str) or not slug.strip() or len(slug) > 120:
            raise LibraryValidationError("A valid book identifier is required.")
        return slug.strip()

    @staticmethod
    def _clean_shelf_id(shelf_id: Any) -> int:
        if isinstance(shelf_id, bool) or not isinstance(shelf_id, (int, str)):
            raise LibraryValidationError("A valid shelf is required.")
        try:
            cleaned = int(shelf_id)
        except (TypeError, ValueError) as error:
            raise LibraryValidationError("A valid shelf is required.") from error
        if cleaned < 1:
            raise LibraryValidationError("A valid shelf is required.")
        return cleaned
