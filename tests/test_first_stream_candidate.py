"""An unusable first data frame must not be silently replaced by a later snapshot."""

import json
from unittest.mock import Mock

import pytest

from krellbot.data.stream_snapshots import StreamBooks
from krellbot.data.stream_worker import SocketSnapshots
from tests.test_stream_worker import NOW, FakeSocket, frames


@pytest.mark.parametrize("first", ["delta", "wrong_market"])
def test_invalid_candidate_then_complete_snapshot_uses_one_rest_read(first):
    provider, key, instrument, snapshot = frames()[2]
    assert provider == "coinbase"
    candidate = (
        {"type": "l2update", "product_id": key, "changes": [["buy", "90000", "1"]]}
        if first == "delta"
        else dict(snapshot, product_id="ETH-USD")
    )
    socket = FakeSocket(snapshot)
    socket.incoming.insert(1, json.dumps(candidate).encode())
    source = SocketSnapshots(connect=socket.connect, clock_ms=lambda: NOW)
    books = StreamBooks(source, clock_ms=lambda: NOW, mode="stream")
    rest = Mock(return_value="fallback")
    assert books.read(provider, key, rest, instrument) == "fallback"
    rest.assert_called_once_with()
    assert socket.closed and socket.incoming == [json.dumps(snapshot).encode()]
    assert books.counts == {"stream": 0, "fallback": 1, "rest": 1}
