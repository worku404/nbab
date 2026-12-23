import os
import sqlite3
from flask import g, current_app

try:
    import psycopg2
    from psycopg2.extras import RealDictCursor
    HAS_POSTGRES = True
except ImportError:
    HAS_POSTGRES = False


class DummyCursor:
    def execute(self, query, params=None):
        return self

    def fetchone(self):
        return None

    def fetchall(self):
        return []

    def close(self):
        pass


class DatabaseService:
    def __init__(self, db_path=None, database_url=None):
        self._db_path = db_path
        self._database_url = database_url
        self._is_available = None
        self._schema_initialized = False

    def check_availability(self):
        if self._is_available is not None:
            return self._is_available

        try:
            if self.is_postgres():
                if not HAS_POSTGRES:
                    self._is_available = False
                    return False
                conn = psycopg2.connect(self.database_url, connect_timeout=5)
            else:
                db_path = self.db_path
                if not db_path:
                    self._is_available = False
                    return False
                db_dir = os.path.dirname(db_path)
                if db_dir:
                    os.makedirs(db_dir, exist_ok=True)
                conn = sqlite3.connect(db_path, timeout=5.0)
                conn.row_factory = sqlite3.Row

            # Run schema initialization once per process startup
            if not self._schema_initialized:
                self._init_db(conn)
                self._schema_initialized = True
            conn.close()
            self._is_available = True
        except Exception as e:
            import traceback
            print(f"Database availability check failed: {e}")
            traceback.print_exc()
            self._is_available = False

        return self._is_available

    @property
    def database_url(self):
        if self._database_url is None:
            self._database_url = os.environ.get('NEON_DB') or current_app.config.get('DATABASE_URL')
        return self._database_url

    @property
    def db_path(self):
        if self._db_path is None:
            self._db_path = current_app.config.get('DATABASE_PATH')
        return self._db_path

    def is_postgres(self):
        return bool(self.database_url)

    def get_connection(self):
        if 'db' in g and self.is_postgres() and getattr(g.db, "closed", 0):
            self.close_db()

        if 'db' not in g:
            if self.is_postgres():
                if not HAS_POSTGRES:
                    raise ImportError("psycopg2 is required for PostgreSQL. Please install psycopg2-binary.")
                g.db = psycopg2.connect(self.database_url, connect_timeout=5)
            else:
                db_dir = os.path.dirname(self.db_path)
                if db_dir:
                    os.makedirs(db_dir, exist_ok=True)
                g.db = sqlite3.connect(self.db_path, timeout=5.0)
                g.db.row_factory = sqlite3.Row

            if not self._schema_initialized:
                self._init_db(g.db)
                self._schema_initialized = True

        return g.db

    def _init_db(self, conn):
        cursor = conn.cursor()

        if self.is_postgres():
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
            # Multi-book tables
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
        else:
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
            # Multi-book tables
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

        # One-time idempotent backfill of legacy single-book 48-Laws records
        cursor.execute(
            "SELECT 1 FROM schema_migrations WHERE name = 'v2_multibook_backfill'"
        )
        if cursor.fetchone() is None:
            if self.is_postgres():
                cursor.execute("""
                    INSERT INTO chapter_likes (book_slug, chapter_id, like_count)
                    SELECT 'the-48-laws-of-power', section_id, like_count FROM section_likes
                    ON CONFLICT (book_slug, chapter_id) DO NOTHING
                """)
                cursor.execute("""
                    INSERT INTO user_chapter_likes (username, book_slug, chapter_id, created_at)
                    SELECT username, 'the-48-laws-of-power', section_id, created_at FROM user_likes
                    ON CONFLICT (username, book_slug, chapter_id) DO NOTHING
                """)
                cursor.execute("""
                    INSERT INTO chapter_progress (username, book_slug, chapter_id, completed, updated_at)
                    SELECT username, 'the-48-laws-of-power', law_id, completed, updated_at FROM user_progress
                    ON CONFLICT (username, book_slug, chapter_id) DO NOTHING
                """)
                cursor.execute("""
                    INSERT INTO book_enrollments (username, book_slug, enrolled_at, last_read_at, last_chapter_id)
                    SELECT username, 'the-48-laws-of-power', MIN(updated_at), MAX(updated_at), MAX(law_id)
                    FROM user_progress
                    GROUP BY username
                    ON CONFLICT (username, book_slug) DO NOTHING
                """)
            else:
                cursor.execute("""
                    INSERT OR IGNORE INTO chapter_likes (book_slug, chapter_id, like_count)
                    SELECT 'the-48-laws-of-power', section_id, like_count FROM section_likes
                """)
                cursor.execute("""
                    INSERT OR IGNORE INTO user_chapter_likes (username, book_slug, chapter_id, created_at)
                    SELECT username, 'the-48-laws-of-power', section_id, created_at FROM user_likes
                """)
                cursor.execute("""
                    INSERT OR IGNORE INTO chapter_progress (username, book_slug, chapter_id, completed, updated_at)
                    SELECT username, 'the-48-laws-of-power', law_id, completed, updated_at FROM user_progress
                """)
                cursor.execute("""
                    INSERT OR IGNORE INTO book_enrollments (username, book_slug, enrolled_at, last_read_at, last_chapter_id)
                    SELECT username, 'the-48-laws-of-power', MIN(updated_at), MAX(updated_at), MAX(law_id)
                    FROM user_progress
                    GROUP BY username
                """)
            cursor.execute(
                "INSERT INTO schema_migrations (name) VALUES ('v2_multibook_backfill')"
            )

        cursor.execute(
            "SELECT 1 FROM schema_migrations WHERE name = 'v3_uploaded_books_schema'"
        )
        if cursor.fetchone() is None:
            if self.is_postgres():
                cursor.execute("""
                    ALTER TABLE users
                    ADD COLUMN IF NOT EXISTS role VARCHAR(32) NOT NULL DEFAULT 'user'
                """)
            else:
                cursor.execute("PRAGMA table_info(users)")
                cols = {row[1] for row in cursor.fetchall()}
                if 'role' not in cols:
                    cursor.execute("""
                        ALTER TABLE users
                        ADD COLUMN role TEXT NOT NULL DEFAULT 'user'
                    """)
            cursor.execute(
                "INSERT INTO schema_migrations (name) VALUES ('v3_uploaded_books_schema')"
            )

        cursor.execute(
            "SELECT 1 FROM schema_migrations WHERE name = 'v4_chapter_boundary_review'"
        )
        if cursor.fetchone() is None:
            if self.is_postgres():
                cursor.execute("""
                    ALTER TABLE book_chapters
                    ADD COLUMN IF NOT EXISTS review_note TEXT NOT NULL DEFAULT ''
                """)
            else:
                cursor.execute("PRAGMA table_info(book_chapters)")
                cols = {row[1] for row in cursor.fetchall()}
                if 'review_note' not in cols:
                    cursor.execute("""
                        ALTER TABLE book_chapters
                        ADD COLUMN review_note TEXT NOT NULL DEFAULT ''
                    """)
            cursor.execute(
                "INSERT INTO schema_migrations (name) VALUES ('v4_chapter_boundary_review')"
            )

        cursor.execute(
            "SELECT 1 FROM schema_migrations WHERE name = 'v5_pdf_job_events'"
        )
        if cursor.fetchone() is None:
            if self.is_postgres():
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
            cursor.execute(
                "INSERT INTO schema_migrations (name) VALUES ('v5_pdf_job_events')"
            )

        cursor.execute(
            "SELECT 1 FROM schema_migrations WHERE name = 'v6_pdf_jobs_translate_to_amharic'"
        )
        if cursor.fetchone() is None:
            if self.is_postgres():
                cursor.execute(
                    "ALTER TABLE pdf_jobs ADD COLUMN IF NOT EXISTS translate_to_amharic INTEGER NOT NULL DEFAULT 0"
                )
            else:
                cursor.execute("PRAGMA table_info(pdf_jobs)")
                cols = {row[1] for row in cursor.fetchall()}
                if "translate_to_amharic" not in cols:
                    cursor.execute(
                        "ALTER TABLE pdf_jobs ADD COLUMN translate_to_amharic INTEGER NOT NULL DEFAULT 0"
                    )
            cursor.execute(
                "INSERT INTO schema_migrations (name) VALUES ('v6_pdf_jobs_translate_to_amharic')"
            )

        cursor.execute(
            "SELECT 1 FROM schema_migrations WHERE name = 'v7_bilingual_book_chapters'"
        )
        if cursor.fetchone() is None:
            if self.is_postgres():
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
            cursor.execute(
                "INSERT INTO schema_migrations (name) VALUES ('v7_bilingual_book_chapters')"
            )

        cursor.execute(
            "SELECT 1 FROM schema_migrations WHERE name = 'v8_pdf_jobs_book_deleted'"
        )
        if cursor.fetchone() is None:
            if self.is_postgres():
                cursor.execute(
                    "ALTER TABLE pdf_jobs ADD COLUMN IF NOT EXISTS book_deleted INTEGER NOT NULL DEFAULT 0"
                )
            else:
                cursor.execute("PRAGMA table_info(pdf_jobs)")
                cols = {row[1] for row in cursor.fetchall()}
                if "book_deleted" not in cols:
                    cursor.execute(
                        "ALTER TABLE pdf_jobs ADD COLUMN book_deleted INTEGER NOT NULL DEFAULT 0"
                    )
            cursor.execute(
                "INSERT INTO schema_migrations (name) VALUES ('v8_pdf_jobs_book_deleted')"
            )

        cursor.execute(
            "SELECT 1 FROM schema_migrations WHERE name = 'v9_pdf_jobs_source_language'"
        )
        if cursor.fetchone() is None:
            if self.is_postgres():
                cursor.execute(
                    "ALTER TABLE pdf_jobs ADD COLUMN IF NOT EXISTS source_language VARCHAR(8) NOT NULL DEFAULT 'auto'"
                )
            else:
                cursor.execute("PRAGMA table_info(pdf_jobs)")
                cols = {row[1] for row in cursor.fetchall()}
                if "source_language" not in cols:
                    cursor.execute(
                        "ALTER TABLE pdf_jobs ADD COLUMN source_language TEXT NOT NULL DEFAULT 'auto'"
                    )
            cursor.execute(
                "INSERT INTO schema_migrations (name) VALUES ('v9_pdf_jobs_source_language')"
            )

        cursor.execute(
            "SELECT 1 FROM schema_migrations WHERE name = 'v10_mobile_install_usage'"
        )
        if cursor.fetchone() is None:
            if self.is_postgres():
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
            cursor.execute(
                "INSERT INTO schema_migrations (name) VALUES ('v10_mobile_install_usage')"
            )

        cursor.execute(
            "SELECT 1 FROM schema_migrations WHERE name = 'v11_admin_site_settings'"
        )
        if cursor.fetchone() is None:
            if self.is_postgres():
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
            cursor.execute(
                "INSERT INTO schema_migrations (name) VALUES ('v11_admin_site_settings')"
            )

        cursor.execute(
            "SELECT 1 FROM schema_migrations WHERE name = 'v12_pdf_jobs_processing_mode'"
        )
        if cursor.fetchone() is None:
            if self.is_postgres():
                cursor.execute(
                    "ALTER TABLE pdf_jobs ADD COLUMN IF NOT EXISTS processing_mode VARCHAR(16) NOT NULL DEFAULT 'standard'"
                )
            else:
                cursor.execute("PRAGMA table_info(pdf_jobs)")
                cols = {row[1] for row in cursor.fetchall()}
                if "processing_mode" not in cols:
                    cursor.execute(
                        "ALTER TABLE pdf_jobs ADD COLUMN processing_mode TEXT NOT NULL DEFAULT 'standard'"
                    )
            cursor.execute(
                "INSERT INTO schema_migrations (name) VALUES ('v12_pdf_jobs_processing_mode')"
            )

        conn.commit()
        cursor.close()

    def get_cursor(self, conn):
        if self.is_postgres():
            return conn.cursor(cursor_factory=RealDictCursor)
        return conn.cursor()

    def execute(self, query, params=None):
        if not self.check_availability():
            return DummyCursor()

        conn = self.get_connection()
        cursor = self.get_cursor(conn)

        if self.is_postgres():
            query = query.replace('?', '%s')

        cursor.execute(query, params or ())
        return cursor

    def commit(self):
        if 'db' in g:
            g.db.commit()

    def rollback(self):
        conn = g.get('db')
        if conn is None:
            return
        try:
            conn.rollback()
        except Exception:
            # A failed rollback leaves this connection unusable; discard it so
            # error handling can reconnect instead of reusing a closed session.
            g.pop('db', None)
            try:
                conn.close()
            except Exception:
                pass

    @staticmethod
    def close_db(e=None):
        db = g.pop('db', None)
        if db is not None:
            db.close()
