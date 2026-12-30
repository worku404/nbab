"""Persistence operations for user-owned, book-scoped chapter bookmarks."""

from __future__ import annotations

from typing import Any


class BookmarkService:
    def __init__(self, db_service: Any):
        if db_service is None:
            raise ValueError("db_service is required for BookmarkService.")
        self.db_service = db_service

    def list_chapter_ids(self, username: str, book_slug: str) -> list[int]:
        cursor = self.db_service.execute(
            """
            SELECT chapter_id FROM user_bookmarks
            WHERE username = ? AND book_slug = ?
            ORDER BY created_at DESC, chapter_id
            """,
            (username.strip(), book_slug),
        )
        rows = cursor.fetchall()
        cursor.close()
        return [int(row["chapter_id"]) for row in rows]

    def list_for_user(self, username: str) -> list[dict[str, Any]]:
        cursor = self.db_service.execute(
            """
            SELECT book_slug, chapter_id
            FROM user_bookmarks
            WHERE username = ?
            ORDER BY created_at DESC, book_slug, chapter_id
            """,
            (username.strip(),),
        )
        rows = cursor.fetchall()
        cursor.close()
        return [
            {
                "book_slug": row["book_slug"],
                "chapter_id": int(row["chapter_id"]),
            }
            for row in rows
        ]

    def add(self, username: str, book_slug: str, chapter_id: int) -> bool:
        try:
            cursor = self.db_service.execute(
                """
                INSERT INTO user_bookmarks (username, book_slug, chapter_id)
                VALUES (?, ?, ?)
                ON CONFLICT (username, book_slug, chapter_id) DO NOTHING
                """,
                (username.strip(), book_slug, chapter_id),
            )
            changed = cursor.rowcount > 0
            cursor.close()
            self.db_service.commit()
            return changed
        except Exception:
            self.db_service.rollback()
            raise

    def remove(self, username: str, book_slug: str, chapter_id: int) -> bool:
        try:
            cursor = self.db_service.execute(
                """
                DELETE FROM user_bookmarks
                WHERE username = ? AND book_slug = ? AND chapter_id = ?
                """,
                (username.strip(), book_slug, chapter_id),
            )
            changed = cursor.rowcount > 0
            cursor.close()
            self.db_service.commit()
            return changed
        except Exception:
            self.db_service.rollback()
            raise
