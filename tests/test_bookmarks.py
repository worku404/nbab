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

    assert client.get(base).get_json() == {
        'book_slug': 'the-48-laws-of-power',
        'chapter_ids': [],
    }

    added = client.put(f'{base}/1')
    assert added.status_code == 200
    assert added.get_json()['bookmarked'] is True
    assert client.put(f'{base}/1').get_json()['bookmarked'] is True
    assert client.get(base).get_json()['chapter_ids'] == [1]

    removed = client.delete(f'{base}/1')
    assert removed.status_code == 200
    assert removed.get_json()['bookmarked'] is False
    assert client.get(base).get_json()['chapter_ids'] == []

    reader_page = client.get('/books/the-48-laws-of-power/read?lang=en')
    assert reader_page.status_code == 200
    assert b'data-bookmarks-enabled="true"' in reader_page.data


def test_bookmarks_require_login_and_pro_and_validate_chapter(app):
    base = '/api/books/the-48-laws-of-power/bookmarks'
    client = app.test_client()
    assert client.get(base).status_code == 401

    with app.app_context():
        app.user_service.create_user('standard_reader', 'password')
        app.user_service.create_user('reader_pro', 'password')
        app.pro_service.grant_pro('reader_pro', granted_by='staff')

    with client.session_transaction() as session:
        session['username'] = 'standard_reader'
    assert client.get(base).status_code == 403
    assert client.put(f'{base}/1').status_code == 403
    reader_page = client.get('/books/the-48-laws-of-power/read?lang=en')
    assert reader_page.status_code == 200
    assert b'data-bookmarks-enabled="false"' in reader_page.data

    with client.session_transaction() as session:
        session['username'] = 'reader_pro'
    invalid_chapter = client.put(f'{base}/999999')
    assert invalid_chapter.status_code == 404

