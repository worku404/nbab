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
    return render_template(
        'pro/comparison.html',
        ui_lang=_get_ui_lang(),
        username=username,
        is_pro=is_pro,
        price=config.PRO_PRICE_ETB,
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
        price=config.PRO_PRICE_ETB,
        accounts=config.payment_accounts() if config.api_key() else {},
        support=config.SUPPORT_TELEGRAM,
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
