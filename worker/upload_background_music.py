"""Upload the reader's background soundtrack to the configured B2 bucket."""

from __future__ import annotations

from pathlib import Path

from dotenv import load_dotenv

from app.services.background_music import (
    BACKGROUND_MUSIC_CONTENT_TYPE,
    BACKGROUND_MUSIC_FILENAME,
    BACKGROUND_MUSIC_OBJECT_KEY,
)
from app.services.storage import B2StorageService


def main() -> int:
    project_root = Path(__file__).resolve().parents[1]
    load_dotenv(project_root / ".env")

    audio_path = project_root / "audio" / BACKGROUND_MUSIC_FILENAME
    if not audio_path.is_file():
        raise FileNotFoundError(f"Background music source file does not exist: {audio_path}")

    audio_bytes = audio_path.read_bytes()
    if len(audio_bytes) < 4 or not audio_bytes.startswith(b"OggS"):
        raise ValueError(f"Background music is not a valid Ogg/Opus file: {audio_path}")

    storage = B2StorageService()
    storage.upload_bytes(
        BACKGROUND_MUSIC_OBJECT_KEY,
        audio_bytes,
        BACKGROUND_MUSIC_CONTENT_TYPE,
    )
    print(f"Uploaded background music to B2 object {BACKGROUND_MUSIC_OBJECT_KEY}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
