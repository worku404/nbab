"""Administrator APIs for granting and revoking Pro access."""

from flask import current_app, jsonify, request

from app.admin import bp
from app.admin.auth import require_admin_api


@bp.route('/api/admin/pro-users', methods=['GET', 'POST'])
def pro_users_api():
    username, error_response = require_admin_api()
    if error_response:
        return error_response
    if request.method == 'GET':
        return jsonify({'users': current_app.pro_service.list_pro_users()}), 200

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'JSON request body is required.'}), 400
    target_username = data.get('username')
    action = str(data.get('action') or '').strip().lower()
    if not isinstance(target_username, str) or not target_username.strip():
        return jsonify({'error': 'A username is required.'}), 400
    target_username = target_username.strip()
    if len(target_username) > 255:
        return jsonify({'error': 'Username must be 255 characters or fewer.'}), 400
    if action not in {'grant', 'revoke'}:
        return jsonify({'error': "action must be 'grant' or 'revoke'."}), 400
    if not current_app.user_service.user_exists(target_username):
        return jsonify({'error': 'That user account does not exist.'}), 404

    if action == 'grant':
        changed = current_app.pro_service.grant_pro(target_username, granted_by=username)
    else:
        changed = current_app.pro_service.revoke_pro(target_username)
    return jsonify({
        'username': target_username,
        'is_pro': action == 'grant',
        'changed': changed,
    }), 200
