"""Idempotent schema migrations tracked in `schema_migrations`."""

from __future__ import annotations

from typing import Any


def _migration_applied(cursor: Any, name: str) -> bool:
    cursor.execute("SELECT 1 FROM schema_migrations WHERE name = '" + name + "'")
    return cursor.fetchone() is not None


def _record_migration(cursor: Any, name: str) -> None:
    cursor.execute("INSERT INTO schema_migrations (name) VALUES ('" + name + "')")


def _table_exists(cursor: Any, table: str, *, is_postgres: bool) -> bool:
    if is_postgres:
        cursor.execute("SELECT to_regclass(?)", (table,))
        return cursor.fetchone()[0] is not None
    cursor.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,))
    return cursor.fetchone() is not None


def _add_column_if_missing(
    cursor: Any,
    *,
    is_postgres: bool,
    table: str,
    column: str,
    pg_definition: str,
    sqlite_definition: str,
) -> None:
    if is_postgres:
        cursor.execute(
            f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {pg_definition}"
        )
        return

    cursor.execute(f"PRAGMA table_info({table})")
    cols = {row[1] for row in cursor.fetchall()}
    if column not in cols:
        cursor.execute(f"ALTER TABLE {table} ADD COLUMN {column} {sqlite_definition}")


def run_migrations(cursor: Any, *, is_postgres: bool) -> None:
    """Apply all unapplied schema migrations in order."""
    # One-time idempotent backfill of legacy single-book reading progress
    if not _migration_applied(cursor, "v2_multibook_backfill"):
        if _table_exists(cursor, "user_progress", is_postgres=is_postgres):
            if is_postgres:
                cursor.execute("""
                    INSERT INTO chapter_progress (username, book_slug, chapter_id, completed, updated_at)
                    SELECT username, 'the-48-laws-of-power', law_id, completed, updated_at FROM user_progress
                    ON CONFLICT (username, book_slug, chapter_id) DO NOTHING
                """)
                cursor.execute("""
                    INSERT INTO book_enrollments (username, book_slug, enrolled_at, last_read_at, last_chapter_id)
                    SELECT username, 'the-48-laws-of-power', MIN(updated_at), MAX(updated_at), MAX(law_id)
                    FROM user_progress GROUP BY username
                    ON CONFLICT (username, book_slug) DO NOTHING
                """)
            else:
                cursor.execute("""
                    INSERT OR IGNORE INTO chapter_progress (username, book_slug, chapter_id, completed, updated_at)
                    SELECT username, 'the-48-laws-of-power', law_id, completed, updated_at FROM user_progress
                """)
                cursor.execute("""
                    INSERT OR IGNORE INTO book_enrollments (username, book_slug, enrolled_at, last_read_at, last_chapter_id)
                    SELECT username, 'the-48-laws-of-power', MIN(updated_at), MAX(updated_at), MAX(law_id)
                    FROM user_progress GROUP BY username
                """)
        _record_migration(cursor, "v2_multibook_backfill")

    if not _migration_applied(cursor, "v3_uploaded_books_schema"):
        _add_column_if_missing(
            cursor,
            is_postgres=is_postgres,
            table="users",
            column="role",
            pg_definition="VARCHAR(32) NOT NULL DEFAULT 'user'",
            sqlite_definition="TEXT NOT NULL DEFAULT 'user'",
        )
        _record_migration(cursor, "v3_uploaded_books_schema")

    if not _migration_applied(cursor, "v4_chapter_boundary_review"):
        _add_column_if_missing(
            cursor,
            is_postgres=is_postgres,
            table="book_chapters",
            column="review_note",
            pg_definition="TEXT NOT NULL DEFAULT ''",
            sqlite_definition="TEXT NOT NULL DEFAULT ''",
        )
        _record_migration(cursor, "v4_chapter_boundary_review")

    if not _migration_applied(cursor, "v5_pdf_job_events"):
        if is_postgres:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS pdf_job_events (
                    event_id BIGSERIAL PRIMARY KEY,
                    job_id VARCHAR(64) NOT NULL,
                    event_type VARCHAR(64) NOT NULL,
                    stage VARCHAR(32) NOT NULL,
                    message TEXT NOT NULL,
                    details_json TEXT NOT NULL DEFAULT '{}',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (job_id) REFERENCES pdf_jobs(job_id) ON DELETE CASCADE
                )
            """)
        else:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS pdf_job_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    stage TEXT NOT NULL,
                    message TEXT NOT NULL,
                    details_json TEXT NOT NULL DEFAULT '{}',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (job_id) REFERENCES pdf_jobs(job_id) ON DELETE CASCADE
                )
            """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_pdf_job_events_job_event
            ON pdf_job_events (job_id, event_id)
        """)
        _record_migration(cursor, "v5_pdf_job_events")

    if not _migration_applied(cursor, "v6_pdf_jobs_translate_to_amharic"):
        _add_column_if_missing(
            cursor,
            is_postgres=is_postgres,
            table="pdf_jobs",
            column="translate_to_amharic",
            pg_definition="INTEGER NOT NULL DEFAULT 0",
            sqlite_definition="INTEGER NOT NULL DEFAULT 0",
        )
        _record_migration(cursor, "v6_pdf_jobs_translate_to_amharic")

    if not _migration_applied(cursor, "v7_bilingual_book_chapters"):
        if is_postgres:
            cursor.execute("""
                ALTER TABLE book_chapters
                DROP CONSTRAINT IF EXISTS book_chapters_pkey
            """)
            cursor.execute("""
                ALTER TABLE book_chapters
                ADD CONSTRAINT book_chapters_pkey
                PRIMARY KEY (book_slug, chapter_id, language)
            """)
        else:
            cursor.execute("DROP TABLE IF EXISTS book_chapters_v7")
            cursor.execute("""
                CREATE TABLE book_chapters_v7 (
                    book_slug TEXT NOT NULL,
                    chapter_id INTEGER NOT NULL,
                    language TEXT NOT NULL DEFAULT 'am',
                    title TEXT NOT NULL,
                    body_markdown TEXT NOT NULL,
                    body_html TEXT NOT NULL,
                    word_count INTEGER NOT NULL DEFAULT 0,
                    reading_seconds INTEGER NOT NULL DEFAULT 0,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    review_note TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY (book_slug, chapter_id, language),
                    FOREIGN KEY (book_slug) REFERENCES books(slug) ON DELETE CASCADE
                )
            """)
            cursor.execute("""
                INSERT INTO book_chapters_v7 (
                    book_slug, chapter_id, language, title, body_markdown,
                    body_html, word_count, reading_seconds, updated_at, review_note
                )
                SELECT book_slug, chapter_id, language, title, body_markdown,
                       body_html, word_count, reading_seconds, updated_at, review_note
                FROM book_chapters
            """)
            cursor.execute("DROP TABLE book_chapters")
            cursor.execute("ALTER TABLE book_chapters_v7 RENAME TO book_chapters")

        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_book_chapters_language
            ON book_chapters (book_slug, language, chapter_id)
        """)
        _record_migration(cursor, "v7_bilingual_book_chapters")

    if not _migration_applied(cursor, "v8_pdf_jobs_book_deleted"):
        _add_column_if_missing(
            cursor,
            is_postgres=is_postgres,
            table="pdf_jobs",
            column="book_deleted",
            pg_definition="INTEGER NOT NULL DEFAULT 0",
            sqlite_definition="INTEGER NOT NULL DEFAULT 0",
        )
        _record_migration(cursor, "v8_pdf_jobs_book_deleted")

    if not _migration_applied(cursor, "v9_pdf_jobs_source_language"):
        _add_column_if_missing(
            cursor,
            is_postgres=is_postgres,
            table="pdf_jobs",
            column="source_language",
            pg_definition="VARCHAR(8) NOT NULL DEFAULT 'auto'",
            sqlite_definition="TEXT NOT NULL DEFAULT 'auto'",
        )
        _record_migration(cursor, "v9_pdf_jobs_source_language")

    if not _migration_applied(cursor, "v10_mobile_install_usage"):
        if is_postgres:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS mobile_install_usage (
                    installation_hash CHAR(64) PRIMARY KEY,
                    first_seen TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    last_seen TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    launch_count INTEGER NOT NULL DEFAULT 1
                )
            """)
        else:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS mobile_install_usage (
                    installation_hash TEXT PRIMARY KEY,
                    first_seen TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    last_seen TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    launch_count INTEGER NOT NULL DEFAULT 1
                )
            """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_mobile_install_usage_last_seen
            ON mobile_install_usage (last_seen)
        """)
        _record_migration(cursor, "v10_mobile_install_usage")

    if not _migration_applied(cursor, "v11_admin_site_settings"):
        if is_postgres:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS site_settings (
                    setting_key VARCHAR(120) PRIMARY KEY,
                    setting_value TEXT NOT NULL,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
            """)
        else:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS site_settings (
                    setting_key TEXT PRIMARY KEY,
                    setting_value TEXT NOT NULL,
                    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                )
            """)
        _record_migration(cursor, "v11_admin_site_settings")

    if not _migration_applied(cursor, "v12_pdf_jobs_processing_mode"):
        _add_column_if_missing(
            cursor,
            is_postgres=is_postgres,
            table="pdf_jobs",
            column="processing_mode",
            pg_definition="VARCHAR(16) NOT NULL DEFAULT 'standard'",
            sqlite_definition="TEXT NOT NULL DEFAULT 'standard'",
        )
        _record_migration(cursor, "v12_pdf_jobs_processing_mode")

    if not _migration_applied(cursor, "v13_user_entitlements"):
        if is_postgres:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS user_entitlements (
                    username VARCHAR(255) NOT NULL,
                    entitlement_code VARCHAR(64) NOT NULL,
                    granted_by VARCHAR(255) NOT NULL DEFAULT '',
                    granted_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (username, entitlement_code),
                    FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
                )
            """)
        else:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS user_entitlements (
                    username TEXT NOT NULL,
                    entitlement_code TEXT NOT NULL,
                    granted_by TEXT NOT NULL DEFAULT '',
                    granted_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (username, entitlement_code),
                    FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
                )
            """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_user_entitlements_code_username
            ON user_entitlements (entitlement_code, username)
        """)
        _record_migration(cursor, "v13_user_entitlements")

    if not _migration_applied(cursor, "v14_remove_legacy_progress_tables"):
        for table in ("user_likes", "user_progress", "visitor_likes", "section_likes"):
            cursor.execute(f"DROP TABLE IF EXISTS {table}")
        _record_migration(cursor, "v14_remove_legacy_progress_tables")

    if not _migration_applied(cursor, "v15_user_bookmarks"):
        if is_postgres:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS user_bookmarks (
                    username VARCHAR(255) NOT NULL,
                    book_slug VARCHAR(255) NOT NULL,
                    chapter_id INTEGER NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (username, book_slug, chapter_id),
                    FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
                )
            """)
        else:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS user_bookmarks (
                    username TEXT NOT NULL,
                    book_slug TEXT NOT NULL,
                    chapter_id INTEGER NOT NULL,
                    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (username, book_slug, chapter_id),
                    FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
                )
            """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_user_bookmarks_user_created
            ON user_bookmarks (username, created_at DESC)
        """)
        _record_migration(cursor, "v15_user_bookmarks")

    if not _migration_applied(cursor, "v16_remove_chapter_likes"):
        cursor.execute("DROP TABLE IF EXISTS user_chapter_likes")
        cursor.execute("DROP TABLE IF EXISTS chapter_likes")
        _record_migration(cursor, "v16_remove_chapter_likes")

    if not _migration_applied(cursor, "v17_book_asset_storage_slug"):
        _add_column_if_missing(
            cursor,
            is_postgres=is_postgres,
            table="books",
            column="asset_storage_slug",
            pg_definition="TEXT",
            sqlite_definition="TEXT",
        )
        _record_migration(cursor, "v17_book_asset_storage_slug")

    if not _migration_applied(cursor, "v18_user_library_layouts"):
        if is_postgres:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS user_library_layouts (
                    username VARCHAR(255) PRIMARY KEY,
                    layout_json TEXT NOT NULL,
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
                )
            """)
        else:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS user_library_layouts (
                    username TEXT PRIMARY KEY,
                    layout_json TEXT NOT NULL,
                    updated_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
                )
            """)
        _record_migration(cursor, "v18_user_library_layouts")
