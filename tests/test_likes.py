from app.services.likes import LikesService


def test_book_likes_are_user_scoped_and_keep_an_aggregate(app):
    with app.app_context():
        tables = {
            row['name']
            for row in app.db_service.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert 'chapter_likes' not in tables
        assert 'user_chapter_likes' not in tables

        app.user_service.create_user("book-reader-a", "pass")
        app.user_service.create_user("book-reader-b", "pass")
        service = app.likes_service

        count, liked = service.toggle_book_like("book-reader-a", "sample-book")
        assert (count, liked) == (1, True)
        assert service.has_liked_book("book-reader-a", "sample-book")
        assert not service.has_liked_book("book-reader-b", "sample-book")

        count, liked = service.toggle_book_like("book-reader-b", "sample-book")
        assert (count, liked) == (2, True)
        assert service.get_all_book_likes()["sample-book"] == 2

        count, liked = service.toggle_book_like("book-reader-a", "sample-book")
        assert (count, liked) == (1, False)
        assert service.get_book_likes("sample-book") == 1
