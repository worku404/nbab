from __future__ import annotations

import json
import re
from typing import Any, Optional

from app.services.book_access import (
    BookAccessError,
    BookAccessPolicy,
    BookNotFoundError,
    BookRepositoryError,
    BookStatus,
)
from app.services.markdown_renderer import render_markdown
from app.services.pdf_jobs import JobStatus


WORDS_PER_MINUTE = 200
CHARS_PER_MINUTE = 1000.0
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_IMAGE_TAG_RE = re.compile(r"!\[[^\]]*\]\([^)]+\)")
_MD_SYNTAX_RE = re.compile(r"[#>*`_\-\[\]()|]")


def _normalize_lang(lang: Optional[str], default: str = "am") -> str:
    """Normalize ISO-639-1/2 and locale tags (e.g. 'amh' -> 'am', 'en-US' -> 'en')."""
    raw = (lang or "").strip().lower().replace("_", "-").split("-")[0]
    if not raw:
        return default
    return {
        "amh": "am",
        "amharic": "am",
        "eng": "en",
        "english": "en",
    }.get(raw, raw)


def _compute_word_stats(markdown_text: str) -> tuple[int, int]:
    """Compute prose word count and bilingual reading seconds (Latin + Ethiopic friendly)."""
    plain = _HTML_COMMENT_RE.sub(" ", markdown_text or "")
    plain = _IMAGE_TAG_RE.sub(" ", plain)
    plain = _MD_SYNTAX_RE.sub(" ", plain)
    words = re.findall(r"\b\w+\b", plain)
    wc = len(words)
    chars = len(re.sub(r"\s+", "", plain))
    if chars == 0:
        return 0, 0
    by_words = round((wc / WORDS_PER_MINUTE) * 60)
    by_chars = round((chars / CHARS_PER_MINUTE) * 60)
    secs = max(30, max(by_words, by_chars))
    return wc, secs


class DatabaseBookRepository:
    """Persistence repository for user-uploaded books and chapters in Neon/SQLite."""

    def __init__(self, db_service: Any):
        if db_service is None:
            raise ValueError("db_service is required for DatabaseBookRepository.")
        self.db_service = db_service

    @staticmethod
    def _clean_slug(slug: Optional[str]) -> str:
        return (slug or "").strip().lower()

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

    def _row_to_book_dict(self, row: Any) -> dict[str, Any]:
        raw_languages = json.loads(row["languages_json"] or '["am"]')
        languages = [_normalize_lang(code) for code in raw_languages if str(code).strip()] or ["am"]
        slug = row["slug"]
        cover_key = row["cover_key"]
        stats = self._get_language_stats(slug)
        if not stats:
            lang = languages[0]
            stats[lang] = {
                "chapter_count": int(row["chapter_count"]),
                "total_chapters": int(row["chapter_count"]),
                "word_count": int(row["word_count"]),
                "total_seconds": int(row["total_seconds"]),
            }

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
            "asset_storage_slug": row["asset_storage_slug"],
            "cover_static": f"/books/{slug}/cover" if cover_key else None,
            "format": "markdown",
            "languages": languages,
            "chapter_label_en": row["chapter_label_en"],
            "chapter_label_am": row["chapter_label_am"],
            "status": row["status"],
            "rejection_reason": row["rejection_reason"],
            "stats": stats,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def _get_language_stats(self, book_slug: str) -> dict[str, dict[str, int]]:
        cur = self.db_service.execute(
            """
            SELECT language, COUNT(DISTINCT chapter_id) AS chapter_count,
                   COALESCE(SUM(word_count), 0) AS word_count,
                   COALESCE(SUM(reading_seconds), 0) AS total_seconds
            FROM book_chapters
            WHERE book_slug = ?
            GROUP BY language
            """,
            (self._clean_slug(book_slug),),
        )
        rows = cur.fetchall()
        cur.close()
        return {
            _normalize_lang(row["language"]): {
                "chapter_count": int(row["chapter_count"]),
                "total_chapters": int(row["chapter_count"]),
                "word_count": int(row["word_count"]),
                "total_seconds": int(row["total_seconds"]),
            }
            for row in rows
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
        if not title_en or not title_en.strip() or not title_am or not title_am.strip():
            raise BookRepositoryError("Both title_en and title_am are required.", code="INVALID_TITLE")
        if status not in BookStatus.ALL:
            raise BookRepositoryError(f"Invalid book status '{status}'.", code="INVALID_STATUS")
        if not languages:
            raise BookRepositoryError("languages list cannot be empty.", code="INVALID_LANGUAGES")

        norm_languages: list[str] = []
        for lang in languages:
            code = _normalize_lang(lang, default="")
            if code and code not in norm_languages:
                norm_languages.append(code)
        if not norm_languages:
            raise BookRepositoryError("languages list cannot be empty.", code="INVALID_LANGUAGES")

        langs_json = json.dumps(norm_languages)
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
                    chapter_label_en.strip() or "Chapter",
                    chapter_label_am.strip() or "ምዕራፍ",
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
        clean = self._clean_slug(slug)
        if not clean:
            return None
        cur = self.db_service.execute("SELECT * FROM books WHERE slug = ?", (clean,))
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
        clean_slug = self._clean_slug(book_slug)
        default_lang = _normalize_lang(book_default_lang)
        seen_chapters: set[tuple[int, str]] = set()
        for ch in chapters:
            cid = int(ch["id"])
            lang = _normalize_lang(ch.get("language"), default=default_lang)
            identity = (cid, lang)
            if identity in seen_chapters:
                raise BookRepositoryError(
                    f"Duplicate chapter id {cid} for language '{lang}'.",
                    code="DUPLICATE_CHAPTER",
                )
            seen_chapters.add(identity)

            title = (ch.get("title") or "").strip()
            if not title:
                raise BookRepositoryError(f"Chapter {cid} missing title.", code="INVALID_CHAPTER")
            body_md = ch.get("body_markdown")
            if body_md is None or not str(body_md).strip():
                raise BookRepositoryError(f"Chapter {cid} missing body_markdown.", code="INVALID_CHAPTER")

            body_html = str(render_markdown(body_md))
            wc, secs = _compute_word_stats(body_md)
            review_note = str(ch.get("review_note") or "").strip()

            conflict_clause = (
                """
                ON CONFLICT (book_slug, chapter_id, language) DO UPDATE SET
                    title = excluded.title,
                    body_markdown = excluded.body_markdown,
                    body_html = excluded.body_html,
                    word_count = excluded.word_count,
                    reading_seconds = excluded.reading_seconds,
                    review_note = excluded.review_note,
                    updated_at = CURRENT_TIMESTAMP
                """
                if replace_existing
                else ""
            )
            ins = self.db_service.execute(
                f"""
                INSERT INTO book_chapters (
                    book_slug, chapter_id, language, title, body_markdown,
                    body_html, word_count, reading_seconds, review_note
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                {conflict_clause}
                """,
                (clean_slug, cid, lang, title, body_md, body_html, wc, secs, review_note),
            )
            ins.close()

    def upsert_chapters(self, book_slug: str, chapters: list[dict[str, Any]]) -> dict[str, Any]:
        clean_slug = self._clean_slug(book_slug)
        book = self.get_book(clean_slug)
        if not book:
            raise BookNotFoundError(f"Book '{book_slug}' not found.")
        if not chapters:
            raise BookRepositoryError("chapters list cannot be empty.", code="EMPTY_CHAPTERS")

        try:
            del_cur = self.db_service.execute(
                "DELETE FROM book_chapters WHERE book_slug = ?", (clean_slug,)
            )
            del_cur.close()
            self._insert_chapter_rows(clean_slug, book["languages"][0], chapters)
            self._recalculate_totals(clean_slug)
            self.db_service.commit()
        except BookRepositoryError:
            self.db_service.rollback()
            raise
        except Exception as exc:
            self.db_service.rollback()
            raise BookRepositoryError(f"Failed saving chapters for '{clean_slug}': {exc}") from exc

        updated = self.get_book(clean_slug)
        assert updated is not None
        return updated

    def append_chapters(self, book_slug: str, chapters: list[dict[str, Any]]) -> dict[str, Any]:
        """Append completed chapters incrementally without removing previously saved chapters."""
        clean_slug = self._clean_slug(book_slug)
        book = self.get_book(clean_slug)
        if not book:
            raise BookNotFoundError(f"Book '{book_slug}' not found.")
        if not chapters:
            return book

        try:
            self._insert_chapter_rows(clean_slug, book["languages"][0], chapters)
            self._recalculate_totals(clean_slug)
            self.db_service.commit()
        except BookRepositoryError:
            self.db_service.rollback()
            raise
        except Exception as exc:
            self.db_service.rollback()
            raise BookRepositoryError(f"Failed appending chapters for '{clean_slug}': {exc}") from exc

        updated = self.get_book(clean_slug)
        assert updated is not None
        return updated

    def upsert_appended_chapters(
        self, book_slug: str, chapters: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Write a chunk's closed chapters idempotently for worker retry safety."""
        clean_slug = self._clean_slug(book_slug)
        book = self.get_book(clean_slug)
        if not book:
            raise BookNotFoundError(f"Book '{book_slug}' not found.")
        if not chapters:
            return book

        try:
            self._insert_chapter_rows(
                clean_slug, book["languages"][0], chapters, replace_existing=True
            )
            self._recalculate_totals(clean_slug)
            self.db_service.commit()
        except BookRepositoryError:
            self.db_service.rollback()
            raise
        except Exception as exc:
            self.db_service.rollback()
            raise BookRepositoryError(
                f"Failed idempotently appending chapters for '{clean_slug}': {exc}"
            ) from exc

        updated = self.get_book(clean_slug)
        assert updated is not None
        return updated

    def delete_chapters_from(self, book_slug: str, first_chapter_id: int) -> None:
        """Remove chapters at and after a checkpoint boundary before replaying a chunk."""
        clean_slug = self._clean_slug(book_slug)
        if first_chapter_id <= 0:
            raise BookRepositoryError("first_chapter_id must be positive.", code="INVALID_CHAPTER")
        try:
            cur = self.db_service.execute(
                "DELETE FROM book_chapters WHERE book_slug = ? AND chapter_id >= ?",
                (clean_slug, first_chapter_id),
            )
            cur.close()
            self._recalculate_totals(clean_slug)
            self.db_service.commit()
        except Exception as exc:
            self.db_service.rollback()
            raise BookRepositoryError(
                f"Failed clearing uncheckpointed chapters for '{clean_slug}': {exc}"
            ) from exc

    def clear_chapters(self, book_slug: str) -> None:
        """Reset a legacy failed draft before restarting without a checkpoint."""
        clean_slug = self._clean_slug(book_slug)
        try:
            cur = self.db_service.execute(
                "DELETE FROM book_chapters WHERE book_slug = ?", (clean_slug,)
            )
            cur.close()
            self._recalculate_totals(clean_slug)
            self.db_service.commit()
        except Exception as exc:
            self.db_service.rollback()
            raise BookRepositoryError(
                f"Failed clearing chapters for '{clean_slug}': {exc}"
            ) from exc

    def _recalculate_totals(self, book_slug: str) -> None:
        clean_slug = self._clean_slug(book_slug)
        book_cur = self.db_service.execute(
            "SELECT languages_json FROM books WHERE slug = ?", (clean_slug,)
        )
        book_row = book_cur.fetchone()
        book_cur.close()
        languages = json.loads(book_row["languages_json"] or '["am"]') if book_row else ["am"]
        primary_lang = _normalize_lang(languages[0] if languages else "am")

        cur = self.db_service.execute(
            """
            SELECT
                COUNT(DISTINCT chapter_id) AS cnt,
                COALESCE(SUM(CASE WHEN language = ? THEN word_count ELSE 0 END), 0) AS words,
                COALESCE(SUM(CASE WHEN language = ? THEN reading_seconds ELSE 0 END), 0) AS secs
            FROM book_chapters
            WHERE book_slug = ?
            """,
            (primary_lang, primary_lang, clean_slug),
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
            (cnt, words, secs, clean_slug),
        )
        upd.close()

    def get_chapters_sidebar(self, book_slug: str) -> list[dict[str, Any]]:
        clean_slug = self._clean_slug(book_slug)
        book = self.get_book(clean_slug)
        if not book:
            return []
        cur = self.db_service.execute(
            """
            SELECT chapter_id, language, title, review_note
            FROM book_chapters
            WHERE book_slug = ?
            ORDER BY chapter_id ASC, language ASC
            """,
            (clean_slug,),
        )
        rows = cur.fetchall()
        cur.close()

        label_am = book.get("chapter_label_am", "ምዕራፍ")
        label_en = book.get("chapter_label_en", "Chapter")
        items_by_id: dict[int, dict[str, Any]] = {}
        for row in rows:
            cid = int(row["chapter_id"])
            lang = _normalize_lang(row["language"])
            item = items_by_id.setdefault(cid, {
                "id": cid,
                "language": lang,
                "languages": [],
                "label": f"{label_am} {cid}",
                "label_en": f"{label_en} {cid}",
                "title": "",
                "title_en": "",
                "needs_review": False,
            })
            if lang not in item["languages"]:
                item["languages"].append(lang)
            if lang == "am":
                item["title"] = row["title"]
            elif lang == "en":
                item["title_en"] = row["title"]
            item["needs_review"] = item["needs_review"] or bool((row["review_note"] or "").strip())
        return list(items_by_id.values())

    def get_chapter(
        self, book_slug: str, chapter_id: int, language: Optional[str] = None
    ) -> Optional[dict[str, Any]]:
        clean_slug = self._clean_slug(book_slug)
        book = self.get_book(clean_slug)
        if not book:
            return None
        lang = _normalize_lang(language, default=book["languages"][0])
        cur = self.db_service.execute(
            "SELECT * FROM book_chapters WHERE book_slug = ? AND chapter_id = ? AND language = ?",
            (clean_slug, chapter_id, lang),
        )
        row = cur.fetchone()
        cur.close()
        if not row:
            return None
        return {
            "id": int(row["chapter_id"]),
            "book_slug": row["book_slug"],
            "language": _normalize_lang(row["language"]),
            "title": row["title"],
            "body": row["body_markdown"],
            "body_html": row["body_html"],
            "word_count": int(row["word_count"]),
            "reading_seconds": int(row["reading_seconds"]),
            "review_note": row["review_note"] or "",
        }

    def get_chapter_word_count(
        self, book_slug: str, chapter_id: int, language: Optional[str] = None
    ) -> Optional[int]:
        clean_slug = self._clean_slug(book_slug)
        lang = _normalize_lang(language)
        cur = self.db_service.execute(
            """
            SELECT word_count
            FROM book_chapters
            WHERE book_slug = ? AND chapter_id = ? AND language = ?
            """,
            (clean_slug, chapter_id, lang),
        )
        row = cur.fetchone()
        cur.close()
        return int(row["word_count"]) if row else None

    def update_book_metadata(
        self,
        book_slug: str,
        actor_username: str,
        is_admin: bool = False,
        **fields: Any,
    ) -> dict[str, Any]:
        clean_slug = self._clean_slug(book_slug)
        book = self.get_book(clean_slug)
        if not book:
            raise BookNotFoundError(f"Book '{book_slug}' not found.")
        if not BookAccessPolicy.can_edit(book, actor_username, is_admin=is_admin):
            raise BookAccessError("You do not have permission to edit this book.")

        allowed = {
            "title_en",
            "title_am",
            "author_en",
            "author_am",
            "description_en",
            "description_am",
            "cover_key",
        }
        updates: dict[str, Any] = {}
        for k, v in fields.items():
            if k not in allowed or v is None:
                continue
            val = v.strip() if isinstance(v, str) else v
            if k in ("title_en", "title_am") and not val:
                raise BookRepositoryError(f"{k} cannot be empty.", code="INVALID_TITLE")
            updates[k] = val

        if not updates:
            return book

        assignments = ", ".join(f"{col} = ?" for col in updates.keys())
        params = list(updates.values()) + [clean_slug]
        try:
            cur = self.db_service.execute(
                f"UPDATE books SET {assignments}, updated_at = CURRENT_TIMESTAMP WHERE slug = ?",
                tuple(params),
            )
            cur.close()
            self.db_service.commit()
        except Exception as exc:
            self.db_service.rollback()
            raise BookRepositoryError(f"Failed updating book '{clean_slug}': {exc}") from exc

        updated = self.get_book(clean_slug)
        assert updated is not None
        return updated

    def rename_book_slug(self, book_slug: str, new_slug: str) -> dict[str, Any]:
        clean_slug = self._clean_slug(book_slug)
        clean_new_slug = self._validate_slug(new_slug)
        book = self.get_book(clean_slug)
        if not book:
            raise BookNotFoundError(f"Book '{book_slug}' not found.")
        if clean_new_slug == clean_slug:
            return book
        if self.get_book(clean_new_slug):
            raise BookRepositoryError(
                f"The slug '{clean_new_slug}' is already in use.",
                code="DUPLICATE_SLUG",
            )
        active_statuses = tuple(JobStatus.ACTIVE)
        placeholders = ", ".join("?" for _ in active_statuses)
        cur = self.db_service.execute(
            f"""
            SELECT 1 FROM pdf_jobs
            WHERE book_slug = ? AND status IN ({placeholders})
            LIMIT 1
            """,
            (clean_slug, *active_statuses),
        )
        has_active_job = cur.fetchone() is not None
        cur.close()
        if has_active_job:
            raise BookRepositoryError(
                "The book cannot be renamed while a PDF job is active.",
                code="ACTIVE_PDF_JOB",
            )

        old_asset_slug = book.get("asset_storage_slug") or clean_slug
        try:
            cur = self.db_service.execute(
                """
                INSERT INTO books (
                    slug, owner_username, title_en, title_am, author_en, author_am,
                    description_en, description_am, cover_key, asset_storage_slug,
                    languages_json, chapter_label_en, chapter_label_am, status,
                    rejection_reason, chapter_count, word_count, total_seconds,
                    created_at, updated_at
                )
                SELECT ?, owner_username, title_en, title_am, author_en, author_am,
                       description_en, description_am, cover_key, ?, languages_json,
                       chapter_label_en, chapter_label_am, status, rejection_reason,
                       chapter_count, word_count, total_seconds, created_at, CURRENT_TIMESTAMP
                FROM books WHERE slug = ?
                """,
                (clean_new_slug, old_asset_slug, clean_slug),
            )
            cur.close()

            old_asset_prefix = f"/api/books/{clean_slug}/assets/"
            new_asset_prefix = f"/api/books/{clean_new_slug}/assets/"
            cur = self.db_service.execute(
                """
                UPDATE book_chapters
                SET book_slug = ?,
                    body_markdown = REPLACE(body_markdown, ?, ?),
                    body_html = REPLACE(body_html, ?, ?),
                    updated_at = CURRENT_TIMESTAMP
                WHERE book_slug = ?
                """,
                (
                    clean_new_slug,
                    old_asset_prefix,
                    new_asset_prefix,
                    old_asset_prefix,
                    new_asset_prefix,
                    clean_slug,
                ),
            )
            cur.close()

            for table, key_columns in (
                ("book_enrollments", ("username",)),
                ("user_book_likes", ("username",)),
                ("chapter_progress", ("username", "chapter_id")),
                ("user_bookmarks", ("username", "chapter_id")),
            ):
                conflict = " AND ".join(
                    f"new.{column} = old.{column}" for column in key_columns
                )
                cur = self.db_service.execute(
                    f"""
                    DELETE FROM {table} AS old
                    WHERE old.book_slug = ?
                      AND EXISTS (
                          SELECT 1 FROM {table} AS new
                          WHERE new.book_slug = ? AND {conflict}
                      )
                    """,
                    (clean_slug, clean_new_slug),
                )
                cur.close()
                cur = self.db_service.execute(
                    f"UPDATE {table} SET book_slug = ? WHERE book_slug = ?",
                    (clean_new_slug, clean_slug),
                )
                cur.close()

            cur = self.db_service.execute(
                """
                UPDATE book_likes
                SET like_count = like_count + (
                    SELECT COALESCE(like_count, 0) FROM book_likes WHERE book_slug = ?
                )
                WHERE book_slug = ?
                """,
                (clean_slug, clean_new_slug),
            )
            cur.close()
            cur = self.db_service.execute(
                """
                DELETE FROM book_likes
                WHERE book_slug = ?
                  AND EXISTS (
                      SELECT 1 FROM book_likes WHERE book_slug = ?
                  )
                """,
                (clean_slug, clean_new_slug),
            )
            cur.close()
            cur = self.db_service.execute(
                "UPDATE book_likes SET book_slug = ? WHERE book_slug = ?",
                (clean_new_slug, clean_slug),
            )
            cur.close()
            cur = self.db_service.execute(
                "UPDATE pdf_jobs SET book_slug = ? WHERE book_slug = ?",
                (clean_new_slug, clean_slug),
            )
            cur.close()
            cur = self.db_service.execute("DELETE FROM books WHERE slug = ?", (clean_slug,))
            cur.close()
            self.db_service.commit()
        except Exception as exc:
            self.db_service.rollback()
            raise BookRepositoryError(
                f"Failed renaming book '{clean_slug}' to '{clean_new_slug}': {exc}"
            ) from exc

        updated = self.get_book(clean_new_slug)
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
        clear_review_note: bool = True,
        language: Optional[str] = None,
    ) -> dict[str, Any]:
        clean_slug = self._clean_slug(book_slug)
        book = self.get_book(clean_slug)
        if not book:
            raise BookNotFoundError(f"Book '{book_slug}' not found.")
        if not BookAccessPolicy.can_edit(book, actor_username, is_admin=is_admin):
            raise BookAccessError("You do not have permission to edit this book.")
        lang = _normalize_lang(language, default=book["languages"][0])
        if not title or not title.strip():
            raise BookRepositoryError("Chapter title cannot be empty.", code="INVALID_CHAPTER")
        if body_markdown is None or not body_markdown.strip():
            raise BookRepositoryError("Chapter content cannot be empty.", code="INVALID_CHAPTER")

        body_html = str(render_markdown(body_markdown))
        wc, secs = _compute_word_stats(body_markdown)
        note_sql = ", review_note = ''" if clear_review_note else ""

        try:
            cur = self.db_service.execute(
                f"""
                UPDATE book_chapters
                SET title = ?, body_markdown = ?, body_html = ?, word_count = ?,
                    reading_seconds = ?{note_sql}, updated_at = CURRENT_TIMESTAMP
                WHERE book_slug = ? AND chapter_id = ? AND language = ?
                """,
                (title.strip(), body_markdown, body_html, wc, secs, clean_slug, chapter_id, lang),
            )
            if cur.rowcount == 0:
                cur.close()
                raise BookNotFoundError(f"Chapter {chapter_id} in '{clean_slug}' not found.")
            cur.close()
            self._recalculate_totals(clean_slug)
            self.db_service.commit()
        except BookRepositoryError:
            self.db_service.rollback()
            raise
        except Exception as exc:
            self.db_service.rollback()
            raise BookRepositoryError(f"Failed updating chapter {chapter_id}: {exc}") from exc

        updated = self.get_chapter(clean_slug, chapter_id, language=lang)
        assert updated is not None
        return updated

    def update_chapter_title(
        self,
        book_slug: str,
        chapter_id: int,
        actor_username: str,
        title: str,
        is_admin: bool = False,
        language: Optional[str] = None,
    ) -> dict[str, Any]:
        clean_slug = self._clean_slug(book_slug)
        book = self.get_book(clean_slug)
        if not book:
            raise BookNotFoundError(f"Book '{book_slug}' not found.")
        if not BookAccessPolicy.can_edit(book, actor_username, is_admin=is_admin):
            raise BookAccessError("You do not have permission to edit this book.")
        lang = _normalize_lang(language, default=book["languages"][0])
        clean_title = str(title or "").strip()
        if not clean_title:
            raise BookRepositoryError("Chapter title cannot be empty.", code="INVALID_CHAPTER")
        try:
            cur = self.db_service.execute(
                "UPDATE book_chapters SET title = ?, updated_at = CURRENT_TIMESTAMP WHERE book_slug = ? AND chapter_id = ? AND language = ?",
                (clean_title, clean_slug, chapter_id, lang),
            )
            if cur.rowcount == 0:
                cur.close()
                raise BookNotFoundError(f"Chapter {chapter_id} in '{clean_slug}' not found.")
            cur.close()
            self.db_service.commit()
        except BookRepositoryError:
            self.db_service.rollback()
            raise
        except Exception as exc:
            self.db_service.rollback()
            raise BookRepositoryError(f"Failed updating chapter {chapter_id} title: {exc}") from exc
        updated = self.get_chapter(clean_slug, chapter_id, language=lang)
        assert updated is not None
        return updated

    def delete_chapter(
        self, book_slug: str, chapter_id: int, actor_username: str, is_admin: bool = False
    ) -> None:
        clean_slug = self._clean_slug(book_slug)
        book = self.get_book(clean_slug)
        if not book:
            raise BookNotFoundError(f"Book '{book_slug}' not found.")
        if not BookAccessPolicy.can_edit(book, actor_username, is_admin=is_admin):
            raise BookAccessError("You do not have permission to edit this book.")

        try:
            cur = self.db_service.execute(
                "DELETE FROM book_chapters WHERE book_slug = ? AND chapter_id = ?",
                (clean_slug, chapter_id),
            )
            deleted = cur.rowcount > 0
            cur.close()
            if not deleted:
                raise BookNotFoundError(f"Chapter {chapter_id} in '{clean_slug}' not found.")
            self._recalculate_totals(clean_slug)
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
        clean_slug = self._clean_slug(book_slug)
        book = self.get_book(clean_slug)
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
                (BookStatus.PENDING_APPROVAL, clean_slug),
            )
            cur.close()
            self.db_service.commit()
        except Exception as exc:
            self.db_service.rollback()
            raise BookRepositoryError(f"Failed submitting '{clean_slug}' for review: {exc}") from exc

        updated = self.get_book(clean_slug)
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
        clean_slug = self._clean_slug(book_slug)
        book = self.get_book(clean_slug)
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
                (new_status, clean_reason, clean_slug),
            )
            cur.close()
            self.db_service.commit()
        except Exception as exc:
            self.db_service.rollback()
            raise BookRepositoryError(f"Failed moderating '{clean_slug}': {exc}") from exc

        updated = self.get_book(clean_slug)
        assert updated is not None
        return updated

    def delete_book(
        self, book_slug: str, actor_username: str, is_admin: bool = False
    ) -> None:
        clean_slug = self._clean_slug(book_slug)
        book = self.get_book(clean_slug)
        if not book:
            raise BookNotFoundError(f"Book '{book_slug}' not found.")
        if not BookAccessPolicy.can_edit(book, actor_username, is_admin=is_admin):
            raise BookAccessError("You do not have permission to delete this book.")

        try:
            for table in (
                "book_chapters",
                "book_enrollments",
                "book_likes",
                "user_book_likes",
                "chapter_progress",
            ):
                cur = self.db_service.execute(
                    f"DELETE FROM {table} WHERE book_slug = ?", (clean_slug,)
                )
                cur.close()
            cur = self.db_service.execute("DELETE FROM books WHERE slug = ?", (clean_slug,))
            cur.close()
            self.db_service.commit()
        except Exception as exc:
            self.db_service.rollback()
            raise BookRepositoryError(f"Failed deleting '{clean_slug}': {exc}") from exc
