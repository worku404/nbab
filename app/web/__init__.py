"""Web (main) blueprint package split into cohesive feature modules."""

from __future__ import annotations

from flask import Blueprint, current_app, request

from app.request_context import viewer_context as _viewer_context

bp = Blueprint('main', __name__)


def _get_ui_lang() -> str:
    lang = request.args.get('lang') or request.cookies.get('lang') or 'am'
    return 'en' if lang == 'en' else 'am'


@bp.app_context_processor
def inject_viewer_flags():
    db_available, username, is_admin = _viewer_context()
    is_pro = bool(username and current_app.pro_service.is_pro(username))
    return {
        'nav_is_admin': is_admin,
        'nav_is_pro': is_pro,
        'nav_logged_in': bool(username),
        'db_available': db_available,
    }


# Import feature route modules so their @bp.route decorators bind to `bp`.
from app.web import assets as _assets  # noqa: E402, F401
from app.web import background_music_routes as _background_music_routes  # noqa: E402, F401
from app.web import auth as _auth  # noqa: E402, F401
from app.web import bookmarks as _bookmarks  # noqa: E402, F401
from app.web import catalog as _catalog  # noqa: E402, F401
from app.web import editor as _editor  # noqa: E402, F401
from app.web import engagement as _engagement  # noqa: E402, F401
from app.web import library as _library  # noqa: E402, F401
from app.web import reader as _reader  # noqa: E402, F401
from app.web import pro as _pro  # noqa: E402, F401
from app.web import uploads as _uploads  # noqa: E402, F401
