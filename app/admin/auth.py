"""Shared authorization for administrator API endpoints."""

from flask import jsonify

from app.request_context import viewer_context


def require_admin_api():
    db_available, username, is_admin = viewer_context()
    if not db_available:
        return None, (jsonify({'error': 'Database offline.'}), 503)
    if not username:
        return None, (jsonify({'error': 'Authentication required.'}), 401)
    if not is_admin:
        return None, (jsonify({'error': 'Administrator access required.'}), 403)
    return username, None
