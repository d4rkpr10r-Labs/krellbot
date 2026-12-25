"""Spot book preview reads only the selected public market and distinguishes missing depth."""

import hashlib
import http.client
import io
import json
import threading
import urllib.error
import urllib.request
from email.message import Message
from types import SimpleNamespace

import pytest

from tests.test_ns06_api import TEST_PORT
from tests.test_paper_vs_replay_attribution import _build_app, _get, _session, _tree

URL = "/api/v1/paper/spot-book?venue=coinbase&pair=ETH-USD"
# ADR 0704 refuses a body over 4 MiB.
LIMIT = 4 * 1024 * 1024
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


def test_a_foreign_origin_is_refused_before_any_public_read(home, monkeypatch):
    from krellbot.data import spot_books

    app = _build_app(home)
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: pytest.fail("Attempted public read"))
    session = _session(app)
    for origin in ("http://evil.example", "null", f"http://127.0.0.1.evil.example:{TEST_PORT}"):
        assert _get(app, URL, session=session, origin=origin) == (403, {"detail": "origin not loopback"})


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


@pytest.mark.parametrize("error", ["EQuery:Unknown asset pair", "EGeneral:Too many requests"])
def test_a_kraken_error_reply_is_unavailable_depth_and_its_text_stays_out_of_the_browser(error, home, monkeypatch):
    from krellbot.data import spot_books

    # Kraken answers an unknown pair or a rate limit with HTTP 200, an error and no result.
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: json.dumps({"error": [error]}).encode())
    app = _build_app(home)
    status, row = _get(app, URL.replace("coinbase", "kraken").replace("ETH-USD", "XBTUSD"), session=_session(app))
    assert status == 200 and row["status"] == "gap" and row["gap"] == "provider_unavailable"
    assert "asks" not in row and not any(text in json.dumps(row) for text in (error, *error.split(":")))


@pytest.mark.parametrize(
    ("error", "gap"),
    [
        (["EGeneral:Internal error"], "provider_unavailable"),
        (["WGeneral:Test warning"], "provider_unavailable"),
        ("EGeneral:Internal error", "invalid_book"),
        (None, "invalid_book"),
    ],
)
def test_only_an_empty_kraken_error_list_lets_a_book_through(error, gap, monkeypatch):
    from krellbot.data import spot_books

    monkeypatch.setattr(spot_books, "_fetch", lambda *_: json.dumps(dict(KRAKEN, error=error)).encode())
    row = spot_books.observe("kraken", "XBTUSD")
    assert row["status"] == "gap" and row["gap"] == gap and "asks" not in row
    assert "General" not in json.dumps(row)


@pytest.mark.parametrize("names", [("XXBTZUSD", "XETHZUSD"), ()])
def test_a_kraken_reply_must_carry_exactly_one_book(names, monkeypatch):
    from krellbot.data import spot_books

    result = {name: KRAKEN["result"]["XXBTZUSD"] for name in names}
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: json.dumps({"error": [], "result": result}).encode())
    row = spot_books.observe("kraken", "XBTUSD")
    assert row["status"] == "gap" and row["gap"] == "invalid_book" and "asks" not in row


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


class _Reply(io.BytesIO):
    status = 200

    def read(self, size=-1):
        # The read itself stops one byte past the limit, so no body can fill memory first.
        assert size is not None and 0 <= size <= LIMIT + 1, "Read an exchange body without its size bound"
        return super().read(size)


def _padded(size: int) -> bytes:
    """A valid Coinbase book followed by whitespace, exactly ``size`` bytes long."""
    return json.dumps(COINBASE).encode().ljust(size)


def _no_direct_socket(monkeypatch):
    class Refuse(http.client.HTTPSConnection):
        def __init__(self, *args, **kwargs):
            raise AssertionError("Opened a connection outside the shared public opener")

    monkeypatch.setattr(http.client, "HTTPSConnection", Refuse)


def test_reads_go_through_the_shared_no_redirect_https_opener(monkeypatch):
    from krellbot.data import spot_books

    _no_direct_socket(monkeypatch)
    calls = []

    def opener(*handlers):
        assert handlers[0].redirect_request(None, None, 302, "", {}, "https://example.invalid") is None
        assert any(isinstance(handler, urllib.request.HTTPSHandler) for handler in handlers)

        def open_(request, timeout):
            assert request.get_method() == "GET" and request.data is None
            calls.append((request.full_url, timeout, request.get_header("Accept")))
            return _Reply(json.dumps(COINBASE if "coinbase" in request.full_url else KRAKEN).encode())

        return SimpleNamespace(open=open_)

    monkeypatch.setattr(urllib.request, "build_opener", opener)
    book = spot_books.observe("coinbase", "ETH-USD")
    assert book["status"] == "observed"
    assert book["payload_sha256"] == hashlib.sha256(json.dumps(COINBASE).encode()).hexdigest()
    assert spot_books.observe("kraken", "XBTUSD")["status"] == "observed"
    assert calls == [
        ("https://api.exchange.coinbase.com/products/ETH-USD/book?level=2", 5, "application/json"),
        ("https://api.kraken.com/0/public/Depth?pair=XBTUSD&count=50", 5, "application/json"),
    ]


def test_redirects_oversized_bodies_and_other_hosts_never_become_a_book(monkeypatch):
    from krellbot.data import spot_books

    _no_direct_socket(monkeypatch)

    def redirect(request, timeout):
        raise urllib.error.HTTPError(
            request.full_url, 302, "private upstream text", Message(), io.BytesIO(b"nonpublic diagnostic")
        )

    replies = iter([redirect, lambda request, timeout: _Reply(_padded(LIMIT + 1))])
    built = []

    def opener(*handlers):
        built.append(handlers)
        return SimpleNamespace(open=next(replies))

    monkeypatch.setattr(urllib.request, "build_opener", opener)
    row = spot_books.observe("coinbase", "ETH-USD")
    assert row["gap"] == "provider_unavailable"
    assert "private" not in json.dumps(row) and "nonpublic" not in json.dumps(row)
    assert spot_books.observe("coinbase", "ETH-USD")["gap"] == "invalid_book"
    assert len(built) == 2
    for host in ("example.org", "api.kraken.com.example.org", "api.coinbase.com"):
        with pytest.raises(ValueError):
            spot_books._fetch(host, "/0/public/Depth?pair=XBTUSD&count=50")
    assert len(built) == 2


def test_a_valid_book_of_exactly_4_mib_is_read(monkeypatch):
    from krellbot.data import spot_books

    _no_direct_socket(monkeypatch)
    reply = SimpleNamespace(open=lambda request, timeout: _Reply(_padded(LIMIT)))
    monkeypatch.setattr(urllib.request, "build_opener", lambda *_: reply)
    row = spot_books.observe("coinbase", "ETH-USD")
    assert row["status"] == "observed" and row["payload_sha256"] == hashlib.sha256(_padded(LIMIT)).hexdigest()


@pytest.mark.parametrize("code", [203, 206])
def test_a_success_status_other_than_200_is_unavailable_depth_even_with_a_valid_book(code, monkeypatch):
    from krellbot.data import spot_books

    _no_direct_socket(monkeypatch)

    class Other(_Reply):
        status = code

    reply = SimpleNamespace(open=lambda request, timeout: Other(json.dumps(COINBASE).encode()))
    monkeypatch.setattr(urllib.request, "build_opener", lambda *_: reply)
    row = spot_books.observe("coinbase", "ETH-USD")
    assert row["status"] == "gap" and row["gap"] == "provider_unavailable" and "asks" not in row


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_a_non_finite_json_number_anywhere_is_not_a_book(constant, monkeypatch):
    from krellbot.data import spot_books

    raw = json.dumps(COINBASE)[:-1] + f', "auction": {constant}}}'
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: raw.encode())
    assert spot_books.observe("coinbase", "ETH-USD")["gap"] == "invalid_book"


@pytest.mark.parametrize(
    ("pair", "key", "status"),
    [
        ("SUIUSD", "XSUIZUSD", "observed"),
        ("XBTGBP", "XXBTZGBP", "observed"),
        ("ETHXBT", "XETHXXBT", "observed"),
        ("XXBTZUSD", "XXBTZUSD", "observed"),
        ("SUIUSD", "SUIUSD", "observed"),
        ("SUIUSD", "XXBTZUSD", "gap"),
        ("XBTUSD", "XBTUSDT", "gap"),
        ("XBTUSDT", "XXBTZUSD", "gap"),
        # A prefix on one side only is refused: dropping one letter can name another market.
        ("USDTUSD", "USDTZUSD", "gap"),
        ("AVAUSD", "AVAXUSD", "gap"),
        ("USDTZUSD", "USDTZUSD", "observed"),
    ],
)
def test_kraken_answers_under_the_asset_pair_key_of_the_requested_name(pair, key, status, monkeypatch):
    from krellbot.data import spot_books

    payload = {"error": [], "result": {key: KRAKEN["result"]["XXBTZUSD"]}}
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: json.dumps(payload).encode())
    row = spot_books.observe("kraken", pair)
    assert row["status"] == status and row["pair"] == pair


def test_the_preview_is_a_read_that_runs_off_the_event_loop(home, monkeypatch):
    from krellbot.data import spot_books

    on_loop_thread = []

    def read(host, path):
        on_loop_thread.append(threading.current_thread() is threading.main_thread())
        return json.dumps(COINBASE).encode()

    monkeypatch.setattr(spot_books, "_fetch", read)
    app = _build_app(home)
    (route,) = [r for r in app.routes if getattr(r, "path", None) == "/api/v1/paper/spot-book"]
    # GET only: a read-only remote session may read public data but never change state.
    assert route.methods == {"GET"}
    assert _get(app, URL, session=_session(app))[0] == 200
    assert on_loop_thread == [False]


def test_observation_time_is_the_workstation_clock_never_a_provider_time(monkeypatch):
    from krellbot.data import spot_books

    future = {"asks": [["20.01", "2", 4102444800]], "bids": [["20", "1", 4102444800]]}
    raw = json.dumps({"error": [], "result": {"XXBTZUSD": future}}).encode()
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: raw)
    monkeypatch.setattr(spot_books, "time", SimpleNamespace(time_ns=lambda: 1_780_000_000_123_456_789))
    row = spot_books.observe("kraken", "XXBTZUSD")
    assert row["status"] == "observed" and row["observed_ms"] == 1_780_000_000_123
    assert row["source_sequence"] is None and "4102444800" not in json.dumps(row)


def _raise(exc):
    def fetch(*args):
        raise exc

    return fetch


HOSTILE = [
    b"",
    b"\xff\xfe",
    b"\xef\xbb\xbf" + json.dumps(COINBASE).encode(),
    b"null",
    b"[]",
    b"[" * 100_000,
    b'{"sequence": 1' + b"0" * 5000 + b', "asks": [], "bids": []}',
    json.dumps(dict(COINBASE, asks="20.01")).encode(),
    json.dumps(dict(COINBASE, asks=[["20.01", "2"]])).encode(),
    json.dumps(dict(COINBASE, asks=[["20.01", "2", True]])).encode(),
    json.dumps(dict(COINBASE, sequence=1.5)).encode(),
    json.dumps(dict(COINBASE, sequence=2**64)).encode(),
    json.dumps(dict(COINBASE, auction_mode=True)).encode(),
    json.dumps(dict(COINBASE, product_id="BTC-USD")).encode(),
    json.dumps(dict(COINBASE, bids=[["20.01", "1", 1]])).encode(),
    json.dumps(dict(COINBASE, bids=[["1" * 13, "1", 1]])).encode(),
    json.dumps(dict(COINBASE, bids=[["19", "0", 1]])).encode(),
]


@pytest.mark.parametrize(
    "fetch",
    [lambda *_, raw=raw: raw for raw in HOSTILE]
    + [
        _raise(TimeoutError("private socket detail")),
        _raise(http.client.IncompleteRead(b"private partial body")),
        _raise(urllib.error.URLError("private proxy detail")),
        _raise(ConnectionResetError("private reset detail")),
    ],
)
def test_no_provider_reply_or_failure_becomes_a_server_error(fetch, home, monkeypatch):
    from krellbot.data import spot_books

    monkeypatch.setattr(spot_books, "_fetch", fetch)
    app = _build_app(home)
    status, row = _get(app, URL, session=_session(app))
    assert status == 200 and row["status"] == "gap"
    assert row["gap"] in {"invalid_book", "provider_unavailable"} and "asks" not in row
    assert "private" not in json.dumps(row)
