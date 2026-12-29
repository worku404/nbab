import pytest
import json

def test_home_page_renders_with_visitor_cookie(client):
    response = client.get('/')
    assert response.status_code == 200
    cookie_header = response.headers.get('Set-Cookie')
    assert cookie_header is not None
    assert 'visitor_id=' in cookie_header

    html = response.data.decode('utf-8')
    assert '48ቱ የሥልጣን ሕጎች' in html
    assert 'Log in to save progress' in html

def test_android_app_download_link_matches_authentication_state(client):
    apk_url = 'https://github.com/worku404/nbab/releases/download/v0.1.0/Nebab-v0.1.0-arm64.apk'

    guest_html = client.get('/').data.decode('utf-8')
    assert guest_html.count(apk_url) == 2
    assert 'Download Android app (APK)' in guest_html

    registration = client.post(
        '/api/auth/register',
        json={'username': 'appdownloaduser', 'password': 'test-password'},
    )
    assert registration.status_code == 200

    signed_in_html = client.get('/').data.decode('utf-8')
    assert signed_in_html.count(apk_url) == 1
    download_link = signed_in_html.index('class="account-menu-item android-app-link"')
    logout_button = signed_in_html.index('id="platform-logout-btn"')
    assert download_link < logout_button


def test_reader_page_renders_default_law(client):
    response = client.get('/books/the-48-laws-of-power/read')
    assert response.status_code == 200
    html = response.data.decode('utf-8')
    assert 'Law 1' in html or 'ሕግ 1' in html
    assert 'የሙከራ ርዕስ 1' in html
    assert 'reader-home-btn' in html

def test_deep_linking_law_parameter(client):
    # Legacy /?law=2 deep link redirects cleanly to the unified reader
    response = client.get('/?law=2', follow_redirects=True)
    assert response.status_code == 200
    html = response.data.decode('utf-8')
    assert 'Law 2' in html or 'ሕግ 2' in html
    assert 'የሙከራ ርዕስ 2' in html

def test_invalid_law_parameter_fallbacks(client):
    # Invalid string parameter defaults to chapter 1 in reader
    response = client.get('/books/the-48-laws-of-power/read?law=invalid')
    assert response.status_code == 200
    html = response.data.decode('utf-8')
    assert 'Law 1' in html or 'ሕግ 1' in html

    # Out of bounds parameter defaults to chapter 1
    response = client.get('/books/the-48-laws-of-power/read?law=100')
    assert response.status_code == 200
    html = response.data.decode('utf-8')
    assert 'Law 1' in html or 'ሕግ 1' in html

def test_chapter_api_keeps_reading_seconds(client):
    response = client.get('/api/books/the-48-laws-of-power/chapters/1')
    assert response.status_code == 200
    data = json.loads(response.data)
    assert data['reading_seconds'] > 0

def test_user_registration_and_login_flow(client):
    # Register a new user
    reg_data = {'username': 'testuser', 'password': 'mypassword'}
    response = client.post('/api/auth/register', json=reg_data)
    assert response.status_code == 200
    data = json.loads(response.data)
    assert data['username'] == 'testuser'

    # Registering the same user should fail
    response_dup = client.post('/api/auth/register', json=reg_data)
    assert response_dup.status_code == 400
    assert 'ቀድሞ ተመዝግቧል' in json.loads(response_dup.data)['error']

    # Logout
    logout_resp = client.post('/api/auth/logout')
    assert logout_resp.status_code == 200

    # Login with wrong password should fail
    login_wrong = {'username': 'testuser', 'password': 'wrongpassword'}
    response_wrong = client.post('/api/auth/login', json=login_wrong)
    assert response_wrong.status_code == 401
    assert 'የይለፍ ቃል የተሳሳተ' in json.loads(response_wrong.data)['error']

    # Login with non-existent user should fail
    login_nonexistent = {'username': 'stranger', 'password': 'mypassword'}
    response_nonexistent = client.post('/api/auth/login', json=login_nonexistent)
    assert response_nonexistent.status_code == 404
    assert 'አልተመዘገበም' in json.loads(response_nonexistent.data)['error']

    # Login with correct credentials should succeed
    login_data = {'username': 'testuser', 'password': 'mypassword'}
    response_login = client.post('/api/auth/login', json=login_data)
    assert response_login.status_code == 200
    assert json.loads(response_login.data)['username'] == 'testuser'

def test_progress_tracking_api_flow(client):
    # Fetching progress when logged out should fail (401)
    response_unauth = client.get('/api/progress')
    assert response_unauth.status_code == 401

    # Register/Login user
    client.post('/api/auth/register', json={'username': 'proguser', 'password': 'password'})

    # Get progress (should be empty initially)
    prog_resp = client.get('/api/progress')
    assert prog_resp.status_code == 200
    data = json.loads(prog_resp.data)
    assert data['completed_laws'] == []

    # Complete Law 1
    complete_resp = client.post('/api/progress/complete', json={'law_id': 1})
    assert complete_resp.status_code == 200
    complete_data = json.loads(complete_resp.data)
    assert 1 in complete_data['completed_laws']

    # Get updated progress
    prog_resp_updated = client.get('/api/progress')
    assert prog_resp_updated.status_code == 200
    updated_data = json.loads(prog_resp_updated.data)
    assert updated_data['completed_laws'] == [1]

def test_permanent_session_on_auth(client):
    reg = client.post('/api/auth/register', json={'username': 'longtermuser', 'password': 'mypassword'})
    assert reg.status_code == 200
    cookies = reg.headers.getlist('Set-Cookie')
    session_cookie = next((c for c in cookies if c.startswith('session=')), None)
    assert session_cookie is not None
    assert 'Expires=' in session_cookie or 'Max-Age=' in session_cookie

def test_home_page_when_db_offline(client):
    from unittest.mock import patch
    with patch.object(client.application.db_service, 'check_availability', return_value=False):
        response = client.get('/')
        assert response.status_code == 200
        html = response.data.decode('utf-8')
        assert 'db-offline-badge' in html or 'Progress offline' in html
        
        # Verify APIs return 503
        reg_response = client.post('/api/auth/register', json={'username': 'test', 'password': 'pwd'})
        assert reg_response.status_code == 503
        
        login_response = client.post('/api/auth/login', json={'username': 'test', 'password': 'pwd'})
        assert login_response.status_code == 503
        
        progress_response = client.get('/api/progress')
        assert progress_response.status_code == 503


def test_website_icons_and_manifest(client):
    ico = client.get('/favicon.ico')
    assert ico.status_code == 200
    assert 'max-age=31536000' in ico.headers.get('Cache-Control', '')
    ico.close()

    svg = client.get('/static/icons/favicon.svg')
    assert svg.status_code == 200
    svg.close()

    manifest = client.get('/static/site.webmanifest')
    assert manifest.status_code == 200
    data = json.loads(manifest.data)
    assert data['short_name'] == 'ንባብ · Nebab'
    assert len(data['icons']) == 2



