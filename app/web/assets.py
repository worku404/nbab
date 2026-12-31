"""Protected cover, inline book asset, and favicon delivery routes."""

from __future__ import annotations

import hashlib
import io
import os
import re
from functools import lru_cache
from html import escape as html_escape
from pathlib import Path

from flask import abort, current_app, make_response, redirect, request, send_file

from app.request_context import viewer_context as _viewer_context
from app.services.image_optimizer import (
    CoverVariant,
    ImageOptimizationError,
    optimize_cover_image,
    optimize_cover_variants,
)
from app.services.storage import StorageConfigurationError, StorageOperationError
from app.web import bp
from app.web.helpers import (
    _apply_asset_cache_headers,
    _cover_variant_key,
    _cover_version,
    _static_cover_path,
    _static_cover_version,
)

_SAFE_ASSET_FILENAME_RE = re.compile(
    r'^[A-Za-z0-9][A-Za-z0-9._-]{0,120}\.(?:webp|png|jpe?g)$', re.IGNORECASE
)


@lru_cache(maxsize=64)
def _optimized_cover_file(
    cover_path: str, modified_ns: int, file_size: int, variant: CoverVariant
) -> bytes:
    del modified_ns, file_size
    return optimize_cover_image(Path(cover_path).read_bytes(), variant)


def _optimized_cover_response(
    image_bytes: bytes, book: dict, variant: CoverVariant
):
    etag = hashlib.sha256(image_bytes).hexdigest()
    response = send_file(
        io.BytesIO(image_bytes),
        mimetype='image/webp',
        download_name=f'cover-{variant}.webp',
        conditional=True,
        etag=etag,
    )
    return _apply_asset_cache_headers(response, book)


def _generated_cover_response(book: dict):
    """Serve a lightweight designed cover when an older draft has no stored cover asset."""
    title = str(book.get('title_en') or book.get('title_am') or book.get('title') or 'Untitled book').strip()
    author = str(book.get('author_en') or book.get('author_am') or '').strip()
    title = html_escape(title[:54] + ('…' if len(title) > 54 else ''), quote=True)
    author = html_escape(author[:48], quote=True)
    svg = f'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 640" role="img" aria-label="Cover for {title}">
<defs><linearGradient id="paper" x1="0" y1="0" x2="1" y2="1"><stop stop-color="#172831"/><stop offset="1" stop-color="#263d49"/></linearGradient></defs>
<rect width="480" height="640" fill="url(#paper)"/><rect x="24" y="24" width="432" height="592" fill="none" stroke="#d9b46b" stroke-opacity=".72"/>
<path d="M64 104h352" stroke="#d9b46b" stroke-opacity=".6"/><text x="64" y="84" fill="#d9b46b" font-family="sans-serif" font-size="15" letter-spacing="4">NEBAB</text>
<text x="64" y="270" fill="#f5f1e8" font-family="serif" font-size="34" font-weight="600">{title}</text>
<text x="64" y="320" fill="#becbd0" font-family="sans-serif" font-size="18">{author}</text>
<path d="M64 548h352" stroke="#d9b46b" stroke-opacity=".6"/></svg>'''
    response = make_response(svg)
    response.mimetype = 'image/svg+xml'
    response.headers['Cache-Control'] = 'private, max-age=60'
    return response


@bp.route('/books/<slug>/cover')
def book_cover(slug):
    _, username, is_admin = _viewer_context()
    book = current_app.book_service.get_book(slug, viewer_username=username, is_admin=is_admin)
    if not book:
        abort(404)

    requested_variant = request.args.get('size', 'display')
    if requested_variant == 'display':
        variant: CoverVariant = 'display'
    elif requested_variant == 'thumb':
        variant = 'thumb'
    else:
        abort(400)

    if book.get('source') == 'database':
        cover_key = book.get('cover_key')
        if not cover_key:
            return _generated_cover_response(book)

        requested_version = request.args.get('v')
        if requested_version and requested_version != _cover_version(str(cover_key)):
            abort(404)

        variant_key = _cover_variant_key(str(cover_key), variant)
        if variant == 'display' and str(cover_key).endswith('-display.webp'):
            variant_key = str(cover_key)
        try:
            storage = current_app.storage_service
            if storage.object_exists(variant_key):
                image_bytes = storage.download_bytes(variant_key)
            else:
                if not storage.object_exists(str(cover_key)):
                    return _generated_cover_response(book)
                source_bytes = storage.download_bytes(str(cover_key))
                if str(cover_key).endswith('-display.webp'):
                    image_bytes = optimize_cover_image(source_bytes, variant)
                    storage.upload_bytes(variant_key, image_bytes, 'image/webp')
                else:
                    # Migrate legacy originals in one read for both page and card sizes.
                    variants = optimize_cover_variants(source_bytes)
                    display_key = _cover_variant_key(str(cover_key), 'display')
                    thumb_key = _cover_variant_key(str(cover_key), 'thumb')
                    if not storage.object_exists(display_key):
                        storage.upload_bytes(
                            display_key, variants['display'], 'image/webp'
                        )
                    if not storage.object_exists(thumb_key):
                        storage.upload_bytes(
                            thumb_key, variants['thumb'], 'image/webp'
                        )
                    image_bytes = variants[variant]
        except ImageOptimizationError as exc:
            current_app.logger.warning('Could not optimize cover for %s: %s', slug, exc)
            return _generated_cover_response(book)
        except (StorageConfigurationError, StorageOperationError) as exc:
            current_app.logger.exception('Could not load cover image for %s', slug)
            abort(503, description=str(exc))
        return _optimized_cover_response(image_bytes, book, variant)

    cover_path = _static_cover_path(book)
    if cover_path:
        requested_version = request.args.get('v')
        if requested_version and requested_version != _static_cover_version(cover_path):
            abort(404)
    else:
        cover_path = current_app.book_service.get_book_cover_file(slug)
    if not cover_path or not os.path.exists(cover_path):
        return _generated_cover_response(book)

    try:
        stat = os.stat(cover_path)
        image_bytes = _optimized_cover_file(
            str(cover_path), stat.st_mtime_ns, stat.st_size, variant
        )
        return _optimized_cover_response(image_bytes, book, variant)
    except ImageOptimizationError:
        current_app.logger.warning('Could not optimize filesystem cover for %s', slug)
        response = send_file(cover_path, conditional=True)
        return _apply_asset_cache_headers(response, book)
    except OSError:
        return _generated_cover_response(book)


@bp.route('/favicon.ico')
def favicon():
    ico_path = os.path.join(current_app.static_folder, 'favicon.ico')
    response = send_file(ico_path, mimetype='image/x-icon', max_age=31536000, conditional=True)
    response.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
    return response


@bp.route('/api/books/<slug>/assets/<path:filename>')
def book_asset(slug, filename):
    db_available, username, is_admin = _viewer_context()
    book = current_app.book_service.get_book(slug, viewer_username=username, is_admin=is_admin)
    if not book:
        abort(404)

    if (
        not filename
        or '/' in filename
        or '\\' in filename
        or '..' in filename
        or not _SAFE_ASSET_FILENAME_RE.match(filename)
    ):
        abort(400)

    asset_slug = book.get('asset_storage_slug') or slug
    object_key = f"books/{asset_slug}/images/{filename}"
    if current_app.config['PDF_RUNTIME'] == 'local':
        asset_path = current_app.storage_service.path_for_key(object_key)
        if not asset_path.is_file():
            abort(404)
        return _apply_asset_cache_headers(send_file(asset_path), book)
    try:
        signed_url = current_app.storage_service.create_presigned_download_url(
            object_key,
            expires_in=3600,
        )
    except (StorageConfigurationError, StorageOperationError):
        abort(503)

    response = make_response(redirect(signed_url, code=302))
    return _apply_asset_cache_headers(response, book)
