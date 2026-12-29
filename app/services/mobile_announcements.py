"""Validation and persistence for announcements displayed by the mobile app."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlparse


SETTING_KEY = 'mobile_announcement'
FIELDS = {
    'id': (80, 'MOBILE_ANNOUNCEMENT_ID'),
    'title_en': (120, 'MOBILE_ANNOUNCEMENT_TITLE_EN'),
    'title_am': (120, 'MOBILE_ANNOUNCEMENT_TITLE_AM'),
    'body_en': (600, 'MOBILE_ANNOUNCEMENT_BODY_EN'),
    'body_am': (600, 'MOBILE_ANNOUNCEMENT_BODY_AM'),
    'action_url': (2048, 'MOBILE_ANNOUNCEMENT_URL'),
}


def clean_fields(values: dict[str, Any]) -> dict[str, str]:
    cleaned = {}
    for field, (max_length, env_key) in FIELDS.items():
        value = values.get(field, '')
        if not isinstance(value, str):
            raise TypeError(f'{env_key} must be a string.')
        value = value.strip()
        if len(value) > max_length:
            raise ValueError(f'{env_key} must be at most {max_length} characters.')
        cleaned[field] = value
    return cleaned


def load_settings(db_service, config) -> tuple[dict, str]:
    if db_service.check_availability():
        cursor = db_service.execute(
            'SELECT setting_value FROM site_settings WHERE setting_key = ?',
            (SETTING_KEY,),
        )
        row = cursor.fetchone()
        cursor.close()
        if row is not None:
            try:
                stored = json.loads(row['setting_value'])
            except (TypeError, json.JSONDecodeError) as error:
                raise RuntimeError('Stored mobile announcement settings are invalid.') from error
            if not isinstance(stored, dict) or not isinstance(stored.get('enabled'), bool):
                raise RuntimeError('Stored mobile announcement settings are invalid.')
            try:
                values = clean_fields(stored)
            except (TypeError, ValueError) as error:
                raise RuntimeError(str(error)) from error
            return {'enabled': stored['enabled'], **values}, 'database'

    environment_values = {
        field: config.get(env_key, '')
        for field, (_, env_key) in FIELDS.items()
    }
    try:
        values = clean_fields(environment_values)
    except (TypeError, ValueError) as error:
        raise RuntimeError(str(error)) from error
    return {'enabled': any(values.values()), **values}, 'environment'


def publish_error(settings: dict) -> str | None:
    if not settings['id']:
        return 'An announcement ID is required.'
    if not (settings['title_en'] or settings['title_am']):
        return 'Provide a title in English or Amharic.'
    if not (settings['body_en'] or settings['body_am']):
        return 'Provide a message in English or Amharic.'
    if settings['action_url']:
        try:
            parsed_url = urlparse(settings['action_url'])
            port = parsed_url.port
            valid_url = (
                parsed_url.scheme == 'https'
                and parsed_url.hostname is not None
                and parsed_url.username is None
                and parsed_url.password is None
                and (port is None or 1 <= port <= 65535)
            )
        except ValueError:
            valid_url = False
        if not valid_url:
            return 'The announcement link must be a valid HTTPS URL.'
    return None


def save_settings(db_service, settings: dict) -> None:
    db_service.execute(
        """
        INSERT INTO site_settings (setting_key, setting_value)
        VALUES (?, ?)
        ON CONFLICT (setting_key) DO UPDATE SET
            setting_value = excluded.setting_value,
            updated_at = CURRENT_TIMESTAMP
        """,
        (SETTING_KEY, json.dumps(settings, ensure_ascii=False, separators=(',', ':'))),
    ).close()
    db_service.commit()


def clear_settings(db_service) -> None:
    db_service.execute(
        'DELETE FROM site_settings WHERE setting_key = ?',
        (SETTING_KEY,),
    ).close()
    db_service.commit()
