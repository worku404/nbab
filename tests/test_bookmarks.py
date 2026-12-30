from __future__ import annotations


def _login(client, username: str) -> None:
    with client.session_transaction() as session:
        session['username'] = username


def test_pro_user_can_list_add_and_remove_bookmarks(app):
    with app.app_context():
        app.user_service.create_user('reader_pro', 'password')
        app.pro_service.grant_pro('reader_pro', granted_by='staff')

    client = app.test_client()
    _login(client, 'reader_pro')
    base = '/api/books/the-48-laws-of-power/bookmarks'

    assert client.get('/api/bookmarks?lang=en').get_json() == {'bookmarks': []}

    assert client.get(base).get_json() == {
        'book_slug': 'the-48-laws-of-power',
        'chapter_ids': [],
    }

    added = client.put(f'{base}/1')
    assert added.status_code == 200
    assert added.get_json()['bookmarked'] is True
    assert client.put(f'{base}/1').get_json()['bookmarked'] is True
    assert client.get(base).get_json()['chapter_ids'] == [1]
    saved = client.get('/api/bookmarks?lang=en').get_json()['bookmarks']
    assert saved == [{
        'book_slug': 'the-48-laws-of-power',
        'book_title': 'The 48 Laws of Power',
        'chapter_id': 1,
        'chapter_label': 'Law 1',
        'chapter_title': 'NEVER OUTSHINE THE MASTER',
        'available': True,
    }]

    removed = client.delete(f'{base}/1')
    assert removed.status_code == 200
    assert removed.get_json()['bookmarked'] is False
    assert client.get(base).get_json()['chapter_ids'] == []

    reader_page = client.get('/books/the-48-laws-of-power/read?lang=en')
    assert reader_page.status_code == 200
    assert b'data-bookmarks-enabled="true"' in reader_page.data
    assert b'id="like-btn"' not in reader_page.data
    assert client.post(
        '/api/books/the-48-laws-of-power/chapters/1/like'
    ).status_code == 404


def test_bookmarks_api_returns_all_saved_chapters_for_mobile(app):
    with app.app_context():
        app.user_service.create_user('mobile_reader', 'password')
        app.pro_service.grant_pro('mobile_reader', granted_by='staff')
        for chapter_id in (1, 2, 3):
            app.bookmark_service.add(
                'mobile_reader', 'the-48-laws-of-power', chapter_id
            )

    client = app.test_client()
    _login(client, 'mobile_reader')
    response = client.get('/api/bookmarks?lang=en')

    assert response.status_code == 200
    bookmarks = response.get_json()['bookmarks']
    assert {item['chapter_id'] for item in bookmarks} == {1, 2, 3}
    assert all(item['book_slug'] == 'the-48-laws-of-power' for item in bookmarks)
    assert all(item['available'] for item in bookmarks)


def test_bookmarks_require_login_and_pro_and_validate_chapter(app):
    base = '/api/books/the-48-laws-of-power/bookmarks'
    client = app.test_client()
    assert client.get(base).status_code == 401
    assert client.get('/api/bookmarks').status_code == 401

    with app.app_context():
        app.user_service.create_user('standard_reader', 'password')
        app.user_service.create_user('reader_pro', 'password')
        app.pro_service.grant_pro('reader_pro', granted_by='staff')

    with client.session_transaction() as session:
        session['username'] = 'standard_reader'
    assert client.get(base).status_code == 403
    assert client.get('/api/bookmarks').status_code == 403
    assert client.put(f'{base}/1').status_code == 403
    reader_page = client.get('/books/the-48-laws-of-power/read?lang=en')
    assert reader_page.status_code == 200
    assert b'data-bookmarks-enabled="false"' in reader_page.data

    with client.session_transaction() as session:
        session['username'] = 'reader_pro'
    invalid_chapter = client.put(f'{base}/999999')
    assert invalid_chapter.status_code == 404
    assert client.get('/api/bookmarks?lang=fr').status_code == 400


def test_pro_bookmarks_page_lists_saved_chapters_and_links_to_reader(app):
    with app.app_context():
        app.user_service.create_user('reader_pro', 'password')
        app.pro_service.grant_pro('reader_pro', granted_by='staff')
        app.bookmark_service.add('reader_pro', 'the-48-laws-of-power', 1)

    client = app.test_client()
    _login(client, 'reader_pro')
    response = client.get('/bookmarks?lang=en')

    assert response.status_code == 200
    assert b'My Bookmarks' in response.data
    assert b'NEVER OUTSHINE THE MASTER' in response.data
    assert b'/books/the-48-laws-of-power/read?chapter=1&amp;lang=en' in response.data
    assert b'/api/books/the-48-laws-of-power/bookmarks/1' in response.data


def test_bookmarks_page_redirects_non_pro_users_to_pro_comparison(app):
    with app.app_context():
        app.user_service.create_user('standard_reader', 'password')

    client = app.test_client()
    _login(client, 'standard_reader')
    response = client.get('/bookmarks')

    assert response.status_code == 302
    assert response.headers['Location'].endswith('/pro')

