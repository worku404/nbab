"""Public Pro plan, feature comparison, and checkout placeholder pages."""

from __future__ import annotations

from flask import current_app, jsonify, render_template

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


@bp.route('/pro/checkout')
def pro_checkout_page():
    _, username, _ = _viewer_context()
    is_pro = bool(username and current_app.pro_service.is_pro(username))
    return render_template(
        'pro/checkout.html',
        ui_lang=_get_ui_lang(),
        username=username,
        is_pro=is_pro,
    )


@bp.route('/api/pro/capabilities')
def pro_capabilities_api():
    db_available, username, _ = _viewer_context()
    if not db_available:
        return jsonify({'error': 'Database offline.'}), 503
    if not username:
        return jsonify({'error': 'Sign in required.', 'auth_required': True}), 401

    response = jsonify({
        'features': {
            'reader_focus_tools': current_app.pro_service.has_feature(
                username,
                current_app.pro_service.READER_FOCUS_TOOLS,
            ),
        },
    })
    response.headers['Cache-Control'] = 'private, no-store'
    return response
