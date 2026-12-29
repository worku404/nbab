"""Administrator pages and operations."""

from flask import Blueprint

bp = Blueprint('admin', __name__)

from app.admin import books as _books  # noqa: E402, F401
from app.admin import entitlements as _entitlements  # noqa: E402, F401
from app.admin import mobile as _mobile  # noqa: E402, F401
from app.admin import pages as _pages  # noqa: E402, F401
from app.admin import users as _users  # noqa: E402, F401
