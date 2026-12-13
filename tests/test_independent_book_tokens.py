"""Editing the in-memory depth identity must not also edit the contract evidence."""

import pytest

from krellbot.data.stream_snapshots import StreamBooks
from krellbot.data.stream_worker import SocketSnapshots
from krellbot.predictions.replay import _check_tokens, capture
from tests.test_polymarket_public_binary_markets import NOW, Transport
from tests.test_stream_snapshots import frames
from tests.test_stream_worker import FakeSocket


@pytest.mark.parametrize("mode", ["rest", "stream", "fallback"])
@pytest.mark.parametrize("side", ["yes_asset_id", "no_asset_id"])
def test_token_change_before_serialization_invalidates_the_recording(tmp_path, monkeypatch, mode, side):
    monkeypatch.setattr("time.time_ns", lambda: NOW * 1000000)
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    provider, key, instrument, messages = frames()[1]
    sock = FakeSocket(messages if mode == "stream" else {})
    source = SocketSnapshots(connect=sock.connect, clock_ms=lambda: NOW)
    books = StreamBooks(source, clock_ms=lambda: NOW, mode="stream") if mode != "rest" else None
    data = capture(tmp_path, provider, key, transport=Transport(), streams=books)
    row = data["observations"][0]
    if books:
        assert books.counts[mode] == 1
    _check_tokens([row], key)
    assert row["book"]["instrument"] == row["instrument"] == instrument
    row["book"]["instrument"][side] = "99"
    assert row["instrument"] == instrument
    with pytest.raises(ValueError):
        _check_tokens([row], key)
