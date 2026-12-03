"""The scheduled fetch sends Coinbase's candle parameters as a query string.

`cli._default_fetch` paired with `cli._default_transport()` (the Kraken-shaped
execution transport, `get(url, headers)`) is how `krellbot backtest` primes its
cache and how the scheduler's own venue reads paper prices. Coinbase's candle
fetch calls `transport.get(url, params)`, so that pairing used to send
`granularity`, `limit` and `start` as HTTP headers with no query string.

These tests drive the real seam and the real transport classes. Only
`urllib.request.urlopen` is replaced: it records the `Request` and returns a
canned body, so nothing reaches the network.
"""

from __future__ import annotations

import io
import json
import urllib.request
from decimal import Decimal
from urllib.parse import parse_qs, urlsplit

import pytest

from krellbot import cli
from krellbot.data import scheduled_venues
from krellbot.data.coinbase_public import COINBASE_URL, fetch_coinbase_candles
from krellbot.data.kraken_public import OHLC_URL
from krellbot.pack.model import Candle

_PARAM_NAMES = {"granularity", "limit", "start", "end"}

_COINBASE_PAGE = {
    "candles": [
        {
            "start": "1700003600",
            "low": "36990.1",
            "high": "37120.5",
            "open": "37000",
            "close": "37100.25",
            "volume": "12.5",
        },
        {
            "start": "1700000000",
            "low": "36800",
            "high": "37050",
            "open": "36900.75",
            "close": "37000",
            "volume": "8.125",
        },
    ]
}

_EXPECTED_COINBASE_CANDLES = [
    Candle(
        ts_ms=1_700_000_000_000,
        open=Decimal("36900.75"),
        high=Decimal(37050),
        low=Decimal(36800),
        close=Decimal(37000),
        volume=Decimal("8.125"),
    ),
    Candle(
        ts_ms=1_700_003_600_000,
        open=Decimal(37000),
        high=Decimal("37120.5"),
        low=Decimal("36990.1"),
        close=Decimal("37100.25"),
        volume=Decimal("12.5"),
    ),
]


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def captured(monkeypatch):
    """Record every `Request` handed to urlopen and answer from a queue of bodies."""
    requests: list[urllib.request.Request] = []
    bodies: list[object] = []

    def fake_urlopen(req, timeout=None, context=None):
        requests.append(req)
        return _Response(json.dumps(bodies.pop(0)).encode("utf-8"))

    def refuse_socket(*_args, **_kwargs):
        raise AssertionError("test tried to open a real socket")

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr("socket.create_connection", refuse_socket)
    return requests, bodies


def _header_names(req: urllib.request.Request) -> set[str]:
    return {name.lower() for name, _ in req.header_items()}


@pytest.mark.parametrize("include_forming", [False, True])
def test_scheduled_coinbase_fetch_sends_params_as_query_string(captured, include_forming):
    requests, bodies = captured
    bodies.extend([_COINBASE_PAGE, {"candles": []}])

    candles = cli._default_fetch("coinbase", "BTC-USD", "1h", cli._default_transport(), include_forming=include_forming)

    assert candles == _EXPECTED_COINBASE_CANDLES
    assert len(requests) == 2
    expected = urlsplit(COINBASE_URL.format(product_id="BTC-USD"))
    for req in requests:
        parts = urlsplit(req.full_url)
        assert (parts.scheme, parts.hostname, parts.path) == (expected.scheme, expected.hostname, expected.path)
        assert parts.hostname == scheduled_venues.PUBLIC_CANDLE_HOSTS["coinbase"] == "api.coinbase.com"
        assert parts.path == "/api/v3/brokerage/market/products/BTC-USD/candles"
        assert req.get_method() == "GET"
        assert req.data is None
        assert not (_header_names(req) & _PARAM_NAMES), req.header_items()
    assert parse_qs(urlsplit(requests[0].full_url).query, strict_parsing=True) == {
        "granularity": ["ONE_HOUR"],
        "limit": ["350"],
    }
    # Page two walks forward from the last bar received: 1700003600 + 3600.
    assert parse_qs(urlsplit(requests[1].full_url).query, strict_parsing=True) == {
        "granularity": ["ONE_HOUR"],
        "limit": ["350"],
        "start": ["1700007200"],
    }


def test_coinbase_transport_from_the_tick_seam_sends_start_and_end_in_the_query(captured):
    requests, bodies = captured
    bodies.append({"candles": []})
    transport = cli._public_candle_transport("coinbase", cli._default_transport())

    assert (
        fetch_coinbase_candles("ETH-USD", "4h", transport, start_unix_s=1_699_990_000, end_unix_s=1_700_100_000) == []
    )

    (req,) = requests
    parts = urlsplit(req.full_url)
    assert (parts.hostname, parts.path) == ("api.coinbase.com", "/api/v3/brokerage/market/products/ETH-USD/candles")
    assert parse_qs(parts.query, strict_parsing=True) == {
        "granularity": ["FOUR_HOUR"],
        "limit": ["350"],
        "start": ["1699990000"],
        "end": ["1700100000"],
    }
    assert not (_header_names(req) & _PARAM_NAMES), req.header_items()


def test_scheduled_kraken_request_is_unchanged(captured):
    requests, bodies = captured
    bodies.append(
        {
            "error": [],
            "result": {
                "XXBTZUSD": [
                    [1700000000, "37000.1", "37100.0", "36900.0", "37050.5", "37010.0", "3.25", 42],
                    [1700003600, "37050.5", "37200.0", "37000.0", "37150.0", "37100.0", "1.5", 17],
                ],
                "last": 1700003600,
            },
        }
    )

    candles = cli._default_fetch("kraken", "XBTUSD", "1h", cli._default_transport())

    (req,) = requests
    assert req.full_url == f"{OHLC_URL}?pair=XBTUSD&interval=60"
    assert req.full_url == "https://api.kraken.com/0/public/OHLC?pair=XBTUSD&interval=60"
    assert req.header_items() == [("User-agent", "krellbot/0.1")]
    assert req.get_method() == "GET"
    assert req.data is None
    assert [c.ts_ms for c in candles] == [1_700_000_000_000, 1_700_003_600_000]
    assert candles[0].close == Decimal("37050.5")


def test_only_coinbase_swaps_the_default_transport(monkeypatch):
    seen: list[tuple[str, object]] = []

    def spy(venue, pair, tf, transport, *, include_forming=False):
        seen.append((venue, transport))
        return []

    monkeypatch.setattr(scheduled_venues, "fetch_public_candles", spy)
    default = cli._default_transport()
    for venue in scheduled_venues.SCHEDULED_FETCH_VENUES:
        cli._default_fetch(venue, "PAIR", "1h", default)

    by_venue = dict(seen)
    assert set(by_venue) == set(scheduled_venues.SCHEDULED_FETCH_VENUES)
    for venue, transport in by_venue.items():
        if venue == "coinbase":
            assert type(transport).__module__ == "krellbot.data.coinbase_public"
            assert type(transport).__name__ == "HttpTransport"
        else:
            assert transport is default, venue


def test_injected_coinbase_transport_passes_through_unchanged(monkeypatch):
    seen: list[object] = []

    def spy(venue, pair, tf, transport, *, include_forming=False):
        seen.append(transport)
        return []

    monkeypatch.setattr(scheduled_venues, "fetch_public_candles", spy)
    fake = object()
    cli._default_fetch("coinbase", "BTC-USD", "1h", fake)
    cli._default_fetch("coinbase", "BTC-USD", "1h", None)

    assert seen[0] is fake
    assert seen[1] is None
