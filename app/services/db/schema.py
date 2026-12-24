"""Base DDL definitions for PostgreSQL and SQLite."""

from __future__ import annotations

from typing import Any


def ensure_base_schema(cursor: Any, *, is_postgres: bool) -> None:
    """Create core tables and indexes idempotently when initializing a database."""
    if is_postgres:
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id SERIAL PRIMARY KEY,
                username VARCHAR(255) UNIQUE NOT NULL,
                password VARCHAR(255) NOT NULL
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS section_likes (
                section_id INTEGER PRIMARY KEY,
                like_count INTEGER NOT NULL DEFAULT 0
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS user_likes (
                username VARCHAR(255) NOT NULL,
                section_id INTEGER NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (username, section_id),
                FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS visitor_likes (
                visitor_cookie VARCHAR(255) NOT NULL,
                section_id INTEGER NOT NULL,
                PRIMARY KEY (visitor_cookie, section_id)
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS user_progress (
                username VARCHAR(255) NOT NULL,
                law_id INTEGER NOT NULL,
                completed INTEGER DEFAULT 1,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (username, law_id),
                FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS book_enrollments (
                username VARCHAR(255) NOT NULL,
                book_slug VARCHAR(120) NOT NULL,
                enrolled_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                last_read_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                last_chapter_id INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY (username, book_slug),
                FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
            )
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_enrollments_user_recent
            ON book_enrollments (username, last_read_at DESC)
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS book_likes (
                book_slug VARCHAR(120) PRIMARY KEY,
                like_count INTEGER NOT NULL DEFAULT 0
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS user_book_likes (
                username VARCHAR(255) NOT NULL,
                book_slug VARCHAR(120) NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (username, book_slug),
                FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS chapter_progress (
                username VARCHAR(255) NOT NULL,
                book_slug VARCHAR(120) NOT NULL,
                chapter_id INTEGER NOT NULL,
                completed INTEGER NOT NULL DEFAULT 1,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (username, book_slug, chapter_id),
                FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS chapter_likes (
                book_slug VARCHAR(120) NOT NULL,
                chapter_id INTEGER NOT NULL,
                like_count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (book_slug, chapter_id)
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS user_chapter_likes (
                username VARCHAR(255) NOT NULL,
                book_slug VARCHAR(120) NOT NULL,
                chapter_id INTEGER NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (username, book_slug, chapter_id),
                FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS schema_migrations (
                name VARCHAR(120) PRIMARY KEY,
                applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS books (
                slug VARCHAR(120) PRIMARY KEY,
                owner_username VARCHAR(255) NOT NULL,
                title_en TEXT NOT NULL,
                title_am TEXT NOT NULL,
                author_en TEXT NOT NULL DEFAULT '',
                author_am TEXT NOT NULL DEFAULT '',
                description_en TEXT NOT NULL DEFAULT '',
                description_am TEXT NOT NULL DEFAULT '',
                cover_key TEXT,
                languages_json TEXT NOT NULL DEFAULT '["am"]',
                chapter_label_en VARCHAR(40) NOT NULL DEFAULT 'Chapter',
                chapter_label_am VARCHAR(40) NOT NULL DEFAULT 'ምዕራፍ',
                status VARCHAR(32) NOT NULL DEFAULT 'draft',
                rejection_reason TEXT,
                chapter_count INTEGER NOT NULL DEFAULT 0,
                word_count INTEGER NOT NULL DEFAULT 0,
                total_seconds INTEGER NOT NULL DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (owner_username) REFERENCES users(username) ON DELETE CASCADE
            )
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_books_status_owner
            ON books (status, owner_username)
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS book_chapters (
                book_slug VARCHAR(120) NOT NULL,
                chapter_id INTEGER NOT NULL,
                language VARCHAR(8) NOT NULL DEFAULT 'am',
                title TEXT NOT NULL,
                body_markdown TEXT NOT NULL,
                body_html TEXT NOT NULL,
                word_count INTEGER NOT NULL DEFAULT 0,
                reading_seconds INTEGER NOT NULL DEFAULT 0,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (book_slug, chapter_id),
                FOREIGN KEY (book_slug) REFERENCES books(slug) ON DELETE CASCADE
            )
        """)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS pdf_jobs (
                job_id VARCHAR(64) PRIMARY KEY,
                owner_username VARCHAR(255) NOT NULL,
                book_slug VARCHAR(120),
                pdf_b2_key TEXT NOT NULL,
                pdf_sha256 VARCHAR(64),
                file_size_bytes INTEGER NOT NULL,
                page_count INTEGER,
                is_scanned INTEGER,
                status VARCHAR(32) NOT NULL DEFAULT 'uploading',
                stage_message TEXT,
                progress_percent INTEGER NOT NULL DEFAULT 0,
                error_message TEXT,
                translate_to_amharic INTEGER NOT NULL DEFAULT 0,
                source_language VARCHAR(8) NOT NULL DEFAULT 'auto',
                processing_mode VARCHAR(16) NOT NULL DEFAULT 'standard',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (owner_username) REFERENCES users(username) ON DELETE CASCADE
            )
        """)
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_pdf_jobs_owner_created
            ON pdf_jobs (owner_username, created_at DESC)
        """)
        return

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS section_likes (
            section_id INTEGER PRIMARY KEY,
            like_count INTEGER NOT NULL DEFAULT 0
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS user_likes (
            username TEXT NOT NULL,
            section_id INTEGER NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (username, section_id),
            FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS visitor_likes (
            visitor_cookie TEXT NOT NULL,
            section_id INTEGER NOT NULL,
            PRIMARY KEY (visitor_cookie, section_id)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS user_progress (
            username TEXT NOT NULL,
            law_id INTEGER NOT NULL,
            completed INTEGER DEFAULT 1,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (username, law_id),
            FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS book_enrollments (
            username TEXT NOT NULL,
            book_slug TEXT NOT NULL,
            enrolled_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_read_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_chapter_id INTEGER NOT NULL DEFAULT 1,
            PRIMARY KEY (username, book_slug),
            FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_enrollments_user_recent
        ON book_enrollments (username, last_read_at DESC)
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS book_likes (
            book_slug TEXT PRIMARY KEY,
            like_count INTEGER NOT NULL DEFAULT 0
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS user_book_likes (
            username TEXT NOT NULL,
            book_slug TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (username, book_slug),
            FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS chapter_progress (
            username TEXT NOT NULL,
            book_slug TEXT NOT NULL,
            chapter_id INTEGER NOT NULL,
            completed INTEGER NOT NULL DEFAULT 1,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (username, book_slug, chapter_id),
            FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS chapter_likes (
            book_slug TEXT NOT NULL,
            chapter_id INTEGER NOT NULL,
            like_count INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (book_slug, chapter_id)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS user_chapter_likes (
            username TEXT NOT NULL,
            book_slug TEXT NOT NULL,
            chapter_id INTEGER NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (username, book_slug, chapter_id),
            FOREIGN KEY (username) REFERENCES users(username) ON DELETE CASCADE
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS schema_migrations (
            name TEXT PRIMARY KEY,
            applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS books (
            slug TEXT PRIMARY KEY,
            owner_username TEXT NOT NULL,
            title_en TEXT NOT NULL,
            title_am TEXT NOT NULL,
            author_en TEXT NOT NULL DEFAULT '',
            author_am TEXT NOT NULL DEFAULT '',
            description_en TEXT NOT NULL DEFAULT '',
            description_am TEXT NOT NULL DEFAULT '',
            cover_key TEXT,
            languages_json TEXT NOT NULL DEFAULT '["am"]',
            chapter_label_en TEXT NOT NULL DEFAULT 'Chapter',
            chapter_label_am TEXT NOT NULL DEFAULT 'ምዕራፍ',
            status TEXT NOT NULL DEFAULT 'draft',
            rejection_reason TEXT,
            chapter_count INTEGER NOT NULL DEFAULT 0,
            word_count INTEGER NOT NULL DEFAULT 0,
            total_seconds INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (owner_username) REFERENCES users(username) ON DELETE CASCADE
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_books_status_owner
        ON books (status, owner_username)
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS book_chapters (
            book_slug TEXT NOT NULL,
            chapter_id INTEGER NOT NULL,
            language TEXT NOT NULL DEFAULT 'am',
            title TEXT NOT NULL,
            body_markdown TEXT NOT NULL,
            body_html TEXT NOT NULL,
            word_count INTEGER NOT NULL DEFAULT 0,
            reading_seconds INTEGER NOT NULL DEFAULT 0,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (book_slug, chapter_id),
            FOREIGN KEY (book_slug) REFERENCES books(slug) ON DELETE CASCADE
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS pdf_jobs (
            job_id TEXT PRIMARY KEY,
            owner_username TEXT NOT NULL,
            book_slug TEXT,
            pdf_b2_key TEXT NOT NULL,
            pdf_sha256 TEXT,
            file_size_bytes INTEGER NOT NULL,
            page_count INTEGER,
            is_scanned INTEGER,
            status TEXT NOT NULL DEFAULT 'uploading',
            stage_message TEXT,
            progress_percent INTEGER NOT NULL DEFAULT 0,
            error_message TEXT,
            translate_to_amharic INTEGER NOT NULL DEFAULT 0,
            source_language TEXT NOT NULL DEFAULT 'auto',
            processing_mode TEXT NOT NULL DEFAULT 'standard',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (owner_username) REFERENCES users(username) ON DELETE CASCADE
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_pdf_jobs_owner_created
        ON pdf_jobs (owner_username, created_at DESC)
    """)
