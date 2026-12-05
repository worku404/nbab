from __future__ import annotations

import json
import re
from typing import Any, Optional

from app.services.markdown_renderer import render_markdown


WORDS_PER_MINUTE = 200
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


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


def _compute_word_stats(markdown_text: str) -> tuple[int, int]:
    words = re.findall(r"\b\w+\b", markdown_text or "")
    wc = len(words)
    secs = int((wc / WORDS_PER_MINUTE) * 60)
    return wc, secs


class DatabaseBookRepository:
    """Persistence repository for user-uploaded books and chapters in Neon/SQLite."""

    def __init__(self, db_service: Any):
        if db_service is None:
            raise ValueError("db_service is required for DatabaseBookRepository.")
        self.db_service = db_service

    @staticmethod
    def _validate_slug(slug: str) -> str:
        if not slug or not slug.strip():
            raise BookRepositoryError("slug is required.", code="INVALID_SLUG")
        clean = slug.strip().lower()
        if len(clean) > 120 or not SLUG_RE.match(clean):
            raise BookRepositoryError(
                f"Invalid book slug '{slug}'. Use lowercase alphanumeric words separated by hyphens.",
                code="INVALID_SLUG",
            )
        return clean

    @staticmethod
    def _row_to_book_dict(row: Any) -> dict[str, Any]:
        languages = json.loads(row["languages_json"] or '["am"]')
        lang = languages[0] if languages else "am"
        total_chapters = int(row["chapter_count"])
        total_words = int(row["word_count"])
        total_secs = int(row["total_seconds"])
        slug = row["slug"]
        cover_key = row["cover_key"]

        return {
            "slug": slug,
            "source": "database",
            "owner_username": row["owner_username"],
            "title_en": row["title_en"],
            "title_am": row["title_am"],
            "author_en": row["author_en"],
            "author_am": row["author_am"],
            "description_en": row["description_en"],
            "description_am": row["description_am"],
            "cover_key": cover_key,
            "cover_static": f"/books/{slug}/cover" if cover_key else None,
            "format": "markdown",
            "has_audio": False,
            "languages": languages,
            "chapter_label_en": row["chapter_label_en"],
            "chapter_label_am": row["chapter_label_am"],
            "status": row["status"],
            "rejection_reason": row["rejection_reason"],
            "stats": {
                lang: {
                    "chapter_count": total_chapters,
                    "total_chapters": total_chapters,
                    "word_count": total_words,
                    "total_seconds": total_secs,
                }
            },
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def create_book(
        self,
        slug: str,
        owner_username: str,
        title_en: str,
        title_am: str,
        author_en: str = "",
        author_am: str = "",
        description_en: str = "",
        description_am: str = "",
        cover_key: Optional[str] = None,
        languages: Optional[list[str]] = None,
        chapter_label_en: str = "Chapter",
        chapter_label_am: str = "ምዕራፍ",
        status: str = BookStatus.DRAFT,
    ) -> dict[str, Any]:
        clean_slug = self._validate_slug(slug)
        if not owner_username or not owner_username.strip():
            raise BookRepositoryError("owner_username is required.", code="INVALID_OWNER")
        if not title_en or not title_am:
            raise BookRepositoryError("Both title_en and title_am are required.", code="INVALID_TITLE")
        if status not in BookStatus.ALL:
            raise BookRepositoryError(f"Invalid book status '{status}'.", code="INVALID_STATUS")
        if not languages:
            raise BookRepositoryError("languages list cannot be empty.", code="INVALID_LANGUAGES")

        langs_json = json.dumps(languages)
        try:
            cur = self.db_service.execute(
                """
                INSERT INTO books (
                    slug, owner_username, title_en, title_am, author_en, author_am,
                    description_en, description_am, cover_key, languages_json,
                    chapter_label_en, chapter_label_am, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    clean_slug,
                    owner_username.strip(),
                    title_en.strip(),
                    title_am.strip(),
                    author_en.strip(),
                    author_am.strip(),
                    description_en.strip(),
                    description_am.strip(),
                    cover_key,
                    langs_json,
                    chapter_label_en.strip(),
                    chapter_label_am.strip(),
                    status,
                ),
            )
            cur.close()
            self.db_service.commit()
        except Exception as exc:
            self.db_service.rollback()
            raise BookRepositoryError(f"Failed to create book '{clean_slug}': {exc}") from exc

        created = self.get_book(clean_slug)
        assert created is not None
        return created

    def get_book(self, slug: str) -> Optional[dict[str, Any]]:
        if not slug or not slug.strip():
            return None
        cur = self.db_service.execute("SELECT * FROM books WHERE slug = ?", (slug.strip(),))
        row = cur.fetchone()
        cur.close()
        return self._row_to_book_dict(row) if row else None

    def list_books(
        self, viewer_username: Optional[str] = None, is_admin: bool = False
    ) -> list[dict[str, Any]]:
        if is_admin:
            cur = self.db_service.execute("SELECT * FROM books ORDER BY created_at DESC")
        elif viewer_username:
            cur = self.db_service.execute(
                "SELECT * FROM books WHERE status = ? OR owner_username = ? ORDER BY created_at DESC",
                (BookStatus.PUBLIC, viewer_username.strip()),
            )
        else:
            cur = self.db_service.execute(
                "SELECT * FROM books WHERE status = ? ORDER BY created_at DESC",
                (BookStatus.PUBLIC,),
            )
        rows = cur.fetchall()
        cur.close()
        return [self._row_to_book_dict(row) for row in rows]

    def list_pending_books(self) -> list[dict[str, Any]]:
        cur = self.db_service.execute(
            "SELECT * FROM books WHERE status = ? ORDER BY updated_at ASC",
            (BookStatus.PENDING_APPROVAL,),
        )
        rows = cur.fetchall()
        cur.close()
        return [self._row_to_book_dict(row) for row in rows]

    def _insert_chapter_rows(
        self,
        book_slug: str,
        book_default_lang: str,
        chapters: list[dict[str, Any]],
        replace_existing: bool = False,
    ) -> None:
        seen_ids: set[int] = set()
        for ch in chapters:
            cid = int(ch["id"])
            if cid in seen_ids:
                raise BookRepositoryError(f"Duplicate chapter id {cid}.", code="DUPLICATE_CHAPTER")
            seen_ids.add(cid)

            lang = ch.get("language") or book_default_lang
            title = (ch.get("title") or "").strip()
            if not title:
                raise BookRepositoryError(f"Chapter {cid} missing title.", code="INVALID_CHAPTER")
            body_md = ch.get("body_markdown")
            if body_md is None or not str(body_md).strip():
                raise BookRepositoryError(f"Chapter {cid} missing body_markdown.", code="INVALID_CHAPTER")

            body_html = str(render_markdown(body_md))
            wc, secs = _compute_word_stats(body_md)
            review_note = str(ch.get("review_note") or "")

            conflict_clause = """
                ON CONFLICT (book_slug, chapter_id) DO UPDATE SET
                    language = excluded.language,
                    title = excluded.title,
                    body_markdown = excluded.body_markdown,
                    body_html = excluded.body_html,
                    word_count = excluded.word_count,
                    reading_seconds = excluded.reading_seconds,
                    review_note = CASE
                        WHEN excluded.review_note <> '' THEN excluded.review_note
                        ELSE book_chapters.review_note
                    END,
                    updated_at = CURRENT_TIMESTAMP
            """ if replace_existing else ""
            ins = self.db_service.execute(
                f"""
                INSERT INTO book_chapters (
                    book_slug, chapter_id, language, title, body_markdown,
                    body_html, word_count, reading_seconds, review_note
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                {conflict_clause}
                """,
                (book_slug, cid, lang, title, body_md, body_html, wc, secs, review_note),
            )
            ins.close()

    def upsert_chapters(self, book_slug: str, chapters: list[dict[str, Any]]) -> dict[str, Any]:
        book = self.get_book(book_slug)
        if not book:
            raise BookNotFoundError(f"Book '{book_slug}' not found.")
        if not chapters:
            raise BookRepositoryError("chapters list cannot be empty.", code="EMPTY_CHAPTERS")

        try:
            del_cur = self.db_service.execute(
                "DELETE FROM book_chapters WHERE book_slug = ?", (book_slug,)
            )
            del_cur.close()
            self._insert_chapter_rows(book_slug, book["languages"][0], chapters)
            self._recalculate_totals(book_slug)
            self.db_service.commit()
        except BookRepositoryError:
            self.db_service.rollback()
            raise
        except Exception as exc:
            self.db_service.rollback()
            raise BookRepositoryError(f"Failed saving chapters for '{book_slug}': {exc}") from exc

        updated = self.get_book(book_slug)
        assert updated is not None
        return updated

    def append_chapters(self, book_slug: str, chapters: list[dict[str, Any]]) -> dict[str, Any]:
        """Append completed chapters incrementally without removing previously saved chapters."""
        book = self.get_book(book_slug)
        if not book:
            raise BookNotFoundError(f"Book '{book_slug}' not found.")
        if not chapters:
            return book

        try:
            self._insert_chapter_rows(book_slug, book["languages"][0], chapters)
            self._recalculate_totals(book_slug)
            self.db_service.commit()
        except BookRepositoryError:
            self.db_service.rollback()
            raise
        except Exception as exc:
            self.db_service.rollback()
            raise BookRepositoryError(f"Failed appending chapters for '{book_slug}': {exc}") from exc

        updated = self.get_book(book_slug)
        assert updated is not None
        return updated

    def upsert_appended_chapters(
        self, book_slug: str, chapters: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Write a chunk's closed chapters idempotently for worker retry safety."""
        book = self.get_book(book_slug)
        if not book:
            raise BookNotFoundError(f"Book '{book_slug}' not found.")
        if not chapters:
            return book

        try:
            self._insert_chapter_rows(
                book_slug, book["languages"][0], chapters, replace_existing=True
            )
            self._recalculate_totals(book_slug)
            self.db_service.commit()
        except BookRepositoryError:
            self.db_service.rollback()
            raise
        except Exception as exc:
            self.db_service.rollback()
            raise BookRepositoryError(
                f"Failed idempotently appending chapters for '{book_slug}': {exc}"
            ) from exc

        updated = self.get_book(book_slug)
        assert updated is not None
        return updated

    def delete_chapters_from(self, book_slug: str, first_chapter_id: int) -> None:
        """Remove chapters at and after a checkpoint boundary before replaying a chunk."""
        if first_chapter_id <= 0:
            raise BookRepositoryError("first_chapter_id must be positive.", code="INVALID_CHAPTER")
        try:
            cur = self.db_service.execute(
                "DELETE FROM book_chapters WHERE book_slug = ? AND chapter_id >= ?",
                (book_slug, first_chapter_id),
            )
            cur.close()
            self._recalculate_totals(book_slug)
            self.db_service.commit()
        except Exception as exc:
            self.db_service.rollback()
            raise BookRepositoryError(
                f"Failed clearing uncheckpointed chapters for '{book_slug}': {exc}"
            ) from exc

    def clear_chapters(self, book_slug: str) -> None:
        """Reset a legacy failed draft before restarting without a checkpoint."""
        try:
            cur = self.db_service.execute(
                "DELETE FROM book_chapters WHERE book_slug = ?", (book_slug,)
            )
            cur.close()
            self._recalculate_totals(book_slug)
            self.db_service.commit()
        except Exception as exc:
            self.db_service.rollback()
            raise BookRepositoryError(
                f"Failed clearing chapters for '{book_slug}': {exc}"
            ) from exc

    def _recalculate_totals(self, book_slug: str) -> None:
        cur = self.db_service.execute(
            """
            SELECT
                COUNT(*) AS cnt,
                COALESCE(SUM(word_count), 0) AS words,
                COALESCE(SUM(reading_seconds), 0) AS secs
            FROM book_chapters
            WHERE book_slug = ?
            """,
            (book_slug,),
        )
        agg = cur.fetchone()
        cur.close()
        cnt = int(agg["cnt"]) if agg else 0
        words = int(agg["words"]) if agg else 0
        secs = int(agg["secs"]) if agg else 0

        upd = self.db_service.execute(
            """
            UPDATE books
            SET chapter_count = ?, word_count = ?, total_seconds = ?, updated_at = CURRENT_TIMESTAMP
            WHERE slug = ?
            """,
            (cnt, words, secs, book_slug),
        )
        upd.close()

    def get_chapters_sidebar(self, book_slug: str) -> list[dict[str, Any]]:
        book = self.get_book(book_slug)
        if not book:
            return []
        cur = self.db_service.execute(
            "SELECT chapter_id, language, title, review_note FROM book_chapters WHERE book_slug = ? ORDER BY chapter_id ASC",
            (book_slug,),
        )
        rows = cur.fetchall()
        cur.close()

        label_am = book.get("chapter_label_am", "ምዕራፍ")
        label_en = book.get("chapter_label_en", "Chapter")
        items: list[dict[str, Any]] = []
        for row in rows:
            cid = int(row["chapter_id"])
            lang = row["language"]
            title = row["title"]
            items.append({
                "id": cid,
                "language": lang,
                "label": f"{label_am} {cid}",
                "label_en": f"{label_en} {cid}",
                "title": title if lang == "am" else "",
                "title_en": title if lang == "en" else "",
                "needs_review": bool(row["review_note"]),
            })
        return items

    def get_chapter(self, book_slug: str, chapter_id: int) -> Optional[dict[str, Any]]:
        cur = self.db_service.execute(
            "SELECT * FROM book_chapters WHERE book_slug = ? AND chapter_id = ?",
            (book_slug, chapter_id),
        )
        row = cur.fetchone()
        cur.close()
        if not row:
            return None
        return {
            "id": int(row["chapter_id"]),
            "book_slug": row["book_slug"],
            "language": row["language"],
            "title": row["title"],
            "body": row["body_markdown"],
            "body_html": row["body_html"],
            "word_count": int(row["word_count"]),
            "reading_seconds": int(row["reading_seconds"]),
            "review_note": row["review_note"] or "",
        }

    def update_book_metadata(
        self,
        book_slug: str,
        actor_username: str,
        is_admin: bool = False,
        **fields: Any,
    ) -> dict[str, Any]:
        book = self.get_book(book_slug)
        if not book:
            raise BookNotFoundError(f"Book '{book_slug}' not found.")
        if not BookAccessPolicy.can_edit(book, actor_username, is_admin=is_admin):
            raise BookAccessError("You do not have permission to edit this book.")

        allowed = {"title_en", "title_am", "author_en", "author_am", "description_en", "description_am", "cover_key"}
        updates = {k: v for k, v in fields.items() if k in allowed and v is not None}
        if not updates:
            return book

        assignments = ", ".join(f"{col} = ?" for col in updates.keys())
        params = list(updates.values()) + [book_slug]
        try:
            cur = self.db_service.execute(
                f"UPDATE books SET {assignments}, updated_at = CURRENT_TIMESTAMP WHERE slug = ?",
                tuple(params),
            )
            cur.close()
            self.db_service.commit()
        except Exception as exc:
            self.db_service.rollback()
            raise BookRepositoryError(f"Failed updating book '{book_slug}': {exc}") from exc

        updated = self.get_book(book_slug)
        assert updated is not None
        return updated

    def update_chapter(
        self,
        book_slug: str,
        chapter_id: int,
        actor_username: str,
        title: str,
        body_markdown: str,
        is_admin: bool = False,
    ) -> dict[str, Any]:
        book = self.get_book(book_slug)
        if not book:
            raise BookNotFoundError(f"Book '{book_slug}' not found.")
        if not BookAccessPolicy.can_edit(book, actor_username, is_admin=is_admin):
            raise BookAccessError("You do not have permission to edit this book.")
        if not title or not title.strip():
            raise BookRepositoryError("Chapter title cannot be empty.", code="INVALID_CHAPTER")
        if body_markdown is None or not body_markdown.strip():
            raise BookRepositoryError("Chapter content cannot be empty.", code="INVALID_CHAPTER")

        body_html = str(render_markdown(body_markdown))
        wc, secs = _compute_word_stats(body_markdown)

        try:
            cur = self.db_service.execute(
                """
                UPDATE book_chapters
                SET title = ?, body_markdown = ?, body_html = ?, word_count = ?,
                    reading_seconds = ?, updated_at = CURRENT_TIMESTAMP
                WHERE book_slug = ? AND chapter_id = ?
                """,
                (title.strip(), body_markdown, body_html, wc, secs, book_slug, chapter_id),
            )
            if cur.rowcount == 0:
                cur.close()
                raise BookNotFoundError(f"Chapter {chapter_id} in '{book_slug}' not found.")
            cur.close()
            self._recalculate_totals(book_slug)
            self.db_service.commit()
        except BookRepositoryError:
            self.db_service.rollback()
            raise
        except Exception as exc:
            self.db_service.rollback()
            raise BookRepositoryError(f"Failed updating chapter {chapter_id}: {exc}") from exc

        updated = self.get_chapter(book_slug, chapter_id)
        assert updated is not None
        return updated

    def update_chapter_title(
        self,
        book_slug: str,
        chapter_id: int,
        actor_username: str,
        title: str,
        is_admin: bool = False,
    ) -> dict[str, Any]:
        book = self.get_book(book_slug)
        if not book:
            raise BookNotFoundError(f"Book '{book_slug}' not found.")
        if not BookAccessPolicy.can_edit(book, actor_username, is_admin=is_admin):
            raise BookAccessError("You do not have permission to edit this book.")
        clean_title = str(title or '').strip()
        if not clean_title:
            raise BookRepositoryError("Chapter title cannot be empty.", code="INVALID_CHAPTER")
        try:
            cur = self.db_service.execute(
                "UPDATE book_chapters SET title = ?, updated_at = CURRENT_TIMESTAMP WHERE book_slug = ? AND chapter_id = ?",
                (clean_title, book_slug, chapter_id),
            )
            if cur.rowcount == 0:
                cur.close()
                raise BookNotFoundError(f"Chapter {chapter_id} in '{book_slug}' not found.")
            cur.close()
            self.db_service.commit()
        except BookRepositoryError:
            self.db_service.rollback()
            raise
        except Exception as exc:
            self.db_service.rollback()
            raise BookRepositoryError(f"Failed updating chapter {chapter_id} title: {exc}") from exc
        updated = self.get_chapter(book_slug, chapter_id)
        assert updated is not None
        return updated

    def delete_chapter(
        self, book_slug: str, chapter_id: int, actor_username: str, is_admin: bool = False
    ) -> None:
        book = self.get_book(book_slug)
        if not book:
            raise BookNotFoundError(f"Book '{book_slug}' not found.")
        if not BookAccessPolicy.can_edit(book, actor_username, is_admin=is_admin):
            raise BookAccessError("You do not have permission to edit this book.")

        try:
            cur = self.db_service.execute(
                "DELETE FROM book_chapters WHERE book_slug = ? AND chapter_id = ?",
                (book_slug, chapter_id),
            )
            deleted = cur.rowcount > 0
            cur.close()
            if not deleted:
                raise BookNotFoundError(f"Chapter {chapter_id} in '{book_slug}' not found.")
            self._recalculate_totals(book_slug)
            self.db_service.commit()
        except BookRepositoryError:
            self.db_service.rollback()
            raise
        except Exception as exc:
            self.db_service.rollback()
            raise BookRepositoryError(f"Failed deleting chapter {chapter_id}: {exc}") from exc

    def request_public_review(
        self, book_slug: str, actor_username: str, is_admin: bool = False
    ) -> dict[str, Any]:
        book = self.get_book(book_slug)
        if not book:
            raise BookNotFoundError(f"Book '{book_slug}' not found.")
        if not BookAccessPolicy.can_edit(book, actor_username, is_admin=is_admin):
            raise BookAccessError("You do not have permission to submit this book.")
        if book["status"] == BookStatus.PUBLIC:
            return book

        try:
            cur = self.db_service.execute(
                """
                UPDATE books
                SET status = ?, rejection_reason = NULL, updated_at = CURRENT_TIMESTAMP
                WHERE slug = ?
                """,
                (BookStatus.PENDING_APPROVAL, book_slug),
            )
            cur.close()
            self.db_service.commit()
        except Exception as exc:
            self.db_service.rollback()
            raise BookRepositoryError(f"Failed submitting '{book_slug}' for review: {exc}") from exc

        updated = self.get_book(book_slug)
        assert updated is not None
        return updated

    def moderate_book(
        self,
        book_slug: str,
        approve: bool,
        is_admin: bool,
        reason: Optional[str] = None,
    ) -> dict[str, Any]:
        if not is_admin:
            raise BookAccessError("Admin privileges required to moderate books.")
        book = self.get_book(book_slug)
        if not book:
            raise BookNotFoundError(f"Book '{book_slug}' not found.")

        new_status = BookStatus.PUBLIC if approve else BookStatus.REJECTED
        clean_reason = None if approve else (reason.strip() if reason else None)

        try:
            cur = self.db_service.execute(
                """
                UPDATE books
                SET status = ?, rejection_reason = ?, updated_at = CURRENT_TIMESTAMP
                WHERE slug = ?
                """,
                (new_status, clean_reason, book_slug),
            )
            cur.close()
            self.db_service.commit()
        except Exception as exc:
            self.db_service.rollback()
            raise BookRepositoryError(f"Failed moderating '{book_slug}': {exc}") from exc

        updated = self.get_book(book_slug)
        assert updated is not None
        return updated

    def delete_book(
        self, book_slug: str, actor_username: str, is_admin: bool = False
    ) -> None:
        book = self.get_book(book_slug)
        if not book:
            raise BookNotFoundError(f"Book '{book_slug}' not found.")
        if not BookAccessPolicy.can_edit(book, actor_username, is_admin=is_admin):
            raise BookAccessError("You do not have permission to delete this book.")

        try:
            job_cur = self.db_service.execute(
                """
                UPDATE pdf_jobs
                SET book_slug = NULL, stage_message = 'Book deleted', updated_at = CURRENT_TIMESTAMP
                WHERE book_slug = ?
                """,
                (book_slug,),
            )
            job_cur.close()
            cur = self.db_service.execute("DELETE FROM books WHERE slug = ?", (book_slug,))
            cur.close()
            self.db_service.commit()
        except Exception as exc:
            self.db_service.rollback()
            raise BookRepositoryError(f"Failed deleting '{book_slug}': {exc}") from exc
