"""The browser must load the workstation even with incorrect OS file associations."""

import mimetypes

import pytest

from krellbot.api.static import serve_asset


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("app.js", "text/javascript"),
        ("chunk.mjs", "text/javascript"),
        ("app.css", "text/css"),
    ],
)
def test_browser_assets_ignore_incorrect_host_mime_types(tmp_path, monkeypatch, name, expected):
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / name).write_bytes(b"/* workstation */")
    monkeypatch.setattr(mimetypes, "guess_type", lambda path: ("text/plain", None))

    response = serve_asset(tmp_path, name)
    assert response.status_code == 200
    assert response.headers["content-type"].split(";")[0] == expected


def test_other_assets_keep_their_detected_media_type(tmp_path, monkeypatch):
    assets = tmp_path / "assets"
    assets.mkdir()
    (assets / "guide.webp").write_bytes(b"image")
    monkeypatch.setattr(mimetypes, "guess_type", lambda path: ("image/webp", None))
    assert serve_asset(tmp_path, "guide.webp").headers["content-type"] == "image/webp"
