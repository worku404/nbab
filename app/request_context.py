from flask import current_app, session


def viewer_context() -> tuple[bool, str | None, bool]:
    """Return database availability, username, and admin status for this request."""
    db_available = current_app.db_service.check_availability()
    username = session.get('username') if db_available else None
    is_admin = (
        current_app.user_service.is_admin(username)
        if db_available and username
        else False
    )
    return db_available, username, is_admin
