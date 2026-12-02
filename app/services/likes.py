DEFAULT_BOOK_SLUG = "the-48-laws-of-power"


class LikesService:
    def __init__(self, db_service=None, db_path=None):
        if db_service is None:
            from app.services.db import DatabaseService
            db_service = DatabaseService(db_path=db_path)
        self.db_service = db_service

    # --- Chapter-level likes (scoped by book_slug + chapter_id) ---

    def get_likes(self, section_id: int, book_slug: str = DEFAULT_BOOK_SLUG) -> int:
        cursor = self.db_service.execute(
            "SELECT like_count FROM chapter_likes WHERE book_slug = ? AND chapter_id = ?",
            (book_slug, section_id)
        )
        row = cursor.fetchone()
        cursor.close()
        return int(row['like_count']) if row else 0

    def has_liked(self, username: str, section_id: int, book_slug: str = DEFAULT_BOOK_SLUG) -> bool:
        if not username:
            return False
        cursor = self.db_service.execute(
            "SELECT 1 FROM user_chapter_likes WHERE username = ? AND book_slug = ? AND chapter_id = ?",
            (username.strip(), book_slug, section_id)
        )
        row = cursor.fetchone()
        cursor.close()
        return row is not None

    def add_like(self, username: str, section_id: int, book_slug: str = DEFAULT_BOOK_SLUG) -> tuple[int, bool]:
        if not username:
            return self.get_likes(section_id, book_slug=book_slug), False

        uname = username.strip()
        try:
            cursor_vis = self.db_service.execute("""
                INSERT INTO user_chapter_likes (username, book_slug, chapter_id)
                VALUES (?, ?, ?)
                ON CONFLICT (username, book_slug, chapter_id) DO NOTHING
            """, (uname, book_slug, section_id))
            inserted = cursor_vis.rowcount == 1
            cursor_vis.close()

            if not inserted:
                self.db_service.rollback()
                return self.get_likes(section_id, book_slug=book_slug), False

            if self.db_service.is_postgres():
                cursor_like = self.db_service.execute("""
                    INSERT INTO chapter_likes (book_slug, chapter_id, like_count)
                    VALUES (?, ?, 1)
                    ON CONFLICT (book_slug, chapter_id)
                    DO UPDATE SET like_count = chapter_likes.like_count + 1
                """, (book_slug, section_id))
            else:
                cursor_like = self.db_service.execute("""
                    INSERT INTO chapter_likes (book_slug, chapter_id, like_count)
                    VALUES (?, ?, 1)
                    ON CONFLICT (book_slug, chapter_id)
                    DO UPDATE SET like_count = like_count + 1
                """, (book_slug, section_id))
            cursor_like.close()

            self.db_service.commit()
            return self.get_likes(section_id, book_slug=book_slug), True
        except Exception:
            self.db_service.rollback()
            return self.get_likes(section_id, book_slug=book_slug), False

    def remove_like(self, username: str, section_id: int, book_slug: str = DEFAULT_BOOK_SLUG) -> tuple[int, bool]:
        if not username:
            return self.get_likes(section_id, book_slug=book_slug), False

        uname = username.strip()
        try:
            cursor_del = self.db_service.execute("""
                DELETE FROM user_chapter_likes
                WHERE username = ? AND book_slug = ? AND chapter_id = ?
            """, (uname, book_slug, section_id))
            deleted = cursor_del.rowcount > 0
            cursor_del.close()

            if not deleted:
                self.db_service.rollback()
                return self.get_likes(section_id, book_slug=book_slug), False

            cursor_like = self.db_service.execute("""
                UPDATE chapter_likes
                SET like_count = CASE WHEN like_count > 0 THEN like_count - 1 ELSE 0 END
                WHERE book_slug = ? AND chapter_id = ?
            """, (book_slug, section_id))
            cursor_like.close()

            self.db_service.commit()
            return self.get_likes(section_id, book_slug=book_slug), True
        except Exception:
            self.db_service.rollback()
            return self.get_likes(section_id, book_slug=book_slug), False

    def toggle_like(self, username: str, section_id: int, book_slug: str = DEFAULT_BOOK_SLUG) -> tuple[int, bool]:
        """
        Toggles like for a user on a given chapter.
        Returns tuple: (current_like_count, is_liked)
        """
        if not username:
            return self.get_likes(section_id, book_slug=book_slug), False

        uname = username.strip()
        if self.has_liked(uname, section_id, book_slug=book_slug):
            likes_count, _ = self.remove_like(uname, section_id, book_slug=book_slug)
            return likes_count, False
        likes_count, _ = self.add_like(uname, section_id, book_slug=book_slug)
        return likes_count, True

    # --- Book-level likes (for catalog & recommendations) ---

    def get_book_likes(self, book_slug: str) -> int:
        if not book_slug:
            return 0
        cursor = self.db_service.execute(
            "SELECT like_count FROM book_likes WHERE book_slug = ?",
            (book_slug,)
        )
        row = cursor.fetchone()
        cursor.close()
        return int(row['like_count']) if row else 0

    def has_liked_book(self, username: str, book_slug: str) -> bool:
        if not username or not book_slug:
            return False
        cursor = self.db_service.execute(
            "SELECT 1 FROM user_book_likes WHERE username = ? AND book_slug = ?",
            (username.strip(), book_slug)
        )
        row = cursor.fetchone()
        cursor.close()
        return row is not None

    def get_all_book_likes(self) -> dict[str, int]:
        """Returns {book_slug: like_count} across all books in 1 query."""
        cursor = self.db_service.execute("SELECT book_slug, like_count FROM book_likes")
        rows = cursor.fetchall()
        cursor.close()
        return {row['book_slug']: int(row['like_count']) for row in rows}

    def get_user_liked_books(self, username: str) -> set[str]:
        if not username:
            return set()
        cursor = self.db_service.execute(
            "SELECT book_slug FROM user_book_likes WHERE username = ?",
            (username.strip(),)
        )
        rows = cursor.fetchall()
        cursor.close()
        return {row['book_slug'] for row in rows}

    def toggle_book_like(self, username: str, book_slug: str) -> tuple[int, bool]:
        """Toggles a book-level like for an authenticated user."""
        if not username or not book_slug:
            return self.get_book_likes(book_slug), False

        uname = username.strip()
        try:
            if self.has_liked_book(uname, book_slug):
                cur_del = self.db_service.execute(
                    "DELETE FROM user_book_likes WHERE username = ? AND book_slug = ?",
                    (uname, book_slug)
                )
                deleted = cur_del.rowcount > 0
                cur_del.close()
                if deleted:
                    cur_upd = self.db_service.execute("""
                        UPDATE book_likes
                        SET like_count = CASE WHEN like_count > 0 THEN like_count - 1 ELSE 0 END
                        WHERE book_slug = ?
                    """, (book_slug,))
                    cur_upd.close()
                self.db_service.commit()
                return self.get_book_likes(book_slug), False

            cur_ins = self.db_service.execute("""
                INSERT INTO user_book_likes (username, book_slug)
                VALUES (?, ?)
                ON CONFLICT (username, book_slug) DO NOTHING
            """, (uname, book_slug))
            inserted = cur_ins.rowcount == 1
            cur_ins.close()
            if inserted:
                if self.db_service.is_postgres():
                    cur_upd = self.db_service.execute("""
                        INSERT INTO book_likes (book_slug, like_count)
                        VALUES (?, 1)
                        ON CONFLICT (book_slug)
                        DO UPDATE SET like_count = book_likes.like_count + 1
                    """, (book_slug,))
                else:
                    cur_upd = self.db_service.execute("""
                        INSERT INTO book_likes (book_slug, like_count)
                        VALUES (?, 1)
                        ON CONFLICT (book_slug)
                        DO UPDATE SET like_count = like_count + 1
                    """, (book_slug,))
                cur_upd.close()
            self.db_service.commit()
            return self.get_book_likes(book_slug), True
        except Exception:
            self.db_service.rollback()
            return self.get_book_likes(book_slug), False
