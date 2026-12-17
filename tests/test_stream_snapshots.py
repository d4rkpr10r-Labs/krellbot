"""Public snapshot decoding and measured fallback policy with no network."""

import json

import pytest

from krellbot.data.stream_snapshots import StreamBooks, choose_mode
from krellbot.predictions.polymarket import _identity
from tests.test_polymarket_public_binary_markets import MARKET, NOW, Transport


def frames():
    transport = Transport()
    return [
        (
            "kalshi",
            "KXBTC",
            None,
            {
                "type": "orderbook_snapshot",
                "sid": 1,
                "seq": 1,
                "msg": {
                    "market_ticker": "KXBTC",
                    "yes_dollars_fp": [["0.4700", "2.00"]],
                    "no_dollars_fp": [["0.4900", "1.00"]],
                },
            },
        ),
        (
            "polymarket",
            "123",
            _identity(MARKET),
            [dict(transport.yes, event_type="book"), dict(transport.no, event_type="book")],
        ),
        (
            "coinbase",
            "BTC-USD",
            None,
            {"type": "snapshot", "product_id": "BTC-USD", "bids": [["90000", "2"]], "asks": [["90100", "1"]]},
        ),
        (
            "kraken",
            "XBTUSD",
            None,
            {
                "channel": "book",
                "type": "snapshot",
                "data": [
                    {"symbol": "BTC/USD", "bids": [{"price": 90000, "qty": 2}], "asks": [{"price": 90100, "qty": 1}]}
                ],
            },
        ),
    ]


@pytest.mark.parametrize("provider,key,instrument,raw", frames())
def test_full_streams_and_fallback_are_exclusive(provider, key, instrument, raw):
    events = []

    def receive(p, market, identity):
        events.append((p, market, identity))
        return json.dumps(raw).encode(), NOW - 5

    def rest():
        events.append("rest")
        return {"rest": True}

    service = StreamBooks(receive, clock_ms=lambda: NOW, mode="rest")
    assert service.read(provider, key, rest, instrument) == {"rest": True} and events == ["rest"]
    service = StreamBooks(receive, clock_ms=lambda: NOW, mode="stream")
    book = service.read(provider, key, rest, instrument)
    assert events == ["rest", (provider, key, instrument)]
    if provider == "kalshi":
        assert book["yes_asks"] == [{"price": "0.51", "quantity": "1"}]
        assert book["observed_at_ms"] == NOW - 5
    elif provider == "polymarket":
        assert book["yes_bids"][0] == {"price": "0.55", "quantity": "2.25"}
        assert book["observed_at_ms"] == NOW - 300
    else:
        assert book["pair"] == key and book["observed_ms"] == NOW - 5
        assert book["bids"] == [["90000", "2"]]
    assert service.counts == {"stream": 1, "rest": 0, "fallback": 0}


@pytest.mark.parametrize("provider,key,instrument,raw", frames())
@pytest.mark.parametrize("fault", ["future", "stale", "disconnect", "duplicate", "delta", "identity"])
def test_unusable_streams_retry_once_under_the_rest_policy(provider, key, instrument, raw, fault):
    def receive(*args):
        if fault == "disconnect":
            raise OSError
        blob = json.dumps(raw).encode()
        if fault == "duplicate":
            blob = b'{"type":"snapshot","type":"snapshot"}'
        if fault == "identity":
            for token in ("KXBTC", "789", "BTC-USD", "BTC/USD"):
                blob = blob.replace(token.encode(), b"WRONG")
        if fault == "delta":
            blob = blob.replace(b"snapshot", b"update").replace(b'"book"', b'"price_change"')
        return blob, NOW + {"future": 1, "stale": -16000}.get(fault, 0)

    reads = []
    service = StreamBooks(receive, clock_ms=lambda: NOW, mode="stream")
    assert service.read(provider, key, lambda: reads.append(1) or "rest", instrument) == "rest"
    assert reads == [1]
    assert service.counts == {"stream": 0, "rest": 1, "fallback": 1}


def test_measure_only_matching_coverage_and_do_not_hide_stream_failures():
    assert choose_mode([], []) == "rest"
    assert choose_mode([200] * 30, [100] * 29) == "rest"
    assert choose_mode([200] * 30, [100] * 29 + [None]) == "rest"
    assert choose_mode([200] * 30, [200] * 30) == "rest"
    assert choose_mode([200] * 30, [100] * 30) == "stream"
    assert choose_mode([100] * 30, [200] * 30) == "rest"


def test_wrong_native_asset_mapping_and_stale_source_block_a_fresh_receipt():
    provider, key, instrument, raw = frames()[1]
    service = StreamBooks(lambda *args: (json.dumps(raw).encode(), NOW), clock_ms=lambda: NOW, mode="stream")
    raw[1]["timestamp"] = str(NOW - 30000)
    assert service.read(provider, key, lambda: "rest", instrument) == "rest"
    raw[1]["timestamp"] = str(NOW)
    instrument["no_asset_id"] = instrument["yes_asset_id"]
    assert service.read(provider, key, lambda: "rest", instrument) == "rest"


def test_stream_coinbase_is_distinct_from_sequenced_rest_and_an_auction_falls_back():
    provider, key, _, message = frames()[2]
    message["auction_mode"] = True
    reader = StreamBooks(lambda *args: (json.dumps(message).encode(), NOW), clock_ms=lambda: NOW, mode="stream")
    assert reader.read(provider, key, lambda: "rest") == "rest"


def test_rest_sequence_comparison_survives_intervening_stream(tmp_path):
    from krellbot.application.observation_store import ObservationStore
    from krellbot.application.spot_capture import SpotCaptureService
    from krellbot.application.spot_depth import recorded_book
    from krellbot.data.spot_books import _decode
    from tests.test_public_spot_books import COINBASE

    provider, key, _, message = frames()[2]
    clock = NOW
    reader = StreamBooks(lambda *args: (json.dumps(message).encode(), clock), clock_ms=lambda: clock, mode="stream")

    def read(provider, key):
        if clock == NOW + 15000:
            return reader.read(provider, key, lambda: pytest.fail("wrong fallback"))
        value = dict(COINBASE, sequence=100 if clock == NOW else 90)
        return {
            **_decode(provider, key, json.dumps(value).encode()),
            "schema_version": "1",
            "max_levels_per_side": 50,
            "venue": provider,
            "pair": key,
            "observed_ms": clock,
        }

    service = SpotCaptureService(tmp_path, reader=read, clock_ms=lambda: clock)
    service.watch(provider, key, True)
    for tick in range(3):
        clock = NOW + 15000 * tick
        service.run_once({"spot-coinbase": 1})
    first, stream, last = ObservationStore(tmp_path).history("spot-coinbase", key)
    assert recorded_book(first)["source_sequence"] == "100"
    assert recorded_book(stream)["source_sequence"] is None
    assert stream["sample"]["schema_version"] == "stream/1"
    assert last["gap"] == "source_regression" and last["sample"] is None
    stream["sample"]["schema_version"] = "1"
    with pytest.raises(ValueError):
        recorded_book(stream)
