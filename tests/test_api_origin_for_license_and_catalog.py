"""Exercise the CLI transport boundary with local fakes only."""

import io
from pathlib import Path

import pytest

from krellbot import cli, tls
from krellbot.application import license_activation


@pytest.fixture
def local_files(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "API_FILE", tmp_path / "api-base")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    return tmp_path


@pytest.mark.parametrize("origin", ["https://worker.invalid", "https://worker.invalid:8443/"])
def test_cli_and_workstation_use_the_same_endpoints(local_files, monkeypatch, origin):
    monkeypatch.setenv("KRELLBOT_API", origin)
    calls = []

    def post(url, payload):
        calls.append(url)
        return {"status": "ok"}

    def get(req, timeout):
        calls.append(req.full_url)
        return io.BytesIO(b"[]")

    monkeypatch.setattr(cli, "post_json", post)
    monkeypatch.setattr(tls, "urlopen", get)
    assert cli.check_license("fixture") == {"status": "ok"}
    assert cli.download_catalog("fixture")
    assert calls == [license_activation.license_url(), license_activation.catalog_url() + "?key=fixture"]
    assert (local_files / ".krellbot" / "catalog.json").read_bytes() == b"[]"


def test_explicit_api_file_keeps_its_prefix_and_fallback_order(local_files, monkeypatch):
    cli.API_FILE.write_text("https://secondary.invalid/custom/api/\n", encoding="utf-8")
    monkeypatch.setenv("KRELLBOT_API", "https://krellbot.dev/")
    assert cli.api_bases() == [
        "https://krellbot.dev/api",
        "https://secondary.invalid/custom/api",
        "https://krellbot.pages.dev/api",
    ]


@pytest.mark.parametrize(
    "value",
    [
        "http://worker.invalid",
        "",
        "https://worker.invalid/api/private",
        "https://user@worker.invalid",
        "https://worker.invalid?query",
        "https://worker.invalid#fragment",
        "https://[invalid",
        "https://worker.invalid:bad",
    ],
)
def test_invalid_override_is_never_used_as_a_request_base(local_files, monkeypatch, value):
    monkeypatch.setenv("KRELLBOT_API", value)
    assert cli.api_bases() == ["https://krellbot.dev/api", "https://krellbot.pages.dev/api"]


def test_legacy_api_suffix_is_not_doubled(local_files, monkeypatch):
    monkeypatch.setenv("KRELLBOT_API", "https://worker.invalid/api/")
    assert cli.api_bases()[0] == "https://worker.invalid/api"
