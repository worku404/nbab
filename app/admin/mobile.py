"""Administrator APIs for mobile announcements and usage metrics."""

from datetime import UTC, datetime, timedelta

from flask import current_app, jsonify, request

from app.admin import bp
from app.admin.auth import require_admin_api
from app.services import mobile_announcements


@bp.route(
    '/api/mobile/v1/admin/announcement',
    methods=['GET', 'PUT', 'DELETE'],
)
def mobile_announcement_api():
    _, error_response = require_admin_api()
    if error_response:
        return error_response
    db_service = current_app.db_service

    if request.method == 'GET':
        settings, source = mobile_announcements.load_settings(db_service, current_app.config)
        return jsonify({**settings, 'source': source})
    if request.method == 'DELETE':
        mobile_announcements.clear_settings(db_service)
        settings, source = mobile_announcements.load_settings(db_service, current_app.config)
        return jsonify({**settings, 'source': source})

    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({'error': 'A JSON request body is required.'}), 400
    enabled = data.get('enabled', True)
    if not isinstance(enabled, bool):
        return jsonify({'error': 'enabled must be a boolean.'}), 400
    try:
        values = mobile_announcements.clean_fields(data)
    except (TypeError, ValueError) as error:
        return jsonify({'error': str(error)}), 400
    settings = {'enabled': enabled, **values}
    if enabled:
        error = mobile_announcements.publish_error(settings)
        if error:
            return jsonify({'error': error}), 400
    mobile_announcements.save_settings(db_service, settings)
    return jsonify({**settings, 'source': 'database'})


@bp.route('/api/mobile/v1/admin/usage')
def mobile_usage_api():
    _, error_response = require_admin_api()
    if error_response:
        return error_response

    db_service = current_app.db_service
    now = datetime.now(UTC)
    if not db_service.is_postgres():
        now = now.replace(tzinfo=None)
    cutoffs = (
        now - timedelta(hours=24),
        now - timedelta(days=7),
        now - timedelta(days=30),
    )
    cursor = db_service.execute(
        """
        SELECT
            COUNT(*) AS total_installations,
            COALESCE(SUM(CASE WHEN last_seen >= ? THEN 1 ELSE 0 END), 0)
                AS active_installations_24h,
            COALESCE(SUM(CASE WHEN last_seen >= ? THEN 1 ELSE 0 END), 0)
                AS active_installations_7d,
            COALESCE(SUM(CASE WHEN last_seen >= ? THEN 1 ELSE 0 END), 0)
                AS active_installations_30d,
            COALESCE(SUM(launch_count), 0) AS app_opens
        FROM mobile_install_usage
        """,
        cutoffs,
    )
    row = cursor.fetchone()
    cursor.close()
    if row is None:
        raise RuntimeError('The mobile usage query returned no aggregate row.')
    return jsonify({
        'tracked_installations': int(row['total_installations']),
        'active_installations_24h': int(row['active_installations_24h']),
        'active_installations_7d': int(row['active_installations_7d']),
        'active_installations_30d': int(row['active_installations_30d']),
        'app_opens': int(row['app_opens']),
    })
