"""Spot book preview reads only the selected public market and distinguishes missing depth."""

import hashlib
import json

import pytest

from tests.test_paper_vs_replay_attribution import _build_app, _get, _session, _tree

URL = "/api/v1/paper/spot-book?venue=coinbase&pair=ETH-USD"
COINBASE = {
    "sequence": 123456789012345678,
    "asks": [["20.01", "2.500", 2], ["20.02", "3", 1]],
    "bids": [["20", "10", 3]],
}
KRAKEN = {
    "error": [],
    "result": {"XXBTZUSD": {"asks": [["20.01", "2", 1800000000]], "bids": [["20", "1", 1800000000]]}},
}


def test_session_and_closed_request_shape_before_any_read(home, monkeypatch):
    from krellbot.data import spot_books

    app = _build_app(home)
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: pytest.fail("Attempted public read"))
    session = _session(app)
    assert _get(app, URL, session=None)[0] == 403
    for url in [
        URL + "&pair=ETH-USD",
        URL + "&x=test",
        URL.replace("coinbase", "other"),
        URL.replace("ETH-USD", "ETH%2FUSD"),
        URL.replace("ETH-USD", "BTC-USD%3Fsecret"),
    ]:
        assert _get(app, url, session=session)[0] == 400


def test_closed_hosts_exact_sizes_aliases_and_sequence_unknown(home, monkeypatch):
    from krellbot.data import spot_books

    app = _build_app(home)
    session = _session(app)
    calls = []

    def read(host, path):
        calls.append((host, path))
        return json.dumps(COINBASE if "coinbase" in host else KRAKEN).encode()

    monkeypatch.setattr(spot_books, "_fetch", read)
    before = _tree(home)
    status, book = _get(app, URL, session=session)
    assert status == 200 and book["status"] == "observed"
    assert book["venue"] == "coinbase" and book["pair"] == "ETH-USD" and book["observed_ms"] > 0
    assert book["source_sequence"] == "123456789012345678"
    assert book["asks"] == [["20.01", "2.500"], ["20.02", "3"]] and book["bids"] == [["20", "10"]]
    assert book["payload_sha256"] == hashlib.sha256(json.dumps(COINBASE).encode()).hexdigest()
    assert book["truncated"] is False
    status, book = _get(app, URL.replace("coinbase", "kraken").replace("ETH-USD", "XBTUSD"), session=session)
    assert status == 200 and book["source_sequence"] is None
    assert book["asks"] == [["20.01", "2"]] and book["bids"] == [["20", "1"]]
    assert calls == [
        ("api.exchange.coinbase.com", "/products/ETH-USD/book?level=2"),
        ("api.kraken.com", "/0/public/Depth?pair=XBTUSD&count=50"),
    ]
    assert before == _tree(home)


def test_unavailable_and_unusable_books_are_gaps_not_empty_depth(monkeypatch):
    from krellbot.data import spot_books

    def fetch(*args):
        raise TimeoutError("/private/path")

    monkeypatch.setattr(spot_books, "_fetch", fetch)
    row = spot_books.observe("coinbase", "ETH-USD")
    assert row["gap"] == "provider_unavailable" and "private" not in str(row)
    for payload in [
        dict(COINBASE, sequence=True),
        dict(COINBASE, asks=[]),
        dict(COINBASE, bids=[["21", "1", 1]]),
        dict(COINBASE, bids=[["19", "NaN", 1]]),
        dict(COINBASE, asks=list(reversed(COINBASE["asks"]))),
        dict(COINBASE, asks=[["20.01", "1", 1], ["20.010", "2", 1]]),
        dict(COINBASE, bids=[["19", "-1", 1]]),
        dict(COINBASE, bids=[["19", 1.1, 1]]),
    ]:
        monkeypatch.setattr(spot_books, "_fetch", lambda *_, payload=payload: json.dumps(payload).encode())
        row = spot_books.observe("coinbase", "ETH-USD")
        assert row["status"] == "gap" and row["gap"] == "invalid_book" and "asks" not in row
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: json.dumps(KRAKEN).encode())
    assert spot_books.observe("kraken", "SUIUSD")["gap"] == "invalid_book"


def test_depth_bound_and_conflicting_source_sequence(monkeypatch):
    from krellbot.data import spot_books

    book = dict(COINBASE, asks=[[str(i), "2", 1] for i in range(21, 72)])
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: json.dumps(book).encode())
    row = spot_books.observe("coinbase", "ETH-USD")
    assert len(row["asks"]) == 50 and row["truncated"] is True
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: b'{"sequence": 0,' + json.dumps(book).encode()[1:])
    assert spot_books.observe("coinbase", "ETH-USD")["gap"] == "invalid_book"


def test_out_of_order_tail_cannot_hide_a_better_level_outside_the_display(monkeypatch):
    from krellbot.data import spot_books

    asks = [[str(i), "2", 1] for i in range(21, 71)] + [["20.01", "1", 1]]
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: json.dumps(dict(COINBASE, asks=asks)).encode())
    assert spot_books.observe("coinbase", "ETH-USD")["status"] == "gap"
