"""Discovery and installation share the pinned index during the D13 migration."""

import json
from urllib.error import HTTPError, URLError

import pytest

from krellbot import community

ORG = "https://raw.githubusercontent.com/d4rkpr10r-Labs/krellbot-community-packs/main/"
OLD = "https://raw.githubusercontent.com/d4rk-pri0r/krellbot-community-packs/main/"
INDEX = ORG + "index.json"
LEGACY = OLD + "index.json"


class Transport:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def get(self, url):
        self.calls.append(url)
        value = self.responses[url]
        if isinstance(value, Exception):
            raise value
        return value


def index(url):
    return json.dumps([{"id": "example", "url": url}]).encode()


@pytest.mark.parametrize("legacy", [False, True])
def test_discovery_and_install_prefer_the_organization(home, legacy):
    url = (OLD if legacy else ORG) + "packs/example.json"
    body = b'{"id":"example","author":"tester"}'
    first = HTTPError(INDEX, 404, "missing", None, None) if legacy else index(url)
    transport = Transport({INDEX: first, LEGACY: index(url), url: body})
    assert community.INDEX_URL == INDEX
    assert community.fetch_index(transport=transport) == [{"id": "example", "url": url}]
    path = community.install("example", transport=transport, home=home)
    assert path.read_bytes() == body
    reads = [INDEX, LEGACY] if legacy else [INDEX]
    assert transport.calls == reads + reads + [url]


@pytest.mark.parametrize("body", [b"[]", b"not JSON", b"{}", b"\\xff"])
def test_empty_or_malformed_index_never_revives_legacy_entries(home, body):
    transport = Transport({INDEX: body})
    with pytest.raises(community.IndexError_):
        community.install("example", transport=transport, home=home)
    assert transport.calls == [INDEX]


@pytest.mark.parametrize("code", [401, 403, 429])
def test_denial_does_not_trigger_fallback(code):
    transport = Transport({INDEX: HTTPError(INDEX, code, "denied", None, None)})
    with pytest.raises(HTTPError):
        community.fetch_index(transport=transport)
    assert transport.calls == [INDEX]


def test_legacy_failure_is_final():
    transport = Transport({INDEX: TimeoutError(), LEGACY: ConnectionError("legacy unavailable")})
    with pytest.raises(ConnectionError, match="legacy unavailable"):
        community.fetch_index(transport=transport)
    assert transport.calls == [INDEX, LEGACY]


@pytest.mark.parametrize(
    "url",
    [
        ORG.replace("Labs", "Labs-other"),
        OLD.replace("packs/", "packs-copy/"),
        ORG + "../../another-repo/main/",
        ORG + "%2e%2e/elsewhere/",
    ],
)
def test_fallback_cannot_expand_pack_sources(home, url):
    transport = Transport({INDEX: TimeoutError(), LEGACY: index(url + "example.json")})
    with pytest.raises(community.ForeignUrlError):
        community.install("example", transport=transport, home=home)
    assert transport.calls == [INDEX, LEGACY]


@pytest.mark.parametrize("code", [410, 502, 503, 504])
def test_index_unavailable_uses_legacy_once(code):
    transport = Transport({INDEX: HTTPError(INDEX, code, "unavailable", None, None), LEGACY: b"[]"})
    assert community.fetch_index(transport=transport) == []
    assert transport.calls == [INDEX, LEGACY]


def test_wrapped_connection_failure_uses_legacy_once():
    transport = Transport({INDEX: URLError(ConnectionResetError()), LEGACY: b"[]"})
    assert community.fetch_index(transport=transport) == []
    assert transport.calls == [INDEX, LEGACY]


def test_unexpected_url_failure_is_not_silenced():
    transport = Transport({INDEX: URLError("untrusted certificate")})
    with pytest.raises(URLError, match="untrusted certificate"):
        community.fetch_index(transport=transport)
    assert transport.calls == [INDEX]


def test_download_failure_does_not_change_sources(home):
    url = ORG + "example.json"
    transport = Transport({INDEX: index(url), url: TimeoutError()})
    with pytest.raises(TimeoutError):
        community.install("example", transport=transport, home=home)
    assert transport.calls == [INDEX, url]
