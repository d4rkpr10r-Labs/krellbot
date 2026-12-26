"""Stream snapshot frames and their REST fallback, through fake transports only. Nothing connects."""

import copy
import http.client
import json
import threading
from decimal import Decimal

import pytest

from krellbot.data import spot_books
from krellbot.data.stream_snapshots import StreamBooks, _amount_text, choose_mode
from krellbot.predictions.fees import FeeUnavailable
from krellbot.predictions.kalshi import KalshiPublic
from krellbot.predictions.polymarket import PolymarketPublic, _identity
from krellbot.predictions.public_http import MAX_BODY
from tests.fakes.fake_kalshi import FakeKalshi, binary_market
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


def _stream(blob, received=NOW, now=NOW):
    return StreamBooks(lambda *args: (blob, received), clock_ms=lambda: now, mode="stream")


@pytest.mark.parametrize("provider,key,instrument,raw", frames())
def test_full_streams_and_fallback_are_exclusive(provider, key, instrument, raw):
    events = []

    def receive(p, market, identity):
        events.append((p, market, identity))
        return json.dumps(raw).encode(), NOW - 5

    def rest():
        events.append("rest")
        return {"rest": True}

    # REST is the default. Neither REST service reads the stream.
    for service in (
        StreamBooks(receive, clock_ms=lambda: NOW),
        StreamBooks(receive, clock_ms=lambda: NOW, mode="rest"),
    ):
        assert service.read(provider, key, rest, instrument) == {"rest": True}
    assert events == ["rest", "rest"]
    service = StreamBooks(receive, clock_ms=lambda: NOW, mode="stream")
    book = service.read(provider, key, rest, instrument)
    assert events == ["rest", "rest", (provider, key, instrument)]
    assert book["transport"] == "stream"
    if provider == "kalshi":
        assert book["yes_asks"] == [{"price": "0.5100", "quantity": "1.00"}]
        # Kalshi's snapshot carries no book time, so its age starts at local receipt.
        assert book["observed_at_ms"] == book["received_at_ms"] == NOW - 5 and book["clock"] == "local_receipt"
    elif provider == "polymarket":
        assert book["yes_bids"][0] == {"price": "0.55", "quantity": "2.25"}
        # The older of the two native book times, never later than the receipt.
        assert (book["observed_at_ms"], book["received_at_ms"], book["clock"]) == (NOW - 300, NOW - 5, "provider")
    else:
        assert book["pair"] == key and book["observed_ms"] == NOW - 5 and book["clock"] == "local_receipt"
        assert book["bids"] == [["90000", "2"]]
    assert service.counts == {"stream": 1, "rest": 0, "fallback": 0}


FAULTS = [
    "future",
    "stale",
    "disconnect",
    "transport",
    "duplicate",
    "partial",
    "oversized",
    "delta",
    "identity",
    "nan",
    "huge",
    "long",
]
# Values for a field the decoder never reads: not a number, then an integer and a decimal too long to convert.
UNREAD = {"nan": b"NaN", "huge": b"1" + b"0" * 40, "long": b"1." + b"0" * 40}


@pytest.mark.parametrize("provider,key,instrument,raw", frames())
@pytest.mark.parametrize("fault", FAULTS)
def test_unusable_streams_retry_once_under_the_rest_policy(provider, key, instrument, raw, fault):
    def receive(*args):
        if fault == "disconnect":
            raise OSError
        if fault == "transport":
            # Not an OSError. A stream library's own errors fall back the same way.
            raise http.client.HTTPException("closed")
        message = copy.deepcopy(raw)
        if fault in UNREAD:
            # A field the decoder never reads still refuses the frame.
            (message[0] if isinstance(message, list) else message)["extra"] = "TOKEN"
        blob = json.dumps(message).encode()
        blob = blob.replace(b'"TOKEN"', UNREAD.get(fault, b'"TOKEN"'))
        if fault == "duplicate":
            blob = b'{"type":"snapshot","type":"snapshot"}'
        if fault == "partial":
            blob = blob[: len(blob) // 2]
        if fault == "oversized":
            blob += b" " * (MAX_BODY + 1 - len(blob))
        if fault == "identity":
            for token in ("KXBTC", "789", "BTC-USD", "BTC/USD"):
                blob = blob.replace(token.encode(), b"WRONG")
        if fault == "delta":
            blob = blob.replace(b"snapshot", b"update").replace(b'"book"', b'"price_change"')
        return blob, NOW + {"future": 1, "stale": -15_001}.get(fault, 0)

    reads = []
    service = StreamBooks(receive, clock_ms=lambda: NOW, mode="stream")
    assert service.read(provider, key, lambda: reads.append(1) or "rest", instrument) == "rest"
    assert reads == [1]
    assert service.counts == {"stream": 0, "rest": 1, "fallback": 1}


@pytest.mark.parametrize(
    "field,value", [("seq", 0), ("sid", -1), ("seq", "1"), ("sid", True), ("seq", 1.5), ("seq", None), ("seq", 10**40)]
)
def test_a_kalshi_snapshot_needs_a_positive_subscription_and_sequence_number(field, value):
    _, key, _, raw = frames()[0]
    raw[field] = value
    service = _stream(json.dumps(raw).encode())
    assert service.read("kalshi", key, lambda: "rest") == "rest"
    del raw[field]
    assert _stream(json.dumps(raw).encode()).read("kalshi", key, lambda: "rest") == "rest"


@pytest.mark.parametrize("ticker", ["KX BTC", "-KXBTC", "K" * 129])
def test_a_kalshi_key_the_rest_reader_refuses_falls_back(ticker):
    # The REST reader refuses the key before any request.
    with pytest.raises(ValueError):
        KalshiPublic(FakeKalshi()).get_book(ticker)
    _, _, _, raw = frames()[0]
    raw["msg"]["market_ticker"] = ticker
    assert _stream(json.dumps(raw).encode()).read("kalshi", ticker, lambda: "rest") == "rest"


@pytest.mark.parametrize("provider,key,instrument,raw", frames())
def test_a_whole_book_that_repeats_a_side_falls_back(provider, key, instrument, raw):
    if provider == "kalshi":
        holder, side = raw["msg"], "yes_dollars_fp"
    elif provider == "polymarket":
        holder, side = raw[0], "bids"
    else:
        holder, side = (raw["data"][0] if provider == "kraken" else raw), "bids"
    holder["REPEAT"] = 0
    blob = json.dumps(raw).encode()
    del holder["REPEAT"]
    # The same levels again, so only the repeated key can refuse the frame.
    name = json.dumps(side).encode()
    blob = blob.replace(b'"REPEAT": 0', name + b": " + json.dumps(holder[side]).encode())
    assert blob.count(name) == json.dumps(raw).encode().count(name) + 1
    assert _stream(blob).read(provider, key, lambda: "rest", instrument) == "rest"
    assert _stream(json.dumps(raw).encode()).read(provider, key, lambda: "rest", instrument)["transport"] == "stream"


@pytest.mark.parametrize("provider,key,instrument,raw", frames())
def test_a_frame_received_exactly_15_seconds_ago_is_still_used(provider, key, instrument, raw):
    if provider == "polymarket":
        for leg in raw:
            leg["timestamp"] = str(NOW - 15_000)
    book = _stream(json.dumps(raw).encode(), NOW - 15_000).read(provider, key, lambda: "rest", instrument)
    assert book["observed_ms" if provider in ("coinbase", "kraken") else "observed_at_ms"] == NOW - 15_000


@pytest.mark.parametrize("now", [float(NOW), Decimal(NOW), str(NOW), None])
def test_a_clock_that_does_not_give_whole_milliseconds_falls_back(now):
    for provider, key, instrument, raw in frames():
        assert _stream(json.dumps(raw).encode(), now=now).read(provider, key, lambda: "rest", instrument) == "rest"


def test_the_last_fallback_keeps_only_the_class_of_its_error():
    def receive(*args):
        raise RuntimeError("token=SECRET")

    service = StreamBooks(receive, clock_ms=lambda: NOW, mode="stream")
    assert service.last_fallback is None
    assert service.read("kalshi", "KXBTC", lambda: "rest") == "rest"
    # Never the error's text, which could hold whatever the transport saw.
    assert service.last_fallback == "RuntimeError" and "SECRET" not in repr(vars(service))
    # A receive with the wrong signature is a wiring bug, and the class says so.
    miswired = StreamBooks(lambda provider, key: (b"{}", NOW), clock_ms=lambda: NOW, mode="stream")
    assert miswired.read("kalshi", "KXBTC", lambda: "rest") == "rest"
    assert miswired.last_fallback == "TypeError" and miswired.counts == {"stream": 0, "rest": 1, "fallback": 1}


def test_stream_levels_read_as_each_rest_reader_writes_them():
    _, key, _, raw = frames()[0]
    levels = raw["msg"]
    rest = KalshiPublic(
        FakeKalshi({"orderbook_fp": {"yes_dollars": levels["yes_dollars_fp"], "no_dollars": levels["no_dollars_fp"]}})
    ).get_book(key)
    stream = _stream(json.dumps(raw).encode()).read("kalshi", key, lambda: "rest")
    sides = ("yes_bids", "yes_asks", "no_bids", "no_asks")
    assert [stream[side] for side in sides] == [rest[side] for side in sides]

    _, key, instrument, raw = frames()[1]
    rest = PolymarketPublic(Transport(), now_ms=lambda: NOW).get_book(key)
    stream = _stream(json.dumps(raw).encode()).read("polymarket", key, lambda: "rest", instrument)
    assert [stream[side] for side in sides] == [rest[side] for side in sides]
    assert stream["observed_at_ms"] == rest["observed_at_ms"]

    replies = {
        "coinbase": {"sequence": 1, "bids": [["90000", "2", 1]], "asks": [["90100", "1", 1]]},
        "kraken": {"error": [], "result": {"XXBTZUSD": {"bids": [["90000", "2", 1]], "asks": [["90100", "1", 1]]}}},
    }
    fields = ("bids", "asks", "truncated")
    for venue, key, _, raw in frames()[2:]:
        rest = spot_books._decode(venue, key, json.dumps(replies[venue]).encode())
        stream = _stream(json.dumps(raw).encode()).read(venue, key, lambda: "rest")
        assert [stream[field] for field in fields] == [rest[field] for field in fields]


def test_kraken_amounts_sent_as_json_numbers_keep_their_exact_digits():
    wire = (
        b'{"channel":"book","type":"snapshot","data":[{"symbol":"BTC/USD",'
        b'"bids":[{"price":90000.10,"qty":0.00000050},{"price":89999,"qty":5e-07}],'
        b'"asks":[{"price":90100.5,"qty":1E+1}]}]}'
    )
    book = _stream(wire).read("kraken", "XBTUSD", lambda: "rest")
    assert book["bids"] == [["90000.10", "0.00000050"], ["89999", "0.0000005"]]
    assert book["asks"] == [["90100.5", "10"]]


@pytest.mark.parametrize("qty", ["1e999999999", "0.0000000000000000001", "1000000000000", "-1", "true", '"0x1"'])
def test_kraken_amounts_beyond_the_rest_bounds_fall_back(qty):
    wire = (
        b'{"channel":"book","type":"snapshot","data":[{"symbol":"BTC/USD",'
        b'"bids":[{"price":90000,"qty":' + qty.encode() + b'}],"asks":[{"price":90100,"qty":1}]}]}'
    )
    assert _stream(wire).read("kraken", "XBTUSD", lambda: "rest") == "rest"


def test_kraken_amounts_are_held_to_the_rest_bounds_before_they_are_written_out():
    assert _amount_text(Decimal("1E-18")) == "0.000000000000000001"
    assert _amount_text(Decimal("999999999999.5")) == "999999999999.5"
    # Written out in full, 1E-999999999 alone would take a billion characters.
    for amount in (Decimal("1E-19"), Decimal("1E-999999999"), Decimal("1E+12"), Decimal("NaN"), 1.5, True):
        with pytest.raises(ValueError):
            _amount_text(amount)


@pytest.mark.parametrize("channel,kind", [("book", "update"), ("ticker", "snapshot")])
def test_a_kraken_book_update_or_another_channel_falls_back(channel, kind):
    # Levels shaped as a snapshot's, so the type or the channel alone refuses the frame.
    provider, key, _, message = frames()[3]
    message.update(channel=channel, type=kind)
    assert _stream(json.dumps(message).encode()).read(provider, key, lambda: "rest") == "rest"


@pytest.mark.parametrize("stamp", ["0" + str(NOW - 25), str(NOW - 4), str(NOW - 15_001), "1" * 17, "１796255999975"])
def test_a_polymarket_book_time_is_checked_as_the_rest_reader_checks_it(stamp):
    _, key, instrument, raw = frames()[1]
    raw[0]["timestamp"] = stamp
    # Received 5 ms ago. A book time after that receipt, or 15 s before now, is refused.
    assert _stream(json.dumps(raw).encode(), NOW - 5).read("polymarket", key, lambda: "rest", instrument) == "rest"


def test_a_polymarket_book_for_another_condition_falls_back():
    _, key, instrument, raw = frames()[1]
    # Both outcome tokens match, but the NO book names another market.
    raw[1]["market"] = "0x" + "be" * 32
    assert _stream(json.dumps(raw).encode()).read("polymarket", key, lambda: "rest", instrument) == "rest"


@pytest.mark.parametrize("change", ["another_book", "repeated_leg", "missing_leg"])
def test_a_polymarket_frame_holds_exactly_the_two_outcome_books(change):
    _, key, instrument, raw = frames()[1]
    if change == "another_book":
        raw.append(dict(raw[0], asset_id="111"))
    elif change == "repeated_leg":
        raw.append(dict(raw[0], bids=[{"price": "0.10", "size": "9"}]))
    else:
        raw.pop()
    assert _stream(json.dumps(raw).encode()).read("polymarket", key, lambda: "rest", instrument) == "rest"


def test_measure_only_matching_coverage_and_do_not_hide_stream_failures():
    assert choose_mode(None, None) == "rest"
    assert choose_mode([], []) == "rest"
    assert choose_mode([200] * 29, [100] * 29) == "rest"
    assert choose_mode([200] * 30, [100] * 29) == "rest"
    for failed in (None, True, -1, Decimal(100), 100.0):
        assert choose_mode([200] * 30, [100] * 29 + [failed]) == "rest"
    assert choose_mode([200] * 30, [200] * 30) == "rest"
    assert choose_mode([100] * 30, [200] * 30) == "rest"
    assert choose_mode([200] * 30, [100] * 30) == "stream"
    # The nearest-rank p95 decides, so a lower median cannot hide a slower tail.
    assert choose_mode([200] * 30, [100] * 29 + [300]) == "stream"
    assert choose_mode([200] * 30, [100] * 28 + [300] * 2) == "rest"


def test_wrong_native_asset_mapping_and_stale_source_block_a_fresh_receipt():
    provider, key, instrument, raw = frames()[1]
    service = StreamBooks(lambda *args: (json.dumps(raw).encode(), NOW), clock_ms=lambda: NOW, mode="stream")
    raw[1]["timestamp"] = str(NOW - 30000)
    assert service.read(provider, key, lambda: "rest", instrument) == "rest"
    raw[1]["timestamp"] = str(NOW)
    instrument["no_asset_id"] = instrument["yes_asset_id"]
    assert service.read(provider, key, lambda: "rest", instrument) == "rest"


def test_crossed_books_fall_back_on_every_venue():
    kalshi, polymarket, coinbase, kraken = frames()
    # A YES bid at 0.52 meets the YES ask of 0.51 that a NO bid at 0.49 makes.
    kalshi[3]["msg"]["yes_dollars_fp"] = [["0.5200", "2.00"]]
    polymarket[3][0]["bids"] = [{"price": "0.62", "size": "1"}]
    coinbase[3]["bids"] = [["90100", "2"]]
    kraken[3]["data"][0]["bids"] = [{"price": 90100.5, "qty": 2}]
    for provider, key, instrument, raw in (kalshi, polymarket, coinbase, kraken):
        assert _stream(json.dumps(raw).encode()).read(provider, key, lambda: "rest", instrument) == "rest"


def test_a_coinbase_auction_book_falls_back():
    provider, key, _, message = frames()[2]
    message["auction_mode"] = True
    assert _stream(json.dumps(message).encode()).read(provider, key, lambda: "rest") == "rest"


@pytest.mark.parametrize("index", [2, 3])
def test_spot_capture_never_records_a_stream_book(home, index):
    from krellbot.application.observation_store import ObservationStore
    from krellbot.application.spot_capture import SpotCaptureService

    venue, pair, _, message = frames()[index]
    stream = _stream(json.dumps(message).encode())
    service = SpotCaptureService(
        home, reader=lambda v, p: stream.read(v, p, lambda: pytest.fail("no fallback")), clock_ms=lambda: NOW
    )
    service.watch(venue, pair, True)
    service.run_once({f"spot-{venue}": 1})
    assert stream.counts == {"stream": 1, "rest": 0, "fallback": 0}
    # A stream book is not a REST observation. The archive keeps only a gap, with no depth.
    (row,) = ObservationStore(home).history(f"spot-{venue}", pair)
    assert (row["gap"], row["sample"]) == ("read_failed", None)


def _event_rest(provider):
    """One contract's REST reads over fake replies: its terms, its fees and its book."""
    if provider == "polymarket":
        return PolymarketPublic(Transport(), now_ms=lambda: NOW)
    levels = frames()[0][3]["msg"]

    class Kalshi:
        def get_paper_market(self, market_id):
            reply = {"market": binary_market(ticker=market_id)}
            return KalshiPublic(FakeKalshi(reply), clock_ms=lambda: NOW).get_paper_market(market_id)

        def get_paper_fees(self, market_id):
            return FeeUnavailable("not_in_fixture")

        def get_book(self, market_id):
            reply = {"orderbook_fp": {"yes_dollars": levels["yes_dollars_fp"], "no_dollars": levels["no_dollars_fp"]}}
            return KalshiPublic(FakeKalshi(reply), clock_ms=lambda: NOW).get_book(market_id)

    return Kalshi()


@pytest.mark.parametrize("index", [0, 1])
def test_no_event_recording_paper_run_or_book_screen_takes_a_stream_book(home, monkeypatch, index):
    from krellbot.application import markets, prediction_runs
    from krellbot.application.capture import CaptureService
    from krellbot.application.observation_store import ObservationStore
    from krellbot.predictions import replay
    from krellbot.predictions.public_http import PredictionReadError

    provider, key, instrument, raw = frames()[index]
    rest = _event_rest(provider)
    stream = _stream(json.dumps(raw).encode())

    class Streamed:
        """The same REST reads, except that the book comes from the stream."""

        def __getattr__(self, name):
            return getattr(rest, name)

        def get_book(self, market_id):
            return stream.read(provider, market_id, lambda: pytest.fail("no fallback"), instrument)

        def get_recording_book(self, market_id):
            return self.get_book(market_id), instrument

    reads = {"client": rest}
    monkeypatch.setattr(replay, "_provider", lambda *args: reads["client"])
    monkeypatch.setattr(markets, "_provider", lambda *args: reads["client"])
    monkeypatch.setattr("time.time_ns", lambda: NOW * 1_000_000)
    run = {"provider": provider, "market_id": key}
    # With the REST book, the same reads record an observation, price a paper run and show the book.
    assert replay.capture(home, provider, key)["observations"][0]["book"]["observed_at_ms"]
    assert prediction_runs._book(rest, run, lambda: NOW)
    assert markets.read_market(home, provider=provider, market_id=key, book=True, transport=object())["yes_asks"]
    reads["client"] = Streamed()
    # A stream book is not a REST observation. The archive keeps only a gap, with no depth.
    CaptureService(home, clock_ms=lambda: NOW).run_once({provider: 1}, keys=[(provider, key)])
    (row,) = ObservationStore(home).history(provider, key)
    assert (row["gap"], row["sample"]) == ("read_failed", None)
    with pytest.raises(KeyError):
        prediction_runs._book(Streamed(), run, lambda: NOW)
    with pytest.raises(PredictionReadError) as refused:
        markets.read_market(home, provider=provider, market_id=key, book=True, transport=object())
    assert refused.value.code == "prediction_bad_response"
    # Each of the three read the stream book. None fell back.
    assert stream.counts == {"stream": 3, "rest": 0, "fallback": 0}


@pytest.mark.parametrize(
    "venue,pair,host,path",
    [
        ("coinbase", "BTC-USD", "api.exchange.coinbase.com", "/products/BTC-USD/book?level=2"),
        ("kraken", "XBTUSD", "api.kraken.com", "/0/public/Depth?pair=XBTUSD&count=50"),
    ],
)
def test_a_failed_stream_read_spends_one_bounded_spot_read(monkeypatch, venue, pair, host, path):
    fetched, limited = [], []

    def fetch(*args):
        # The reader's deadline runs each read on a thread of its own.
        fetched.append((*args, threading.current_thread().name))
        raise spot_books.RateLimited(7)

    def receive(*args):
        raise http.client.HTTPException("closed")

    monkeypatch.setattr(spot_books, "_fetch", fetch)
    service = StreamBooks(receive, clock_ms=lambda: NOW, mode="stream")
    row = service.read(venue, pair, lambda: spot_books.observe(venue, pair, refused=limited.append))
    assert fetched == [(host, path, f"spot-book-{venue}")]
    assert [exc.retry_after for exc in limited] == [7]
    # The REST row is returned as the reader made it.
    assert (row["schema_version"], row["status"], row["gap"]) == ("1", "gap", "provider_unavailable")
    assert service.counts == {"stream": 0, "rest": 1, "fallback": 1}


def test_a_failed_stream_read_spends_one_budgeted_event_read(home):
    from krellbot.application.observation_scheduler import RequestWindow
    from krellbot.predictions.public_http import PredictionReadError

    source = FakeKalshi({"orderbook_fp": {"yes_dollars": [["0.4700", "2.00"]], "no_dollars": [["0.4900", "1.00"]]}})
    waits = []
    window = RequestWindow(home, "kalshi", source, limit=1, clock_ms=lambda: NOW, sleep=waits.append)

    def rest():
        return KalshiPublic(window, clock_ms=lambda: NOW).get_book("KXBTC")

    service = _stream(b'{"type":"orderbook_delta","sid":1,"seq":2,"msg":{}}')
    book = service.read("kalshi", "KXBTC", rest)
    assert source.calls == [("/markets/KXBTC/orderbook", {"depth": "100"})]
    assert json.loads((home / "run" / "observation-requests-kalshi.json").read_bytes()) == [NOW]
    assert "transport" not in book and book["yes_asks"] == [{"price": "0.5100", "quantity": "1.00"}]
    # The request budget still applies. With its one slot spent, the next fallback is refused, unchanged.
    with pytest.raises(PredictionReadError) as refused:
        service.read("kalshi", "KXBTC", rest)
    assert refused.value.code == "local_read_budget" and len(source.calls) == 1 and waits
    assert service.counts == {"stream": 0, "rest": 2, "fallback": 2}
