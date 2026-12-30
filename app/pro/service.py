"""Persist and resolve plan and feature entitlements for users."""

from __future__ import annotations

import re
from typing import Any


_ENTITLEMENT_CODE_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")


class ProService:
    """Manage named entitlements, with the ``pro`` plan granting every feature."""

    PRO_ENTITLEMENT = "pro"
    READER_FOCUS_TOOLS = "reader_focus_tools"

    def __init__(self, db_service: Any):
        if db_service is None:
            raise ValueError("db_service is required for ProService.")
        self.db_service = db_service

    @staticmethod
    def _clean_username(username: str | None) -> str:
        if not isinstance(username, str) or not username.strip():
            raise ValueError("A username is required.")
        clean = username.strip()
        if len(clean) > 255:
            raise ValueError("Username must be 255 characters or fewer.")
        return clean

    @staticmethod
    def _clean_entitlement(entitlement_code: str) -> str:
        if not isinstance(entitlement_code, str):
            raise TypeError("Entitlement code must be a string.")
        clean = entitlement_code.strip().lower()
        if not _ENTITLEMENT_CODE_RE.fullmatch(clean):
            raise ValueError("Entitlement code must be a valid lowercase feature key.")
        return clean

    def has_entitlement(self, username: str | None, entitlement_code: str) -> bool:
        if not username or not username.strip():
            return False
        entitlement = self._clean_entitlement(entitlement_code)
        cursor = self.db_service.execute(
            """
            SELECT 1 FROM user_entitlements
            WHERE username = ? AND entitlement_code = ?
            LIMIT 1
            """,
            (username.strip(), entitlement),
        )
        row = cursor.fetchone()
        cursor.close()
        return row is not None

    def is_pro(self, username: str | None) -> bool:
        return self.has_entitlement(username, self.PRO_ENTITLEMENT)

    def has_feature(self, username: str | None, feature_code: str) -> bool:
        """Return true for a directly granted feature or any feature on Pro."""
        if not username or not username.strip():
            return False
        feature = self._clean_entitlement(feature_code)
        if feature == self.PRO_ENTITLEMENT:
            return self.is_pro(username)
        return self.is_pro(username) or self.has_entitlement(username, feature)

    def grant_entitlement(
        self,
        username: str,
        entitlement_code: str,
        granted_by: str | None = None,
    ) -> bool:
        """Grant an entitlement; return whether a new grant was inserted."""
        clean_username = self._clean_username(username)
        entitlement = self._clean_entitlement(entitlement_code)
        grantor = (granted_by or "").strip()[:255]
        try:
            cursor = self.db_service.execute(
                """
                INSERT INTO user_entitlements (
                    username, entitlement_code, granted_by
                ) VALUES (?, ?, ?)
                ON CONFLICT (username, entitlement_code) DO NOTHING
                """,
                (clean_username, entitlement, grantor),
            )
            changed = cursor.rowcount > 0
            cursor.close()
            self.db_service.commit()
            return changed
        except Exception:
            self.db_service.rollback()
            raise

    def revoke_entitlement(self, username: str, entitlement_code: str) -> bool:
        """Revoke an entitlement; return whether a grant was removed."""
        clean_username = self._clean_username(username)
        entitlement = self._clean_entitlement(entitlement_code)
        try:
            cursor = self.db_service.execute(
                """
                DELETE FROM user_entitlements
                WHERE username = ? AND entitlement_code = ?
                """,
                (clean_username, entitlement),
            )
            changed = cursor.rowcount > 0
            cursor.close()
            self.db_service.commit()
            return changed
        except Exception:
            self.db_service.rollback()
            raise

    def grant_pro(self, username: str, granted_by: str | None = None) -> bool:
        return self.grant_entitlement(username, self.PRO_ENTITLEMENT, granted_by)

    def revoke_pro(self, username: str) -> bool:
        return self.revoke_entitlement(username, self.PRO_ENTITLEMENT)

    def list_pro_users(self) -> list[dict[str, str]]:
        cursor = self.db_service.execute(
            """
            SELECT username, granted_by, granted_at
            FROM user_entitlements
            WHERE entitlement_code = ?
            ORDER BY username
            """,
            (self.PRO_ENTITLEMENT,),
        )
        rows = cursor.fetchall()
        cursor.close()
        return [
            {
                "username": str(row["username"]),
                "granted_by": str(row["granted_by"] or ""),
                "granted_at": str(row["granted_at"] or ""),
            }
            for row in rows
        ]
