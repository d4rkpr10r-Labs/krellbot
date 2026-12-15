"""No ambient credential reads and no account or trading subscription."""

import json
from unittest.mock import Mock

import pytest
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey

from krellbot.data.stream_snapshots import StreamBooks
from krellbot.data.stream_worker import SocketSnapshots
from tests.test_stream_worker import NOW, FakeSocket, frames


@pytest.fixture
def isolated(monkeypatch):
    monkeypatch.delenv("KRELLBOT_KALSHI_BOOK_AUTH", raising=False)
    values = {"id": "aaaaaaaa-2222-4444-8888-bbbbbbbbbbbb", "pem": "fake-material"}
    seen = []

    def read(service, user):
        assert service == "krellbot:kalshi-book-read"
        seen.append(user)
        return values[user]

    monkeypatch.setattr("keyring.get_password", read)
    signing = Mock(spec=RSAPrivateKey)
    signing.key_size = 2048
    signing.sign.return_value = b"test-signature"
    monkeypatch.setattr(
        "cryptography.hazmat.primitives.serialization.load_pem_private_key", lambda *args, **kwargs: signing
    )
    return values, seen, signing


def test_only_opted_in_kalshi_handshake_can_request_authorization(isolated, monkeypatch):
    values, seen, signing = isolated
    p, k, i, raw = frames()[0]
    options = []

    def dial(url, **kw):
        options.append((url, kw))
        return FakeSocket(raw)

    recv = SocketSnapshots(connect=dial, clock_ms=lambda: NOW)
    recv(p, k, i)
    assert not seen and "additional_headers" not in options[-1][1]
    monkeypatch.setenv("KRELLBOT_KALSHI_BOOK_AUTH", "keyring")
    recv("coinbase", "BTC-USD", None)
    assert not seen and "additional_headers" not in options[-1][1]
    result = recv(p, k, i)
    url, kwargs = options[-1]
    assert url == "wss://external-api-ws.kalshi.com/trade-api/ws/v2"
    assert signing.sign.call_args.args[0] == f"{NOW}GET/trade-api/ws/v2".encode()
    assert kwargs["proxy"] is None and kwargs["logger"].disabled
    assert kwargs["additional_headers"] == {
        "KALSHI-ACCESS-KEY": values["id"],
        "KALSHI-ACCESS-TIMESTAMP": str(NOW),
        "KALSHI-ACCESS-SIGNATURE": "dGVzdC1zaWduYXR1cmU=",
    }
    assert json.loads(result[0]) == raw
    assert values["id"].encode() not in result[0]


@pytest.mark.parametrize("failure", ["read", "key", "refused"])
def test_restricted_failure_is_redacted_and_falls_back_once(isolated, monkeypatch, caplog, failure):
    values, _, signing = isolated
    monkeypatch.setenv("KRELLBOT_KALSHI_BOOK_AUTH", "keyring")
    if failure == "read":
        values.clear()
    if failure == "key":
        signing.sign.side_effect = ValueError("fake-material")
    attempts = []

    def dial(url, **kw):
        attempts.append(url)
        raise OSError("fake-material")

    receive = SocketSnapshots(connect=dial, clock_ms=lambda: NOW)
    books = StreamBooks(receive, clock_ms=lambda: NOW, mode="stream")
    assert books.read("kalshi", "KXBTC", lambda: "rest") == "rest"
    assert len(attempts) == int(failure == "refused")
    assert books.counts == {"stream": 0, "rest": 1, "fallback": 1}
    assert "fake-material" not in caplog.text


def test_credential_path_rejects_endpoint_override_before_read(isolated, monkeypatch):
    from krellbot.data.kalshi_stream_auth import handshake

    monkeypatch.setenv("KRELLBOT_KALSHI_BOOK_AUTH", "keyring")
    with pytest.raises(ValueError):
        handshake("kalshi", "wss://example.invalid/trade-api/ws/v2", lambda: NOW)
    assert isolated[1] == []
