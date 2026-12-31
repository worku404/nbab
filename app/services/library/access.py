"""Feature rules for the personal library."""

from __future__ import annotations


class LibraryAccessPolicy:
    FREE_SHELF_IDS = frozenset((1, 2))

    @classmethod
    def can_move_to_shelf(cls, shelf_id: int) -> bool:
        return shelf_id in cls.FREE_SHELF_IDS

    @staticmethod
    def can_select_design(*, is_pro: bool) -> bool:
        return is_pro
