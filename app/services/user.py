import os
from werkzeug.security import generate_password_hash, check_password_hash

class UserService:
    def __init__(self, db_service=None, db_path=None, admin_usernames=None):
        if db_service is None:
            from app.services.db import DatabaseService
            db_service = DatabaseService(db_path=db_path)
        self.db_service = db_service
        self._admin_usernames = admin_usernames

    @property
    def admin_usernames(self) -> set[str]:
        if self._admin_usernames is not None:
            return self._admin_usernames
        raw = os.environ.get("ADMIN_USERNAMES", "")
        return {u.strip() for u in raw.split(",") if u.strip()}

    def is_admin(self, username: str) -> bool:
        """Returns True if the user is configured in ADMIN_USERNAMES or has role='admin' in DB."""
        if not username or not username.strip():
            return False
        clean = username.strip()
        if clean in self.admin_usernames:
            return True
        cursor = self.db_service.execute(
            "SELECT role FROM users WHERE username = ?",
            (clean,)
        )
        row = cursor.fetchone()
        cursor.close()
        return bool(row and row["role"] == "admin")

    def user_exists(self, username: str) -> bool:
        """Returns True if the username exists in the users table."""
        if not username:
            return False
        cursor = self.db_service.execute(
            "SELECT 1 FROM users WHERE username = ?",
            (username.strip(),)
        )
        row = cursor.fetchone()
        cursor.close()
        return row is not None

    def create_user(self, username: str, password: str) -> bool:
        """Creates a new user with a hashed password. Returns True if successful."""
        if not username or not password:
            return False
        hashed_password = generate_password_hash(password)
        try:
            cursor = self.db_service.execute(
                "INSERT INTO users (username, password) VALUES (?, ?)",
                (username.strip(), hashed_password)
            )
            cursor.close()
            self.db_service.commit()
            return True
        except Exception:
            self.db_service.rollback()
            return False

    def verify_user(self, username: str, password: str) -> bool:
        """Verifies if the credentials are correct. Returns True if verified."""
        if not username or not password:
            return False
        cursor = self.db_service.execute(
            "SELECT password FROM users WHERE username = ?",
            (username.strip(),)
        )
        row = cursor.fetchone()
        cursor.close()
        if row and check_password_hash(row['password'], password):
            return True
        return False

    def is_enrolled(self, username: str, book_slug: str) -> bool:
        """Returns True if the user is enrolled in the given book."""
        if not username or not book_slug:
            return False
        cursor = self.db_service.execute(
            "SELECT 1 FROM book_enrollments WHERE username = ? AND book_slug = ?",
            (username.strip(), book_slug)
        )
        row = cursor.fetchone()
        cursor.close()
        return row is not None

    def get_enrollment(self, username: str, book_slug: str):
        """Returns enrollment record dict for a user and book, or None."""
        if not username or not book_slug:
            return None
        cursor = self.db_service.execute(
            "SELECT book_slug, last_chapter_id, last_read_at FROM book_enrollments WHERE username = ? AND book_slug = ?",
            (username.strip(), book_slug)
        )
        row = cursor.fetchone()
        cursor.close()
        if not row:
            return None
        return {
            'book_slug': row['book_slug'],
            'last_chapter_id': row['last_chapter_id'],
            'last_read_at': row['last_read_at'],
        }

    def enroll_book(self, username: str, book_slug: str, chapter_id: int = 1) -> bool:
        """Enrolls the user in a book (or refreshes last_read_at if already enrolled)."""
        if not username or not book_slug:
            return False
        uname = username.strip()
        try:
            if self.db_service.is_postgres():
                cursor = self.db_service.execute("""
                    INSERT INTO book_enrollments (username, book_slug, last_chapter_id, last_read_at)
                    VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                    ON CONFLICT (username, book_slug)
                    DO UPDATE SET last_read_at = CURRENT_TIMESTAMP
                """, (uname, book_slug, chapter_id))
            else:
                cursor = self.db_service.execute("""
                    INSERT INTO book_enrollments (username, book_slug, last_chapter_id, last_read_at)
                    VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                    ON CONFLICT (username, book_slug)
                    DO UPDATE SET last_read_at = CURRENT_TIMESTAMP
                """, (uname, book_slug, chapter_id))
            cursor.close()
            self.db_service.commit()
            return True
        except Exception:
            self.db_service.rollback()
            return False

    def touch_book_activity(self, username: str, book_slug: str, chapter_id: int) -> bool:
        """Updates last_read_at and last_chapter_id ONLY if already enrolled."""
        if not username or not book_slug:
            return False
        try:
            cursor = self.db_service.execute("""
                UPDATE book_enrollments
                SET last_chapter_id = ?, last_read_at = CURRENT_TIMESTAMP
                WHERE username = ? AND book_slug = ?
            """, (chapter_id, username.strip(), book_slug))
            cursor.close()
            self.db_service.commit()
            return True
        except Exception:
            self.db_service.rollback()
            return False

    def get_all_enrollment_counts(self) -> dict[str, int]:
        """Returns {book_slug: total_enrolled_students} in a single aggregate query."""
        cursor = self.db_service.execute(
            "SELECT book_slug, COUNT(*) AS cnt FROM book_enrollments GROUP BY book_slug"
        )
        rows = cursor.fetchall()
        cursor.close()
        return {row['book_slug']: int(row['cnt']) for row in rows}

    def get_enrollment_count(self, book_slug: str) -> int:
        """Returns total enrolled students for one book."""
        if not book_slug:
            return 0
        cursor = self.db_service.execute(
            "SELECT COUNT(*) AS cnt FROM book_enrollments WHERE book_slug = ?",
            (book_slug,)
        )
        row = cursor.fetchone()
        cursor.close()
        return int(row['cnt']) if row else 0

    def get_recent_enrollments(self, username: str, limit: int = 4) -> list[dict]:
        """Returns the user's most recently read books with completed chapter counts."""
        if not username:
            return []
        uname = username.strip()
        cursor = self.db_service.execute("""
            SELECT
                e.book_slug,
                e.last_chapter_id,
                e.last_read_at,
                COALESCE(p.completed_count, 0) AS completed_count
            FROM book_enrollments e
            LEFT JOIN (
                SELECT book_slug, COUNT(*) AS completed_count
                FROM chapter_progress
                WHERE username = ? AND completed = 1
                GROUP BY book_slug
            ) p ON e.book_slug = p.book_slug
            WHERE e.username = ?
            ORDER BY e.last_read_at DESC
            LIMIT ?
        """, (uname, uname, limit))
        rows = cursor.fetchall()
        cursor.close()
        return [
            {
                'book_slug': row['book_slug'],
                'last_chapter_id': int(row['last_chapter_id']),
                'last_read_at': row['last_read_at'],
                'completed_count': int(row['completed_count']),
            }
            for row in rows
        ]

    def get_user_book_states(self, username: str) -> dict[str, dict]:
        """Returns {book_slug: {enrolled, last_chapter_id, completed_count}} for the user."""
        if not username:
            return {}
        uname = username.strip()
        cursor = self.db_service.execute("""
            SELECT
                e.book_slug,
                e.last_chapter_id,
                COALESCE(p.completed_count, 0) AS completed_count
            FROM book_enrollments e
            LEFT JOIN (
                SELECT book_slug, COUNT(*) AS completed_count
                FROM chapter_progress
                WHERE username = ? AND completed = 1
                GROUP BY book_slug
            ) p ON e.book_slug = p.book_slug
            WHERE e.username = ?
        """, (uname, uname))
        rows = cursor.fetchall()
        cursor.close()
        return {
            row['book_slug']: {
                'enrolled': True,
                'last_chapter_id': int(row['last_chapter_id']),
                'completed_count': int(row['completed_count']),
            }
            for row in rows
        }

    def get_progress(self, username: str, book_slug: str) -> list[int]:
        """Fetches the list of completed chapter IDs for the user in a book."""
        if not username:
            return []
        cursor = self.db_service.execute(
            "SELECT chapter_id FROM chapter_progress WHERE username = ? AND book_slug = ? AND completed = 1",
            (username.strip(), book_slug)
        )
        rows = cursor.fetchall()
        cursor.close()
        return [int(row['chapter_id']) for row in rows]

    def get_completed_chapter_activity(self, username: str) -> list[dict]:
        """Fetches the latest completion timestamp for each completed chapter."""
        if not username:
            return []
        cursor = self.db_service.execute(
            """
            SELECT book_slug, chapter_id, updated_at
            FROM chapter_progress
            WHERE username = ? AND completed = 1
            """,
            (username.strip(),),
        )
        rows = cursor.fetchall()
        cursor.close()
        return [
            {
                'book_slug': row['book_slug'],
                'chapter_id': int(row['chapter_id']),
                'updated_at': row['updated_at'],
            }
            for row in rows
        ]

    def save_progress(
        self,
        username: str,
        chapter_id: int,
        book_slug: str,
        completed: bool = True,
        completed_at: str | None = None,
    ) -> bool:
        """Saves chapter progress and records/refreshes book enrollment activity."""
        if not username:
            return False
        uname = username.strip()
        completed_val = 1 if completed else 0
        try:
            if self.db_service.is_postgres():
                cursor = self.db_service.execute("""
                    INSERT INTO chapter_progress (username, book_slug, chapter_id, completed, updated_at)
                    VALUES (?, ?, ?, ?, COALESCE(?, CURRENT_TIMESTAMP))
                    ON CONFLICT (username, book_slug, chapter_id)
                    DO UPDATE SET
                        completed = EXCLUDED.completed,
                        updated_at = GREATEST(chapter_progress.updated_at, EXCLUDED.updated_at)
                """, (uname, book_slug, chapter_id, completed_val, completed_at))
            else:
                cursor = self.db_service.execute("""
                    INSERT INTO chapter_progress (username, book_slug, chapter_id, completed, updated_at)
                    VALUES (?, ?, ?, ?, COALESCE(?, CURRENT_TIMESTAMP))
                    ON CONFLICT (username, book_slug, chapter_id)
                    DO UPDATE SET
                        completed = ?,
                        updated_at = MAX(
                            chapter_progress.updated_at,
                            COALESCE(?, CURRENT_TIMESTAMP)
                        )
                """, (
                    uname,
                    book_slug,
                    chapter_id,
                    completed_val,
                    completed_at,
                    completed_val,
                    completed_at,
                ))
            cursor.close()

            # Ensure enrollment exists and updates recency timestamp + last_chapter_id
            if self.db_service.is_postgres():
                cur_enr = self.db_service.execute("""
                    INSERT INTO book_enrollments (username, book_slug, last_chapter_id, last_read_at)
                    VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                    ON CONFLICT (username, book_slug)
                    DO UPDATE SET last_chapter_id = EXCLUDED.last_chapter_id, last_read_at = CURRENT_TIMESTAMP
                """, (uname, book_slug, chapter_id))
            else:
                cur_enr = self.db_service.execute("""
                    INSERT INTO book_enrollments (username, book_slug, last_chapter_id, last_read_at)
                    VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                    ON CONFLICT (username, book_slug)
                    DO UPDATE SET last_chapter_id = ?, last_read_at = CURRENT_TIMESTAMP
                """, (uname, book_slug, chapter_id, chapter_id))
            cur_enr.close()

            self.db_service.commit()
            return True
        except Exception:
            self.db_service.rollback()
            return False
