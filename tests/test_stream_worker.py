"""Bounded native websocket reads through the same foreground capture and replay path."""

import json

import pytest

from krellbot.application import observation_scheduler as scheduler
from krellbot.application.observation_store import ObservationStore
from krellbot.application.spot_capture import SpotCaptureService
from krellbot.data import spot_books
from krellbot.data.stream_snapshots import StreamBooks
from krellbot.data.stream_worker import SocketSnapshots
from krellbot.predictions.replay import capture
from tests.test_polymarket_public_binary_markets import NOW, Transport
from tests.test_public_spot_books import COINBASE
from tests.test_stream_snapshots import frames


class FakeSocket:
    def __init__(self, raw):
        self.incoming = [b'{"type":"subscriptions"}', json.dumps(raw).encode()]
        self.closed = False
        self.sent = []
        self.opened = []

    def connect(self, url, **kw):
        assert url.startswith("wss://")
        assert kw["proxy"] is None and kw["max_size"] <= 4 * 1024**2
        assert kw["ssl"].check_hostname
        self.opened.append(url)
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.closed = True

    def send(self, body):
        self.sent.append(json.loads(body))

    def recv(self, timeout, decode):
        assert 0 < timeout <= 2 and decode is False
        if not self.incoming:
            raise TimeoutError
        return self.incoming.pop(0)


@pytest.mark.parametrize("provider,key,instrument,raw", frames())
def test_subscription_targets_only_the_named_public_book(provider, key, instrument, raw):
    sock = FakeSocket(raw)
    source = SocketSnapshots(connect=sock.connect, clock_ms=lambda: NOW)
    payload, at = source(provider, key, instrument)
    assert json.loads(payload) == raw and at == NOW
    assert sock.closed and len(sock.sent) == len(sock.opened) == 1
    request = json.dumps(sock.sent[0])
    if provider == "polymarket":
        assert all(x in request for x in ("456", "789"))
    else:
        assert ("BTC/USD" if provider == "kraken" else key) in request
    assert "orderbook_delta" in request if provider == "kalshi" else "order" not in request


def test_missing_subscription_identity_and_invalid_sequence_never_supply_a_book():
    sock = FakeSocket({})
    source = SocketSnapshots(connect=sock.connect, clock_ms=lambda: NOW)
    with pytest.raises(ValueError):
        source("polymarket", "123", None)
    assert not sock.opened
    p, k, i, msg = frames()[0]
    reader = StreamBooks(
        lambda *args: (json.dumps({**msg, "seq": 0}).encode(), NOW), clock_ms=lambda: NOW, mode="stream"
    )
    assert reader.read(p, k, lambda: "rest", i) == "rest"


def test_event_stream_keeps_native_identity_and_rest_fallback(tmp_path, monkeypatch):
    monkeypatch.setattr("time.time_ns", lambda: NOW * 1_000_000)
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    provider, key, instrument, messages = frames()[1]
    sock = FakeSocket(messages)
    source = SocketSnapshots(connect=sock.connect, clock_ms=lambda: NOW)
    books = StreamBooks(source, clock_ms=lambda: NOW, mode="stream")
    http = Transport()

    def get(url):
        assert "/book?" not in url
        return http.get_json(url)

    streamed = capture(
        tmp_path, provider, key, transport=type("Read", (), {"get_json": staticmethod(get)})(), streams=books
    )
    rest = capture(tmp_path, provider, key, transport=http, streams=books)
    frame = streamed["observations"][0]
    assert frame["instrument"] == frame["book"]["instrument"] == instrument
    assert frame["book"] == rest["observations"][0]["book"]
    assert books.counts == {"stream": 1, "rest": 1, "fallback": 1}


def test_foreground_worker_is_offline_safe_and_falls_back_once(home, monkeypatch, capsys):
    monkeypatch.setattr("time.time_ns", lambda: NOW * 1_000_000)
    sock = FakeSocket(frames()[2][3])
    monkeypatch.setattr("krellbot.data.stream_worker.connect", sock.connect)
    SpotCaptureService(home).watch("coinbase", "BTC-USD", True)

    def run():
        assert scheduler.main(["--once", "--spot-budget", "1", "--book-mode", "stream"]) == 0
        return json.loads(capsys.readouterr().out)

    monkeypatch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
    assert run()["offline"] and not sock.opened
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    calls = []
    monkeypatch.setattr(spot_books, "_fetch", lambda *args: calls.append(args) or json.dumps(COINBASE).encode())
    assert run()["transport"]["stream"] == 1
    assert not calls
    monkeypatch.setattr("time.time_ns", lambda: (NOW + 15000) * 1_000_000)
    assert run()["transport"]["fallback"] == len(calls) == 1
    rows = ObservationStore(home).history("spot-coinbase", "BTC-USD")
    assert [r["sample"]["schema_version"] for r in rows] == ["stream/1", "1"]


def test_new_worker_cannot_inherit_a_stream_from_the_previous_worker(tmp_path):
    service = SpotCaptureService(tmp_path)
    original = service.reader
    streaming = scheduler.ObservationScheduler(tmp_path, spot=service, book_mode="stream")
    ordinary = scheduler.ObservationScheduler(tmp_path, spot=service)
    assert ordinary.spot.reader is original
    assert streaming.spot.reader is not original


def test_budget_spent_before_subscription_and_auth_refusal_has_one_fallback(tmp_path, monkeypatch):
    called = []

    def refused(*args, **options):
        called.append(options)
        raise OSError("credentials required")

    monkeypatch.setattr("krellbot.data.stream_worker.connect", refused)
    service = scheduler.ObservationScheduler(
        tmp_path, clock_ms=lambda: NOW, book_mode="stream", limits={"kalshi": 1, "polymarket": 1}
    )
    assert service.streams.read("kalshi", "KXBTC", lambda: "rest") == "rest"
    assert len(called) == 1 and "additional_headers" not in called[0]
    assert service.windows["kalshi"].remaining() == 0
    assert service.windows["polymarket"].remaining() == 1
    from krellbot.predictions.public_http import PredictionReadError

    with pytest.raises(PredictionReadError):
        service.streams.read("kalshi", "KXBTC", lambda: "rest")
    assert len(called) == 1
