"""Administrator API for inspecting user roles and account activity."""

from flask import current_app, jsonify

from app.admin import bp
from app.admin.auth import require_admin_api


@bp.route('/api/admin/users')
def users_api():
    _, error_response = require_admin_api()
    if error_response:
        return error_response

    cursor = current_app.db_service.execute(
        """
        SELECT
            users.username,
            users.role,
            pro.granted_by AS pro_granted_by,
            pro.granted_at AS pro_granted_at,
            (
                SELECT COUNT(*)
                FROM book_enrollments
                WHERE book_enrollments.username = users.username
            ) AS enrolled_book_count,
            (
                SELECT COUNT(*)
                FROM books
                WHERE books.owner_username = users.username
            ) AS uploaded_book_count,
            (
                SELECT COUNT(*)
                FROM pdf_jobs
                WHERE pdf_jobs.owner_username = users.username
            ) AS pdf_job_count,
            (
                SELECT MAX(last_read_at)
                FROM book_enrollments
                WHERE book_enrollments.username = users.username
            ) AS last_read_at
        FROM users
        LEFT JOIN user_entitlements AS pro
            ON pro.username = users.username AND pro.entitlement_code = ?
        ORDER BY users.username
        """,
        (current_app.pro_service.PRO_ENTITLEMENT,),
    )
    rows = cursor.fetchall()
    cursor.close()

    configured_admins = current_app.user_service.admin_usernames
    users = []
    for row in rows:
        username = str(row['username'])
        database_role = str(row['role'] or 'user')
        role = (
            'admin'
            if database_role == 'admin' or username in configured_admins
            else database_role
        )
        users.append({
            'username': username,
            'role': role,
            'is_pro': row['pro_granted_at'] is not None,
            'pro_granted_by': row['pro_granted_by'],
            'pro_granted_at': str(row['pro_granted_at']) if row['pro_granted_at'] else None,
            'enrolled_book_count': int(row['enrolled_book_count'] or 0),
            'uploaded_book_count': int(row['uploaded_book_count'] or 0),
            'pdf_job_count': int(row['pdf_job_count'] or 0),
            'last_read_at': str(row['last_read_at']) if row['last_read_at'] else None,
        })

    admin_count = sum(user['role'] == 'admin' for user in users)
    pro_count = sum(user['role'] != 'admin' and user['is_pro'] for user in users)
    standard_count = sum(
        user['role'] != 'admin' and not user['is_pro'] for user in users
    )
    return jsonify({
        'users': users,
        'summary': {
            'total_users': len(users),
            'enrolled_users': sum(
                user['enrolled_book_count'] > 0 for user in users
            ),
            'admins': admin_count,
            'pro_users': pro_count,
            'standard_users': standard_count,
        },
    })
