"""Persistence for account-owned library layouts."""

from __future__ import annotations

import json
from typing import Any


class LibraryRepository:
    def __init__(self, db_service: Any):
        if db_service is None:
            raise ValueError("db_service is required for LibraryRepository.")
        self.db_service = db_service

    def load(self, username: str) -> dict | None:
        cursor = self.db_service.execute(
            "SELECT layout_json FROM user_library_layouts WHERE username = ?",
            (username,),
        )
        row = cursor.fetchone()
        cursor.close()
        if row is None:
            return None
        return json.loads(row["layout_json"])

    def save(self, username: str, layout: dict) -> None:
        encoded = json.dumps(layout, ensure_ascii=False, separators=(",", ":"))
        try:
            cursor = self.db_service.execute(
                """
                INSERT INTO user_library_layouts (username, layout_json, updated_at)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT (username)
                DO UPDATE SET
                    layout_json = EXCLUDED.layout_json,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (username, encoded),
            )
            cursor.close()
            self.db_service.commit()
        except Exception:
            self.db_service.rollback()
            raise
