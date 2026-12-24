"""Book lifecycle statuses, repository errors, and centralized access policy."""

from __future__ import annotations

from typing import Any, Optional


class BookStatus:
    DRAFT = "draft"
    PRIVATE = "private"
    PENDING_APPROVAL = "pending_approval"
    PUBLIC = "public"
    REJECTED = "rejected"

    ALL = frozenset({DRAFT, PRIVATE, PENDING_APPROVAL, PUBLIC, REJECTED})
    PRIVATE_EDITABLE = frozenset({DRAFT, PRIVATE, REJECTED})


class BookRepositoryError(RuntimeError):
    """Base error for database book operations."""

    code: str = "BOOK_REPO_ERROR"

    def __init__(self, message: str, code: Optional[str] = None):
        super().__init__(message)
        if code:
            self.code = code


class BookNotFoundError(BookRepositoryError):
    code = "BOOK_NOT_FOUND"


class BookAccessError(PermissionError):
    code = "BOOK_ACCESS_DENIED"


class BookAccessPolicy:
    """Centralized authorization policy for book visibility and mutation."""

    @staticmethod
    def can_view(
        book: Optional[dict[str, Any]],
        viewer_username: Optional[str] = None,
        is_admin: bool = False,
    ) -> bool:
        if not book:
            return False
        if book.get("source") != "database":
            return True
        if book.get("status") == BookStatus.PUBLIC:
            return True
        if is_admin:
            return True
        if viewer_username and book.get("owner_username") == viewer_username.strip():
            return True
        return False

    @staticmethod
    def can_edit(
        book: Optional[dict[str, Any]],
        actor_username: Optional[str] = None,
        is_admin: bool = False,
    ) -> bool:
        if not book or book.get("source") != "database":
            return False
        if is_admin:
            return True
        if actor_username and book.get("owner_username") == actor_username.strip():
            return True
        return False
