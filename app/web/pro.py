"""Public Pro plan, feature comparison, and checkout pages."""

from __future__ import annotations

from flask import current_app, jsonify, render_template, request

from app.pro import config
from app.pro.payments import PaymentError, verify_and_grant
from app.request_context import viewer_context as _viewer_context
from app.services.pdf_jobs import PdfJobRepository
from app.web import _get_ui_lang, bp


@bp.route('/pro')
def pro_comparison_page():
    _, username, _ = _viewer_context()
    is_pro = bool(username and current_app.pro_service.is_pro(username))
    daily_limit, max_file_size_bytes, max_pages = (
        PdfJobRepository.upload_limits_for()
    )
    pro_daily_limit, pro_max_file_size_bytes, pro_max_pages = (
        PdfJobRepository.upload_limits_for(is_pro=True)
    )
    assert daily_limit is not None
    assert max_file_size_bytes is not None
    assert max_pages is not None
    assert pro_daily_limit is not None
    assert pro_max_file_size_bytes is not None
    assert pro_max_pages is not None
    return render_template(
        'pro/comparison.html',
        ui_lang=_get_ui_lang(),
        username=username,
        is_pro=is_pro,
        price=config.PRO_PRICE_ETB,
        daily_limit=daily_limit,
        max_size_mb=max_file_size_bytes // (1024 * 1024),
        max_pages=max_pages,
        pro_daily_limit=pro_daily_limit,
        pro_max_size_mb=pro_max_file_size_bytes // (1024 * 1024),
        pro_max_pages=pro_max_pages,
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
        price=config.PRO_PRICE_ETB,
        accounts=config.payment_accounts() if config.api_key() else {},
    )


@bp.route('/api/pro/checkout/verify', methods=['POST'])
def pro_verify_payment_api():
    db_available, username, _ = _viewer_context()
    if not db_available:
        return jsonify({'message_en': 'Database offline.', 'message_am': 'የውሂብ ጎታው አይሰራም።'}), 503
    if not username:
        return jsonify({'message_en': 'Sign in first.', 'message_am': 'መጀመሪያ ይግቡ።'}), 401
    # JSON-only plus SameSite=Lax cookies blocks cross-site form posts.
    data = request.get_json(silent=True) if request.is_json else None
    if not isinstance(data, dict):
        return jsonify({'message_en': 'Invalid request.', 'message_am': 'ትክክል ያልሆነ ጥያቄ።'}), 400
    if not current_app.pro_service.is_pro(username):
        try:
            verify_and_grant(
                current_app.db_service, current_app.pro_service, username,
                str(data.get('provider') or ''), str(data.get('sms') or '').strip(),
            )
        except PaymentError as exc:
            return jsonify({'message_en': exc.en, 'message_am': exc.am}), exc.status
    return jsonify({'message_en': 'Payment verified. Pro is active.', 'message_am': 'ክፍያው ተረጋግጧል። Pro ተከፍቷል።', 'is_pro': True})


@bp.route('/api/pro/capabilities')
def pro_capabilities_api():
    db_available, username, is_admin = _viewer_context()
    if not db_available:
        return jsonify({'error': 'Database offline.'}), 503
    if not username:
        return jsonify({'error': 'Sign in required.', 'auth_required': True}), 401

    is_pro = current_app.pro_service.is_pro(username)
    daily_limit, max_file_size_bytes, max_pages = (
        PdfJobRepository.upload_limits_for(is_admin=is_admin, is_pro=is_pro)
    )
    response = jsonify({
        'features': {
            'reader_focus_tools': current_app.pro_service.has_feature(
                username,
                current_app.pro_service.READER_FOCUS_TOOLS,
            ),
        },
        'upload_limits': {
            'daily_limit': daily_limit,
            'max_size_bytes': max_file_size_bytes,
            'max_pages': max_pages,
        },
    })
    response.headers['Cache-Control'] = 'private, no-store'
    return response
