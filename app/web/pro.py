"""Public Pro plan and feature comparison page."""

from __future__ import annotations

from flask import current_app, render_template

from app.request_context import viewer_context as _viewer_context
from app.services.pdf_jobs import PdfJobRepository
from app.web import _get_ui_lang, bp


@bp.route('/pro')
def pro_comparison_page():
    _, username, _ = _viewer_context()
    is_pro = bool(username and current_app.pro_service.is_pro(username))
    return render_template(
        'pro/comparison.html',
        ui_lang=_get_ui_lang(),
        username=username,
        is_pro=is_pro,
        daily_limit=PdfJobRepository.DAILY_USER_LIMIT,
        max_size_mb=PdfJobRepository.MAX_FILE_SIZE_BYTES // (1024 * 1024),
        max_pages=PdfJobRepository.MAX_PAGES,
    )
