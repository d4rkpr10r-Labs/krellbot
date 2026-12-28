"""The trusted local sender pairs once without exposing the session or signer."""

import io
import json
from dataclasses import replace
from http.client import HTTPConnection
from types import SimpleNamespace

import pytest

from krellbot import cli, config, tradingview_sender
from krellbot.application import live_gate, tradingview_delivery
from tests.test_ns06_api import TEST_PORT, _post_json, asgi_call
from tests.test_tradingview import KEY, PATH, alert, configured  # noqa: F401


@pytest.fixture
def paired(monkeypatch, configured):  # noqa: F811
    _, app, auth = configured
    monkeypatch.setattr(
        tradingview_sender,
        "mapping",
        lambda: tradingview_delivery.mapping(allow_injected_fake_backend=True),
    )
    status, _, data, _ = _post_json(app, "/api/v1/session/reconnect/issue", {}, headers=auth)
    assert status == 200
    offer = json.loads(data)
    requests = []

    def request(connection, method, url, body=None, headers=None):
        assert connection.host == "127.0.0.1" and connection.port == TEST_PORT
        requests.append((method, url))
        status, response_headers, response, cookies = asgi_call(
            app,
            method=method,
            path=url,
            body=body,
            headers=[("Host", f"127.0.0.1:{TEST_PORT}"), *headers.items()],
        )
        received = {key.lower(): value for key, value in response_headers}
        if cookies:
            received["set-cookie"] = cookies[0]
        connection.answer = SimpleNamespace(
            status=status, read=lambda limit: response[:limit], getheader=lambda name: received.get(name.lower())
        )

    monkeypatch.setattr(HTTPConnection, "request", request)
    monkeypatch.setattr(HTTPConnection, "getresponse", lambda connection: connection.answer)
    monkeypatch.setattr("getpass.getpass", lambda _: offer["qr_payload"])
    return offer, requests


def send(monkeypatch, data):
    monkeypatch.setattr("sys.stdin", SimpleNamespace(buffer=data))
    return cli.main(["krellbot", "tradingview-send"])


def line(**fields):
    return json.dumps(alert(**fields)).encode() + b"\n"


def test_local_sender_pairs_once_and_sends_exact_alert_without_echo(home, paired, capsys, monkeypatch):
    offer, requests = paired
    assert send(monkeypatch, io.BytesIO(line())) == 0
    output = capsys.readouterr()
    assert "Paper strategy armed" in output.out
    for private in (KEY, offer["token"], "KRAKEN:SUIUSD", "krellbot_session", "X-Krellbot-Signature"):
        assert private not in output.out + output.err
    assert requests == [("POST", "/api/v1/session/reconnect/redeem"), ("GET", PATH), ("POST", PATH)]
    assert len(config.load_config(home).armed) == 1


def test_sender_pins_generation_across_stream_and_never_retries_old_input(home, paired, monkeypatch):
    class Stream(io.BytesIO):
        def readline(self, size):
            live_gate.engage_kill(home, reason="test", now=1700000000)
            live_gate.release_kill(home)
            return super().readline(size)

    _, requests = paired
    assert send(monkeypatch, Stream(line() + line())) == 1
    assert requests.count(("POST", PATH)) == 1
    assert not config.load_config(home).armed


@pytest.mark.parametrize(
    "bad",
    [
        b"x" * 4097,
        json.dumps(alert(1600000000)).encode(),
        line(mode="live"),
        line(signal="exit"),
        line(rule_id="another"),
    ],
)
def test_sender_never_signs_malformed_or_foreign_input(home, paired, monkeypatch, bad):
    _, requests = paired
    assert send(monkeypatch, io.BytesIO(bad)) == 1
    assert ("POST", PATH) not in requests
    assert not config.load_config(home).armed


@pytest.mark.parametrize(
    "prefix", ["https://127.0.0.1:8080", "http://localhost:8080", "http://127.0.0.1:8080@example.org"]
)
def test_sender_never_pairs_to_an_arbitrary_origin(home, paired, monkeypatch, prefix):
    offer, requests = paired
    monkeypatch.setattr("getpass.getpass", lambda _: prefix + offer["redeem_path"])
    assert send(monkeypatch, io.BytesIO(line())) == 1
    assert not requests


def test_sender_rejects_remote_mapping_mismatch(home, paired, monkeypatch):
    _, requests = paired
    # The fixture shares one process with the server. Give only the sender a
    # different mapping, as if it had been started in a second terminal.
    sender_route = replace(tradingview_sender.mapping(), balance="5000")
    monkeypatch.setattr(tradingview_sender, "mapping", lambda: sender_route)
    assert send(monkeypatch, io.BytesIO(line())) == 1
    assert ("POST", PATH) not in requests
    assert not config.load_config(home).armed
