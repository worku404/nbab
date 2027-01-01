import io
import json
import os
import tempfile
import pytest
from PIL import Image

from app.services.books import BookService, BookValidationError, calculate_reading_seconds, format_reading_time
from app.services.markdown_renderer import render_markdown


def test_markdown_renderer_callouts_details_and_strikethrough():
    source = (
        "### Heading\n\n"
        "~~old~~ **new**\n\n"
        "> [!NOTE]\n"
        "> Important insight here.\n\n"
        "<details>\n"
        "<summary>Check</summary>\n\n"
        "**Answer:** Yes.\n"
        "</details>\n"
    )
    html = str(render_markdown(source))
    assert "<h3>Heading</h3>" in html
    assert "<del>old</del>" in html
    assert 'class="callout callout-note"' in html
    assert 'class="callout-title callout-title-note">NOTE</p>' in html
    assert "<details" in html and "<summary>Check</summary>" in html
    assert "<strong>Answer:</strong>" in html


def test_markdown_renderer_converts_adjacent_callouts_and_skips_fenced_examples():
    source = (
        "> [!TIP] Practical advice.\n"
        "> Keep this short.\n"
        "> [!note]+ More context.\n"
        "> This is the note body.\n\n"
        "```markdown\n"
        "> [!WARNING]\n"
        "> This is an example, not a callout.\n"
        "```\n"
        "> ```markdown\n"
        "> [!CAUTION]\n"
        "> ```\n"
    )

    html = str(render_markdown(source))

    assert html.count('class="callout callout-tip"') == 1
    assert html.count('class="callout callout-note"') == 1
    assert 'class="callout-title callout-title-tip">TIP</p>' in html
    assert 'class="callout-title callout-title-note">NOTE</p>' in html
    assert "[!WARNING]" in html
    assert "[!CAUTION]" in html
    assert 'class="callout callout-warning"' not in html
    assert 'class="callout callout-caution"' not in html


def test_markdown_renderer_rejects_none_and_strips_script():
    with pytest.raises(ValueError, match="cannot be None"):
        render_markdown(None)

    dirty = "Hello <script>alert(1)</script> world"
    clean = str(render_markdown(dirty))
    assert "<script>" not in clean


def test_markdown_renderer_fenced_code_inside_blockquote():
    source = (
        "> *Text in figure:*\n"
        "> ```nginx\n"
        "> # upstream for Daphne\n"
        "> upstream daphne {\n"
        ">     server daphne:9001;\n"
        "> }\n"
        "> ```\n"
    )
    html = str(render_markdown(source))
    assert "<blockquote>" in html
    assert '<pre><code class="language-nginx">' in html
    assert "# upstream for Daphne" in html
    assert "<h1>" not in html


def test_markdown_renderer_top_level_fence_with_gt_not_treated_as_blockquote():
    source = (
        "```text\n"
        "> ```nested\n"
        "> hello\n"
        "```\n"
    )
    html = str(render_markdown(source))
    assert "<blockquote>" not in html
    assert '<pre><code class="language-text">' in html


def test_calculate_reading_seconds_and_formatting():
    text_200 = " ".join(["word"] * 200)
    wc, secs = calculate_reading_seconds(text_200)
    assert wc == 200
    assert secs == 60
    assert format_reading_time(secs, 'en') == "1 min"
    assert format_reading_time(secs, 'am') == "1 ደቂቃ"
    assert format_reading_time(3720, 'en') == "1h 2m"


def test_book_service_fails_loudly_on_missing_dir_or_bad_manifest():
    with pytest.raises(BookValidationError):
        BookService("")

    svc = BookService("Z:/nonexistent_books_dir_12345")
    with pytest.raises(FileNotFoundError):
        svc.get_all_books()

    with tempfile.TemporaryDirectory() as tmp:
        bad_book = os.path.join(tmp, "bad-book")
        os.makedirs(bad_book)
        with open(os.path.join(bad_book, "book.json"), "w", encoding="utf-8") as f:
            json.dump({"slug": "bad-book"}, f)  # missing required fields
        bad_svc = BookService(tmp)
        with pytest.raises(BookValidationError, match="Missing required field"):
            bad_svc.get_all_books()


def test_books_catalog_pagination_and_details(client):
    resp = client.get('/books')
    assert resp.status_code == 200
    html = resp.data.decode('utf-8')
    assert '48ቱ የሥልጣን ሕጎች' in html
    assert 'ሰዎችን የመያዝና የማሳመን ጥበብ' in html
    assert '/books/how-to-win-friends-and-influence-people/cover?size=thumb&amp;v=' in html
    assert 'fonts.googleapis.com' not in html

    detail = client.get('/books/how-to-win-friends-and-influence-people')
    assert detail.status_code == 200
    d_html = detail.data.decode('utf-8')
    assert 'ዴል ካርኔጊ' in d_html
    assert 'Start Reading' in d_html

    missing = client.get('/books/does-not-exist')
    assert missing.status_code == 404


def test_static_book_covers_are_resized_and_cacheable(client):
    from app.web.helpers import _book_cover_url

    slug = 'rich-dad-poor-dad'
    with client.application.test_request_context():
        book = client.application.book_service.get_book(slug)
        cover_url = _book_cover_url(book, 'thumb')

    cover = client.get(cover_url)
    assert cover.status_code == 200
    assert cover.mimetype == 'image/webp'
    assert 'immutable' in cover.headers['Cache-Control']
    with Image.open(io.BytesIO(cover.data)) as optimized:
        assert optimized.width <= 240
        assert optimized.height <= 320

    unversioned = client.get('/static/css/style.css')
    assert 'max-age=3600' in unversioned.headers['Cache-Control']

    home_html = client.get('/').data.decode('utf-8')
    assert 'rel="preload" as="image"' in home_html
    assert 'loading="eager" fetchpriority="high"' in home_html


def test_reader_renders_initial_chapter_and_pager_server_side(client):
    response = client.get('/books/the-48-laws-of-power/read?chapter=2&lang=en')
    assert response.status_code == 200
    html = response.data.decode('utf-8')
    assert 'data-rendered-language="en"' in html
    previous_target_start = html.index('id="prev-law-target"')
    previous_target_end = html.index('</span>', previous_target_start)
    next_target_start = html.index('id="next-law-target"')
    next_target_end = html.index('</span>', next_target_start)
    assert html[previous_target_start:previous_target_end].endswith('1')
    assert html[next_target_start:next_target_end].endswith('3')
    assert 'fonts.googleapis.com' not in html


def test_enrollment_continue_recent_and_book_likes_flow(client):
    # Unauthenticated book like fails with 401
    unauth_like = client.post('/api/books/how-to-win-friends-and-influence-people/like')
    assert unauth_like.status_code == 401

    # Register user
    reg = client.post('/api/auth/register', json={'username': 'reader1', 'password': 'secret'})
    assert reg.status_code == 200

    # Before enrolling: detail page offers Start Reading
    before = client.get('/books/how-to-win-friends-and-influence-people').data.decode('utf-8')
    assert 'ንባብ ጀምር' in before

    # Enroll via POST -> redirects to reader
    enr = client.post('/books/how-to-win-friends-and-influence-people/enroll')
    assert enr.status_code == 302
    assert '/books/how-to-win-friends-and-influence-people/read' in enr.headers['Location']

    # After enrolling: detail page offers Continue (ንባብ ቀጥል) and enrolled count = 1
    after = client.get('/books/how-to-win-friends-and-influence-people').data.decode('utf-8')
    assert 'ንባብ ቀጥል' in after

    # Toggle book-level like
    like_on = client.post('/api/books/how-to-win-friends-and-influence-people/like')
    assert like_on.status_code == 200
    assert json.loads(like_on.data) == {'likes': 1, 'liked': True}

    like_off = client.post('/api/books/how-to-win-friends-and-influence-people/like')
    assert like_off.status_code == 200
    assert json.loads(like_off.data) == {'likes': 0, 'liked': False}

    # Complete chapter 1 and check Home page shows it in recent books with progress
    comp = client.post(
        '/api/books/how-to-win-friends-and-influence-people/progress/complete',
        json={'chapter_id': 1}
    )
    assert comp.status_code == 200
    assert 1 in json.loads(comp.data)['completed_chapters']

    home_html = client.get('/').data.decode('utf-8')
    assert 'Continue reading' in home_html
    assert '1/30 · 3%' in home_html


def test_auto_discovers_new_numbered_markdown_chapters_and_rejects_duplicates():
    with tempfile.TemporaryDirectory() as tmp:
        bdir = os.path.join(tmp, "sample-book")
        am_dir = os.path.join(bdir, "am")
        os.makedirs(am_dir)
        with open(os.path.join(bdir, "book.json"), "w", encoding="utf-8") as f:
            json.dump({
                "slug": "sample-book",
                "title_en": "Sample Book",
                "title_am": "ናሙና",
                "format": "markdown",
                "languages": ["am"],
                "chapters_am": []
            }, f)
        with open(os.path.join(am_dir, "01-First.md"), "w", encoding="utf-8") as f:
            f.write("### Intro Heading\n\n" + " ".join(["word"] * 200))
        with open(os.path.join(am_dir, "02-Second.md"), "w", encoding="utf-8") as f:
            f.write("Body without heading")

        svc = BookService(tmp)
        book = svc.get_book("sample-book")
        assert book is not None
        assert len(book["chapters_am"]) == 2
        assert book["chapters_am"][0]["title"] == "Intro Heading"
        assert book["chapters_am"][1]["title"] == "Second"
        assert book["stats"]["am"]["chapter_count"] == 2

        # Duplicate chapter number must fail loudly
        with open(os.path.join(am_dir, "02-Duplicate.md"), "w", encoding="utf-8") as f:
            f.write("Duplicate")
        dup_svc = BookService(tmp)
        with pytest.raises(BookValidationError, match="Duplicate chapter number"):
            dup_svc.get_all_books()


def test_markdown_book_reader_and_explicit_language_notice(client):
    resp = client.get('/books/how-to-win-friends-and-influence-people/read?chapter=1')
    assert resp.status_code == 200
    html = resp.data.decode('utf-8')
    assert 'callout callout-note' in html
    assert '<details' in html
    assert 'reader-home-btn' in html

    # An unavailable language is reported explicitly instead of silently substituted.
    api_en = client.get('/api/books/how-to-win-friends-and-influence-people/chapters/1?lang=en')
    assert api_en.status_code == 404
    data = json.loads(api_en.data)
    assert data['code'] == 'LANGUAGE_UNAVAILABLE'
    assert data['available_languages'] == ['am']


def test_rich_dad_poor_dad_wired_end_to_end(client):
    catalog_html = client.get('/books').data.decode('utf-8')
    assert 'ሀብታም አባት፣ ድሃ አባት' in catalog_html
    assert '/books/rich-dad-poor-dad/cover?size=thumb&amp;v=' in catalog_html

    detail = client.get('/books/rich-dad-poor-dad')
    assert detail.status_code == 200
    detail_html = detail.data.decode('utf-8')
    assert 'ሮበርት ቲ. ኪዮሳኪ' in detail_html

    cover = client.get('/books/rich-dad-poor-dad/cover?size=thumb')
    assert cover.status_code == 200
    assert cover.mimetype == 'image/webp'

    reader = client.get('/books/rich-dad-poor-dad/read?chapter=1')
    assert reader.status_code == 200
    assert 'ምዕራፍ አንድ፡ ሀብታም አባት፣ ድሃ አባት' in reader.data.decode('utf-8')

    api_last = client.get('/api/books/rich-dad-poor-dad/chapters/9?lang=am')
    assert api_last.status_code == 200
    assert json.loads(api_last.data)['id'] == 9
