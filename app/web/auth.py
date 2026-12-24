"""Session authentication API routes."""

from __future__ import annotations

from flask import current_app, jsonify, request, session

from app.web import bp


@bp.route('/api/auth/register', methods=['POST'])
def register():
    if not current_app.db_service.check_availability():
        return jsonify({'error': 'የውሂብ ጎታው መስመር ላይ አይደለም። (Database is offline. Registration is temporarily unavailable.)'}), 503
    data = request.get_json() or {}
    username = data.get('username', '').strip()
    password = data.get('password', '')

    if not username or not password:
        return jsonify({'error': 'Username and password are required.'}), 400

    if current_app.user_service.user_exists(username):
        return jsonify({'error': 'ይህ ተጠቃሚ ቀድሞ ተመዝግቧል። እባክዎ ይግቡ። (Username already exists. Please log in.)'}), 400

    success = current_app.user_service.create_user(username, password)
    if success:
        session.permanent = True
        session['username'] = username
        return jsonify({'message': 'Registration successful.', 'username': username}), 200
    return jsonify({'error': 'Failed to create user.'}), 500


@bp.route('/api/auth/login', methods=['POST'])
def login():
    if not current_app.db_service.check_availability():
        return jsonify({'error': 'የውሂብ ጎታው መስመር ላይ አይደለም። (Database is offline. Login is temporarily unavailable.)'}), 503
    data = request.get_json() or {}
    username = data.get('username', '').strip()
    password = data.get('password', '')

    if not username or not password:
        return jsonify({'error': 'Username and password are required.'}), 400

    if not current_app.user_service.user_exists(username):
        return jsonify({'error': 'ይህ ተጠቃሚ አልተመዘገበም። እባክዎ አዲስ አካውንት ይፍጠሩ። (Username does not exist. Please register.)'}), 404

    if current_app.user_service.verify_user(username, password):
        session.permanent = True
        session['username'] = username
        return jsonify({'message': 'Login successful.', 'username': username}), 200
    return jsonify({'error': 'የተጠቃሚ ስም ወይም የይለፍ ቃል የተሳሳተ ነው:: (Incorrect username or password)'}), 401


@bp.route('/api/auth/logout', methods=['POST'])
def logout():
    session.pop('username', None)
    return jsonify({'message': 'Logged out successfully.'}), 200
