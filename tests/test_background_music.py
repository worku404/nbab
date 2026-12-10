from __future__ import annotations

from pathlib import Path


def test_local_background_music_url_serves_range_requests(app, tmp_path: Path) -> None:
    audio_path = tmp_path / "audio1.opus"
    audio_path.write_bytes(b"OggS\x00\x02\x00\x00soundtrack-bytes")
    app.config.update(
        PDF_RUNTIME="local",
        BACKGROUND_MUSIC_PATH=str(audio_path),
    )
    client = app.test_client()

    url_response = client.get("/api/reader/background-music")
    assert url_response.status_code == 200
    asset_url = url_response.get_json()["url"]
    asset_response = client.get(asset_url, headers={"Range": "bytes=0-7"})

    assert asset_response.status_code == 206
    assert asset_response.data == audio_path.read_bytes()[:8]
    assert asset_response.headers["Content-Type"].startswith("audio/ogg")
    assert asset_response.headers["Content-Range"].startswith("bytes 0-7/")


def test_remote_background_music_uses_a_presigned_b2_url(app) -> None:
    class MusicStorage:
        def __init__(self) -> None:
            self.checked_key = ""
            self.signed_key = ""
            self.expires_in = 0

        def object_exists(self, object_key: str) -> bool:
            self.checked_key = object_key
            return True

        def create_presigned_download_url(self, object_key: str, expires_in: int) -> str:
            self.signed_key = object_key
            self.expires_in = expires_in
            return "https://b2.example/audio1.opus?signature=test"

    storage = MusicStorage()
    app.storage_service = storage
    app.config["PDF_RUNTIME"] = "remote"

    response = app.test_client().get("/api/reader/background-music")

    assert response.status_code == 200
    assert response.get_json()["url"].startswith("https://b2.example/")
    assert storage.checked_key == "reader/background-music/audio1.opus"
    assert storage.signed_key == storage.checked_key
    assert storage.expires_in == 3600


def test_missing_background_music_is_reported_without_fallback(app, tmp_path: Path) -> None:
    app.config.update(
        PDF_RUNTIME="local",
        BACKGROUND_MUSIC_PATH=str(tmp_path / "missing.opus"),
    )

    response = app.test_client().get("/api/reader/background-music")

    assert response.status_code == 503
    assert response.get_json()["code"] == "BACKGROUND_MUSIC_MISSING"
