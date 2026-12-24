"""Database connection lifecycle and query execution adapter for SQLite and PostgreSQL."""

from __future__ import annotations

import os
import sqlite3
from flask import current_app, g

from app.services.db.migrations import run_migrations
from app.services.db.schema import ensure_base_schema

try:
    import psycopg2
    from psycopg2.extras import RealDictCursor

    HAS_POSTGRES = True
except ImportError:
    RealDictCursor = None  # type: ignore[assignment]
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
        is_pg = self.is_postgres()
        ensure_base_schema(cursor, is_postgres=is_pg)
        run_migrations(cursor, is_postgres=is_pg)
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
