from __future__ import annotations


def _login(client, username: str) -> None:
    with client.session_transaction() as session:
        session["username"] = username


def _book_slugs(app) -> list[str]:
    with app.app_context():
        return [book["slug"] for book in app.book_service.get_all_books()]


def test_library_renders_one_bookcase_with_two_unlabeled_rows(client):
    response = client.get("/books?lang=en")

    assert response.status_code == 200
    html = response.data.decode("utf-8")
    assert 'data-library-design="walnut"' in html
    assert 'id="library-design-select"' in html
    assert 'class="library-edit-tools" hidden' in html
    assert 'data-shelf-id="1"' in html
    assert 'data-shelf-id="2"' in html
    assert 'data-account-managed="false"' in html
    assert 'class="library-bookcase"' in html
    assert "Shelf 1" not in html
    assert "Shelf 2" not in html
    assert "Move selected to" not in html
    assert "Add shelf" not in html
    assert "Move books" not in html
    assert "/books/the-48-laws-of-power" in html


def test_guests_can_drag_between_the_two_shelves_but_cannot_save_design(client):
    page = client.get("/books?lang=en")
    html = page.data.decode("utf-8")
    assert 'data-account-managed="false"' in html
    assert 'class="library-book-drag-handle"' in html
    assert "Shelf design" in html
    assert "Changing the design requires Pro" in html

    assert client.post(
        "/api/library/move",
        json={"book_slugs": ["the-48-laws-of-power"], "shelf_id": 2},
    ).status_code == 401
    assert client.post(
        "/api/library/design", json={"design_id": "ivory"}
    ).status_code == 401


def test_standard_users_can_move_books_but_design_changes_are_pro_only(app):
    with app.app_context():
        assert app.user_service.create_user("library_standard", "password")

    client = app.test_client()
    _login(client, "library_standard")
    slug = _book_slugs(app)[0]

    moved_to_second = client.post(
        "/api/library/move",
        json={"book_slugs": [slug], "shelf_id": 2},
    )
    assert moved_to_second.status_code == 200

    moved_back = client.post(
        "/api/library/move",
        json={"book_slugs": [slug], "shelf_id": 1},
    )
    assert moved_back.status_code == 200

    locked_design = client.post(
        "/api/library/design", json={"design_id": "ivory"}
    )
    assert locked_design.status_code == 403
    assert locked_design.get_json()["pro_required"] is True

    assert client.post(
        "/api/library/move",
        json={"book_slugs": [slug], "shelf_id": 3},
    ).status_code == 400
    assert client.post(
        "/api/library/move",
        json={"book_slugs": ["not-a-book"], "shelf_id": 1},
    ).status_code == 400
    assert client.post("/api/library/shelves", json={}).status_code == 404
    assert client.post(
        "/api/library/reorder",
        json={"book_slug": slug, "direction": "down"},
    ).status_code == 404


def test_pro_users_can_change_design_and_move_books_between_fixed_rows(app):
    with app.app_context():
        assert app.user_service.create_user("library_pro", "password")
        assert app.pro_service.grant_pro("library_pro", granted_by="staff")

    client = app.test_client()
    _login(client, "library_pro")
    slug = _book_slugs(app)[0]

    design = client.post("/api/library/design", json={"design_id": "ivory"})
    assert design.status_code == 200
    assert design.get_json()["design_id"] == "ivory"

    moved = client.post(
        "/api/library/move",
        json={"book_slugs": [slug], "shelf_id": 2},
    )
    assert moved.status_code == 200
    assert client.post("/api/library/shelves", json={}).status_code == 404
    assert client.post(
        "/api/library/reorder",
        json={"book_slug": slug, "direction": "down"},
    ).status_code == 404


def test_legacy_extra_shelf_books_are_preserved_in_first_row_after_downgrade(app):
    with app.app_context():
        assert app.user_service.create_user("library_downgrade", "password")
        assert app.pro_service.grant_pro("library_downgrade", granted_by="staff")

    slugs = _book_slugs(app)
    assert len(slugs) >= 3
    with app.app_context():
        app.library_service.repository.save("library_downgrade", {
            "design_id": "ivory",
            "shelves": [
                {"id": 1, "name": "Shelf 1"},
                {"id": 2, "name": "Shelf 2"},
                {"id": 3, "name": "Shelf 3"},
                {"id": 4, "name": "Shelf 4"},
            ],
            "books": {
                slugs[0]: {"shelf_id": 1, "position": 0},
                slugs[1]: {"shelf_id": 3, "position": 1},
                slugs[2]: {"shelf_id": 4, "position": 0},
            },
        })
        assert app.pro_service.revoke_pro("library_downgrade")
        layout = app.library_service.get_layout("library_downgrade", slugs)

    assert [shelf["id"] for shelf in layout["shelves"]] == [1, 2]
    assert layout["books"][slugs[1]] == {"shelf_id": 1, "position": 1}
    assert layout["books"][slugs[2]] == {"shelf_id": 1, "position": 2}

    client = app.test_client()
    _login(client, "library_downgrade")
    html = client.get("/books?lang=en").data.decode("utf-8")
    assert 'data-library-design="walnut"' in html
    assert 'data-shelf-id="3"' not in html
    assert 'data-shelf-id="4"' not in html

    with app.app_context():
        assert app.pro_service.grant_pro("library_downgrade", granted_by="staff")
    pro_client = app.test_client()
    _login(pro_client, "library_downgrade")
    pro_html = pro_client.get("/books?lang=en").data.decode("utf-8")
    assert 'data-library-design="ivory"' in pro_html
