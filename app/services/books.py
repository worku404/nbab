import json
import os
import re
from typing import Any, Optional

from app.services.markdown_renderer import render_markdown
from app.services.book_repository import BookAccessPolicy, BookStatus


DEFAULT_BOOK_SLUG = "the-48-laws-of-power"
WORDS_PER_MINUTE = 200


class BookValidationError(ValueError):
    """Raised when a book directory or manifest is invalid."""


def calculate_reading_seconds(content: str) -> tuple[int, int]:
    """Calculates (word_count, total_seconds) at 200 words per minute."""
    words = re.findall(r'\b\w+\b', content)
    word_count = len(words)
    total_seconds = int((word_count / WORDS_PER_MINUTE) * 60)
    return word_count, total_seconds


def format_reading_time(total_seconds: int, lang: str = 'am') -> str:
    """Formats reading duration in seconds into a concise bilingual string."""
    if total_seconds <= 0:
        return "0 ደቂቃ" if lang == 'am' else "0 min"

    total_minutes = max(1, round(total_seconds / 60))
    hours = total_minutes // 60
    minutes = total_minutes % 60

    if lang == 'en':
        if hours > 0 and minutes > 0:
            return f"{hours}h {minutes}m"
        if hours > 0:
            return f"{hours}h"
        return f"{minutes} min"

    if hours > 0 and minutes > 0:
        return f"{hours} ሰዓት {minutes} ደቂቃ"
    if hours > 0:
        return f"{hours} ሰዓት"
    return f"{minutes} ደቂቃ"


class BookService:
    """
    Loads pre-indexed book manifests from books/ and resolves bilingual chapters.
    Supports both JSON-based books (The 48 Laws of Power) and Markdown-folder books.
    """

    def __init__(self, books_dir: str, content_service: Any = None, book_repository: Any = None):
        if not books_dir:
            raise BookValidationError("books_dir is required.")
        self.books_dir = books_dir
        self.content_service = content_service
        self.book_repository = book_repository
        self._books_by_slug: Optional[dict[str, dict[str, Any]]] = None
        self._rendered_cache: dict[tuple[str, str, int], dict[str, Any]] = {}

    def _ensure_loaded(self) -> None:
        if self._books_by_slug is not None:
            return

        if not os.path.isdir(self.books_dir):
            raise FileNotFoundError(f"Books directory not found: {self.books_dir}")

        books: dict[str, dict[str, Any]] = {}
        for entry in sorted(os.listdir(self.books_dir)):
            folder_path = os.path.join(self.books_dir, entry)
            if not os.path.isdir(folder_path):
                continue
            manifest_path = os.path.join(folder_path, "book.json")
            if not os.path.exists(manifest_path):
                continue

            with open(manifest_path, 'r', encoding='utf-8') as f:
                manifest = json.load(f)

            self._validate_manifest(manifest, manifest_path)
            manifest['_folder_path'] = folder_path
            manifest['source'] = 'filesystem'
            manifest['status'] = BookStatus.PUBLIC
            manifest['owner_username'] = None
            if manifest["format"] == "markdown":
                self._sync_markdown_chapters(manifest, folder_path)
            slug = manifest['slug']
            if slug in books:
                raise BookValidationError(f"Duplicate book slug '{slug}' in {manifest_path}")
            books[slug] = manifest

        self._books_by_slug = books

    @staticmethod
    def _extract_markdown_title(content: str, fallback_title: str) -> str:
        m = re.search(r'^#{1,3}\s+(.+)$', content, re.MULTILINE)
        if m:
            heading = m.group(1).strip()
            if heading:
                return heading
        return fallback_title

    @classmethod
    def _sync_markdown_chapters(cls, manifest: dict[str, Any], folder_path: str) -> None:
        """
        Synchronizes ordered numbered markdown chapters (e.g. 01-Title.md) from am/ and en/
        subfolders while reusing precomputed stats from book.json when files match.
        """
        stats = manifest.setdefault('stats', {})
        detected_langs: list[str] = []

        for lang in ('am', 'en'):
            lang_dir = os.path.join(folder_path, lang)
            key = f'chapters_{lang}'
            if not os.path.isdir(lang_dir):
                continue

            md_files = sorted(f for f in os.listdir(lang_dir) if f.lower().endswith('.md'))
            if not md_files:
                continue

            detected_langs.append(lang)
            cached_by_file = {
                c['file']: c for c in manifest.get(key, []) if 'file' in c
            }

            synced: list[dict[str, Any]] = []
            seen_ids: set[int] = set()
            total_wc = 0
            total_secs = 0

            for fname in md_files:
                rel_path = f"{lang}/{fname}"
                stem = os.path.splitext(fname)[0]
                m_prefix = re.match(r'^(\d+)[-_.\s]+(.+)$', stem)
                if not m_prefix:
                    raise BookValidationError(
                        f"Markdown chapter '{rel_path}' in {manifest['slug']} must start with a chapter number (e.g. '01-...md')."
                    )
                chap_id = int(m_prefix.group(1))
                if chap_id in seen_ids:
                    raise BookValidationError(
                        f"Duplicate chapter number {chap_id} in {manifest['slug']}/{lang}/."
                    )
                seen_ids.add(chap_id)

                cached = cached_by_file.get(rel_path)
                if cached and cached.get('id') == chap_id and 'seconds' in cached and 'word_count' in cached:
                    entry = cached
                else:
                    full_path = os.path.join(lang_dir, fname)
                    with open(full_path, 'r', encoding='utf-8') as fp:
                        content = fp.read()
                    wc, secs = calculate_reading_seconds(content)
                    title = cls._extract_markdown_title(content, m_prefix.group(2).strip())
                    entry = {
                        'id': chap_id,
                        'file': rel_path,
                        'title': title,
                        'word_count': wc,
                        'seconds': secs,
                    }

                synced.append(entry)
                total_wc += int(entry['word_count'])
                total_secs += int(entry['seconds'])

            synced.sort(key=lambda c: c['id'])
            manifest[key] = synced
            stats[lang] = {
                'chapter_count': len(synced),
                'total_chapters': len(synced),
                'word_count': total_wc,
                'total_seconds': total_secs,
            }

        if detected_langs:
            manifest['languages'] = detected_langs

    @staticmethod
    def _validate_manifest(manifest: dict[str, Any], path: str) -> None:
        required_fields = ("slug", "title_en", "title_am", "format", "languages")
        for field in required_fields:
            if field not in manifest or not manifest[field]:
                raise BookValidationError(f"Missing required field '{field}' in {path}")

        if manifest["format"] not in ("sections_json", "markdown"):
            raise BookValidationError(
                f"Unsupported book format '{manifest['format']}' in {path}"
            )

    def get_all_books(
        self, viewer_username: Optional[str] = None, is_admin: bool = False
    ) -> list[dict[str, Any]]:
        """Returns all built-in and visible DB books sorted deterministically."""
        self._ensure_loaded()
        assert self._books_by_slug is not None
        combined: dict[str, dict[str, Any]] = dict(self._books_by_slug)

        if self.book_repository is not None and self.book_repository.db_service.check_availability():
            for db_book in self.book_repository.list_books(
                viewer_username=viewer_username, is_admin=is_admin
            ):
                if db_book['slug'] not in combined:
                    combined[db_book['slug']] = db_book

        # Keep flagship 48 Laws first, then alphabetical by title_en
        return sorted(
            combined.values(),
            key=lambda b: (0 if b['slug'] == DEFAULT_BOOK_SLUG else 1, b['title_en'].lower())
        )

    def get_book(
        self, slug: str, viewer_username: Optional[str] = None, is_admin: bool = False
    ) -> Optional[dict[str, Any]]:
        """Returns book manifest by slug if visible to viewer, or None if not found/denied."""
        self._ensure_loaded()
        assert self._books_by_slug is not None
        fs_book = self._books_by_slug.get(slug)
        if fs_book is not None:
            return fs_book

        if self.book_repository is not None and self.book_repository.db_service.check_availability():
            db_book = self.book_repository.get_book(slug)
            if db_book and BookAccessPolicy.can_view(
                db_book, viewer_username=viewer_username, is_admin=is_admin
            ):
                return db_book
        return None

    def get_book_cover_file(self, slug: str) -> Optional[str]:
        """Returns the original cover-page image path inside the book folder if present."""
        book = self.get_book(slug)
        if not book:
            return None
        cover_name = book.get('cover_file')
        if cover_name:
            candidate = os.path.join(book['_folder_path'], cover_name)
            if os.path.exists(candidate):
                return candidate
        for fallback_name in ("cover-page.webp", "cover-page.png", "cover-page.jpg", "cover-page.jpeg"):
            candidate = os.path.join(book['_folder_path'], fallback_name)
            if os.path.exists(candidate):
                return candidate
        return None

    def get_total_seconds(self, book: dict[str, Any], lang: str = 'am') -> int:
        """Returns precomputed reading time in seconds for the language (or primary available)."""
        stats = book.get('stats', {})
        if lang in stats and stats[lang].get('total_seconds', 0) > 0:
            return int(stats[lang]['total_seconds'])
        for available_lang in book.get('languages', []):
            if available_lang in stats and stats[available_lang].get('total_seconds', 0) > 0:
                return int(stats[available_lang]['total_seconds'])
        return 0

    def get_chapter_count(self, book: dict[str, Any], lang: str = 'am') -> int:
        """Returns total navigable chapter count for progress tracking."""
        stats = book.get('stats', {})
        if lang in stats:
            return int(stats[lang].get('total_chapters') or stats[lang].get('chapter_count') or 0)
        for available_lang in book.get('languages', []):
            if available_lang in stats:
                return int(stats[available_lang].get('total_chapters') or stats[available_lang].get('chapter_count') or 0)
        return 0

    def resolve_content_lang(self, book: dict[str, Any], requested_lang: str) -> tuple[str, bool]:
        """
        Resolves the active language for content.
        Returns (resolved_lang, is_exact_match).
        If a book only exists in one language, returns that language with is_exact_match=False
        so the UI can display an explicit notice rather than silently failing.
        """
        languages = book.get('languages', [])
        if requested_lang in languages:
            return requested_lang, True
        return languages[0], False

    def get_chapters_sidebar(
        self, slug: str, viewer_username: Optional[str] = None, is_admin: bool = False
    ) -> list[dict[str, Any]]:
        """
        Returns bilingual chapter list for the reader sidebar:
        [{id, label, label_en, title, title_en}, ...]
        """
        book = self.get_book(slug, viewer_username=viewer_username, is_admin=is_admin)
        if not book:
            return []

        if book.get('source') == 'database' and self.book_repository is not None:
            return self.book_repository.get_chapters_sidebar(slug)

        if book['format'] == 'sections_json':
            sections_am = self.content_service.get_all_sections('am')
            sections_en = self.content_service.get_all_sections('en')
            en_by_id = {s['id']: s for s in sections_en}
            items = []
            for sec_am in sections_am:
                sec_id = sec_am['id']
                sec_en = en_by_id.get(sec_id, {})
                items.append({
                    'id': sec_id,
                    'label': sec_am.get('label', f"Law {sec_id}"),
                    'label_en': sec_en.get('label', f"Law {sec_id}"),
                    'title': sec_am.get('title', ''),
                    'title_en': sec_en.get('title', ''),
                })
            return items

        # Markdown book format
        chapters_am = {c['id']: c for c in book.get('chapters_am', [])}
        chapters_en = {c['id']: c for c in book.get('chapters_en', [])}
        all_ids = sorted(set(chapters_am.keys()) | set(chapters_en.keys()))
        label_am = book.get('chapter_label_am', 'ምዕራፍ')
        label_en = book.get('chapter_label_en', 'Chapter')

        items = []
        for cid in all_ids:
            cam = chapters_am.get(cid, {})
            cen = chapters_en.get(cid, {})
            items.append({
                'id': cid,
                'label': f"{label_am} {cid}",
                'label_en': f"{label_en} {cid}",
                'title': cam.get('title', ''),
                'title_en': cen.get('title', ''),
            })
        return items

    def get_chapter(
        self,
        slug: str,
        chapter_id: int,
        lang: str = 'am',
        viewer_username: Optional[str] = None,
        is_admin: bool = False,
    ) -> Optional[dict[str, Any]]:
        """
        Loads a single chapter for the requested book and language.
        For markdown books, converts Markdown -> sanitized HTML and caches in memory.
        """
        book = self.get_book(slug, viewer_username=viewer_username, is_admin=is_admin)
        if not book:
            return None

        try:
            chapter_id = int(chapter_id)
        except (ValueError, TypeError):
            return None

        resolved_lang, exact_lang = self.resolve_content_lang(book, lang)

        if book.get('source') == 'database' and self.book_repository is not None:
            db_ch = self.book_repository.get_chapter(slug, chapter_id)
            if not db_ch:
                return None
            ch_lang = db_ch['language']
            exact = (ch_lang == lang)
            label_prefix = (
                book.get('chapter_label_en', 'Chapter')
                if ch_lang == 'en'
                else book.get('chapter_label_am', 'ምዕራፍ')
            )
            return {
                'id': db_ch['id'],
                'book_slug': slug,
                'label': f"{label_prefix} {db_ch['id']}",
                'title': db_ch['title'],
                'body': db_ch['body'],
                'body_html': db_ch['body_html'],
                'format': 'markdown',
                'language': ch_lang,
                'exact_language': exact,
                'reading_seconds': db_ch['reading_seconds'],
                'review_note': db_ch.get('review_note', ''),
            }

        if book['format'] == 'sections_json':
            sec = self.content_service.get_section(chapter_id, lang=resolved_lang)
            if not sec:
                return None
            body = sec.get('body', '')
            _, est_seconds = calculate_reading_seconds(body) if body.strip() else (0, 0)
            return {
                'id': sec['id'],
                'book_slug': slug,
                'label': sec.get('label', f"Law {sec['id']}"),
                'title': sec.get('title', ''),
                'body': body,
                'body_html': None,
                'format': 'sections_json',
                'language': resolved_lang,
                'exact_language': exact_lang,
                'reading_seconds': est_seconds,
            }

        # Markdown format
        cache_key = (slug, resolved_lang, chapter_id)
        if cache_key in self._rendered_cache:
            cached = dict(self._rendered_cache[cache_key])
            cached['exact_language'] = exact_lang
            return cached

        chapters_key = 'chapters_en' if resolved_lang == 'en' else 'chapters_am'
        chapter_meta = next(
            (c for c in book.get(chapters_key, []) if c['id'] == chapter_id),
            None
        )
        if not chapter_meta:
            return None

        md_path = os.path.join(book['_folder_path'], chapter_meta['file'])
        if not os.path.exists(md_path):
            raise FileNotFoundError(f"Chapter markdown file missing: {md_path}")

        with open(md_path, 'r', encoding='utf-8') as f:
            raw_md = f.read()

        html_content = str(render_markdown(raw_md))
        label_prefix = book.get('chapter_label_en', 'Chapter') if resolved_lang == 'en' else book.get('chapter_label_am', 'ምዕራፍ')
        reading_seconds = int(chapter_meta.get('seconds') or calculate_reading_seconds(raw_md)[1])

        result = {
            'id': chapter_id,
            'book_slug': slug,
            'label': f"{label_prefix} {chapter_id}",
            'title': chapter_meta.get('title', ''),
            'body': raw_md,
            'body_html': html_content,
            'format': 'markdown',
            'language': resolved_lang,
            'exact_language': exact_lang,
            'reading_seconds': reading_seconds,
        }
        self._rendered_cache[cache_key] = result
        return dict(result)
