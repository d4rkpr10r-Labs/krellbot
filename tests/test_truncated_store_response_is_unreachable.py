"""A truncated HTTP body is an unavailable store response."""

import http.client
import io
import urllib.error

import pytest

from krellbot import license as kb_license
from krellbot.application import license_activation


class _TruncatedResponse(io.BytesIO):
    def read(self):
        raise http.client.IncompleteRead(b"partial-store-body", 100)


@pytest.fixture(params=[200, 503], ids=["success-status", "error-status"])
def store_response(monkeypatch, request):
    calls = []

    def urlopen(http_request, *, timeout):
        calls.append(http_request.get_method())
        response = _TruncatedResponse()
        if request.param == 503:
            raise urllib.error.HTTPError(http_request.full_url, 503, "unavailable", {}, response)
        return response

    monkeypatch.setattr(license_activation, "urlopen", urlopen)
    return calls


def test_redeem_reports_unreachable_and_preserves_the_license_cache(home, store_response):
    path = kb_license.cache_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    previous = b'{"previous":"license"}'
    path.write_bytes(previous)

    result = license_activation.redeem("fixture-store-key", home=home, now=1_800_000_000)

    assert result == license_activation.ActivateOutcome("unreachable", "license check unreachable", False)
    assert store_response == ["POST"]
    assert path.read_bytes() == previous


def test_catalogue_reports_unreachable_and_preserves_its_cache(home, store_response):
    path = kb_license.catalogue_cache_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    previous = b'{"previous":"catalogue"}'
    path.write_bytes(previous)

    with pytest.raises(OSError, match="^license check unreachable$") as error:
        license_activation.fetch_catalogue(home)

    assert error.value.__cause__ is None
    assert store_response == ["GET"]
    assert path.read_bytes() == previous
