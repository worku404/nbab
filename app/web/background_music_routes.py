"""Background music endpoints for the reader."""

import os

from flask import current_app, jsonify, send_file, url_for

from app.services.background_music import (
    BACKGROUND_MUSIC_CONTENT_TYPE,
    BACKGROUND_MUSIC_OBJECT_KEY,
)
from app.services.storage import StorageConfigurationError, StorageOperationError
from app.web import bp


@bp.route('/api/reader/background-music')
def background_music_url():
    if current_app.config['PDF_RUNTIME'] == 'local':
        asset_path = current_app.config['BACKGROUND_MUSIC_PATH']
        if not os.path.isfile(asset_path):
            return jsonify({
                'error': 'Background music file is missing from the local audio directory.',
                'code': 'BACKGROUND_MUSIC_MISSING',
            }), 503
        return jsonify({'url': url_for('main.background_music_file')}), 200

    try:
        if not current_app.storage_service.object_exists(BACKGROUND_MUSIC_OBJECT_KEY):
            return jsonify({
                'error': 'Background music is not uploaded to B2. Run `python -m worker.upload_background_music` after configuring B2 credentials.',
                'code': 'BACKGROUND_MUSIC_MISSING',
            }), 503
        signed_url = current_app.storage_service.create_presigned_download_url(
            BACKGROUND_MUSIC_OBJECT_KEY, expires_in=3600
        )
    except (StorageConfigurationError, StorageOperationError) as error:
        return jsonify({'error': str(error), 'code': error.code}), 503
    return jsonify({'url': signed_url}), 200


@bp.route('/api/reader/background-music/file')
def background_music_file():
    if current_app.config['PDF_RUNTIME'] != 'local':
        return jsonify({'error': 'Local background music route is unavailable in remote runtime.'}), 404
    asset_path = current_app.config['BACKGROUND_MUSIC_PATH']
    if not os.path.isfile(asset_path):
        return jsonify({
            'error': 'Background music file is missing from the local audio directory.',
            'code': 'BACKGROUND_MUSIC_MISSING',
        }), 503
    response = send_file(
        asset_path,
        mimetype=BACKGROUND_MUSIC_CONTENT_TYPE,
        conditional=True,
        max_age=3600,
    )
    response.headers['Accept-Ranges'] = 'bytes'
    return response
