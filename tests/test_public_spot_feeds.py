"""Venue-native contracts using synthetic data at the public HTTP boundary."""

import io
from datetime import datetime, timezone
from decimal import Decimal
from urllib.parse import parse_qs, urlsplit

import pytest

from krellbot import cli, run, tls
from krellbot.data import spot_public
from krellbot.data.cache import read_cache
from krellbot.data.candles import TF_MS
from krellbot.data.instruments import InstrumentMetadataClient, InstrumentMetadataError
from krellbot.data.spot_public import SPOT_FEEDS, PublicCandleTransport, fetch_spot_candles
from krellbot.pack.model import Candle
from tests.fakes.paper_time import pin_observation
from tests.test_krell_load_candles import FakeGetTransport, _load, _use_transport
from tests.test_paper_venue_acceptance import _arm, _read_position_and_run, _validate_pack, workstation  # noqa: F401

# Scheme, host, route, symbol, and all three native interval strings are
# independent of the production registry so a cross-venue routing error fails.
ROUTES = {
    "hollaex": ("api.hollaex.com/v2/chart", "symbol=btc-usdt", "resolution", ("60", "240", "1D")),
    "okx": ("www.okx.com/api/v5/market/candles", "instId=BTC-USDT", "bar", ("1H", "4H", "1Dutc")),
    "bybit": ("api.bybit.com/v5/market/kline", "symbol=BTCUSDT", "interval", ("60", "240", "D")),
    "gate": ("api.gateio.ws/api/v4/spot/candlesticks", "currency_pair=BTC_USDT", "interval", ("1h", "4h", "1d")),
    "kucoin": ("api.kucoin.com/api/v1/market/candles", "symbol=BTC-USDT", "type", ("1hour", "4hour", "1day")),
    "bitget": ("api.bitget.com/api/v2/spot/market/candles", "symbol=BTCUSDT", "granularity", ("1h", "4h", "1Dutc")),
    "htx": ("api.htx.com/market/history/kline", "symbol=btcusdt", "period", ("60min", "4hour", "1day")),
    "cryptocom": (
        "api.crypto.com/exchange/v1/public/get-candlestick",
        "instrument_name=BTC_USDT",
        "timeframe",
        ("1h", "4h", "1D"),
    ),
    "lbank": ("api.lbank.info/v2/kline.do", "symbol=btc_usdt", "type", ("hour1", "hour4", "day1")),
    "binanceus": ("api.binance.us/api/v3/klines", "symbol=BTCUSD", "interval", ("1h", "4h", "1d")),
    "phemex": (
        "api.phemex.com/exchange/public/md/v2/kline",
        "symbol=sBTCUSDT",
        "resolution",
        ("3600", "14400", "86400"),
    ),
    "bingx": ("open-api.bingx.com/openApi/spot/v1/market/kline", "symbol=BTC-USDT", "interval", ("1h", "4h", "1d")),
    "coinex": ("api.coinex.com/v2/spot/kline", "market=BTCUSDT", "period", ("1hour", "4hour", "1day")),
    "bitmart": (
        "api-cloud.bitmart.com/spot/quotation/v3/lite-klines",
        "symbol=BTC_USDT",
        "step",
        ("60", "240", "1440"),
    ),
    "weex": ("api-spot.weex.com/api/v3/market/klines", "symbol=BTCUSDT", "interval", ("1h", "4h", "1d")),
}
NOW = 1_728_000_000_000


def row(venue, ts, *, close="11", forming=False, step=3_600_000):
    op, high, low, volume, quote_volume = "10", "14", "9", "5.001", "56"
    if venue == "hollaex":
        time = datetime.fromtimestamp(ts / 1000, timezone.utc).isoformat().replace("+00:00", "Z")
        return {
            "time": time,
            "open": op,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
            "symbol": "btc-usdt",
        }
    if venue == "phemex":
        close_ep = int(Decimal(close).scaleb(8)) if Decimal(close).is_finite() else close
        return [ts // 1000, step // 1000, 800000000, 1000000000, 1400000000, 900000000, close_ep, 500100000, 5600000000]
    if venue == "gate":
        return [str(ts // 1000), quote_volume, close, high, low, op, volume, "false" if forming else "true"]
    if venue == "kucoin":
        return [str(ts // 1000), op, close, high, low, volume, quote_volume]
    if venue == "htx":
        return {
            "id": ts // 1000,
            "open": op,
            "high": high,
            "low": low,
            "close": close,
            "amount": volume,
            "vol": quote_volume,
        }
    if venue == "cryptocom":
        return {"t": ts, "o": op, "h": high, "l": low, "c": close, "v": volume}
    if venue == "coinex":
        return {
            "market": "BTCUSDT",
            "created_at": ts,
            "open": op,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
            "value": quote_volume,
        }
    if venue == "okx":
        return [str(ts), op, high, low, close, volume, quote_volume, quote_volume, "0" if forming else "1"]
    if venue in {"lbank", "bitmart"}:
        return [ts // 1000, op, high, low, close, volume, quote_volume]
    if venue in {"binanceus", "weex", "bingx"}:
        return [ts, op, high, low, close, volume, ts + 3599999, quote_volume]
    return [str(ts), op, high, low, close, volume, quote_volume]


def envelope(venue, rows, interval="1h"):
    if venue in {"weex", "binanceus", "gate", "hollaex"}:
        return rows
    if venue == "phemex":
        return {"code": 0, "msg": "OK", "data": {"total": -1, "rows": rows}}
    if venue == "bybit":
        return {"retCode": 0, "result": {"symbol": "BTCUSDT", "category": "spot", "list": rows}}
    if venue == "cryptocom":
        return {"code": 0, "result": {"instrument_name": "BTC_USDT", "interval": interval, "data": rows}}
    if venue == "htx":
        return {"status": "ok", "ch": f"market.btcusdt.kline.{interval}", "data": rows}
    if venue == "lbank":
        return {"result": "true", "error_code": 0, "data": rows}
    codes = {"okx": "0", "bitget": "00000", "bitmart": 1000, "kucoin": "200000", "bingx": 0, "coinex": 0}
    return {"code": codes[venue], "data": rows}


def test_each_feed_has_a_native_route_contract():
    assert ROUTES.keys() == SPOT_FEEDS.keys()


@pytest.mark.parametrize("venue", ROUTES)
@pytest.mark.parametrize("timeframe", ["1h", "4h", "1d"])
def test_native_request_and_base_volume_on_closed_forming_and_future_bars(monkeypatch, venue, timeframe):
    monkeypatch.setattr(spot_public.time, "time_ns", lambda: (NOW + 1) * 1_000_000)
    route, symbol, key, intervals = ROUTES[venue]
    interval = intervals[("1h", "4h", "1d").index(timeframe)]
    step = TF_MS[timeframe]
    first, second = NOW - 2 * step, NOW - step
    rows = [row(venue, t, forming=t >= NOW, step=step) for t in [NOW + step, NOW, second, first, first]]
    transport = FakeGetTransport(envelope(venue, rows, interval))
    candles = fetch_spot_candles(venue, SPOT_FEEDS[venue].pair, timeframe, transport)
    assert candles == [
        Candle(t, Decimal(10), Decimal(14), Decimal(9), Decimal(11), Decimal("5.001")) for t in [first, second]
    ]
    [url] = transport.urls
    parts = urlsplit(url)
    assert parts.scheme == "https" and parts.netloc + parts.path == route
    query = parse_qs(parts.query)
    symbol_key, expected_symbol = symbol.split("=")
    assert query[key] == [interval]
    assert query[symbol_key] == [expected_symbol]
    if venue == "bybit":
        assert query["category"] == ["spot"]
    if venue in {"weex", "kucoin"}:
        assert "limit" not in query
    if venue == "hollaex":
        assert query["from"] == [str((NOW - 499 * step) // 1000)]
        assert query["to"] == [str(NOW // 1000)]
    if venue == "lbank":
        assert query["time"] == [str((NOW - 999 * step) // 1000)]
    forming = fetch_spot_candles(venue, SPOT_FEEDS[venue].pair, timeframe, transport, include_forming=True)
    assert [c.ts_ms for c in forming] == [first, second, NOW]


@pytest.mark.parametrize("venue", ROUTES)
def test_malformed_price_refuses_the_entire_response(venue):
    payload = envelope(venue, [row(venue, NOW - 7200000), row(venue, NOW - 3600000, close="NaN")], ROUTES[venue][3][0])
    with pytest.raises(ValueError):
        fetch_spot_candles(venue, SPOT_FEEDS[venue].pair, "1h", FakeGetTransport(payload))


@pytest.mark.parametrize("venue", ROUTES)
def test_no_request_for_unverified_pairs_or_intervals(venue):
    transport = FakeGetTransport([])
    for pair, tf in [("ETH/USDT", "1h"), (SPOT_FEEDS[venue].pair, "5m")]:
        with pytest.raises(ValueError):
            fetch_spot_candles(venue, pair, tf, transport)
    assert transport.urls == []


@pytest.mark.parametrize("timeframe,interval", [("1h", "H1"), ("4h", "H4"), ("1d", "D1")])
def test_cryptocom_documented_response_spelling_and_history_window(monkeypatch, timeframe, interval):
    monkeypatch.setattr(spot_public.time, "time_ns", lambda: NOW * 1_000_000)
    old = NOW - TF_MS[timeframe]
    payload = envelope("cryptocom", [row("cryptocom", old)], interval)
    payload["code"] = "0"
    transport = FakeGetTransport(payload)
    assert fetch_spot_candles("cryptocom", "BTC-USDT", timeframe, transport)[0].ts_ms == old
    query = parse_qs(urlsplit(transport.urls[0]).query)
    assert query["start_ts"] == [str(NOW - 299 * TF_MS[timeframe])]
    assert query["end_ts"] == [str(NOW)]


@pytest.mark.parametrize("venue", set(ROUTES) - {"hollaex"})
def test_scheduled_public_feed_requires_a_recent_closed_signal_bar(monkeypatch, venue):
    monkeypatch.setattr(spot_public.time, "time_ns", lambda: NOW * 1_000_000)
    stale = NOW - 4 * TF_MS["1h"]
    payload = envelope(venue, [row(venue, stale)], ROUTES[venue][3][0])
    transport = FakeGetTransport(payload)
    with pytest.raises(ValueError, match="stale public signal"):
        cli._default_fetch(venue, SPOT_FEEDS[venue].pair, "1h", transport, include_forming=True)


def test_refuses_exchange_error_and_mismatched_market():
    wrong = envelope("bybit", [])
    wrong["result"]["category"] = "linear"
    for payload in [
        wrong,
        {"retCode": 10006},
        {"retCode": False, "result": {"category": "spot", "symbol": "BTCUSDT", "list": []}},
    ]:
        with pytest.raises(ValueError):
            fetch_spot_candles("bybit", "BTCUSDT", "1h", FakeGetTransport(payload))


def test_public_http_boundary_reads_bounded_exact_json(monkeypatch):
    monkeypatch.setattr(tls, "urlopen", lambda req, timeout: io.BytesIO(b'{"value":1.000000000000000123}'))
    assert PublicCandleTransport().get("https://example.invalid", {}) == {"value": Decimal("1.000000000000000123")}
    monkeypatch.setattr(tls, "urlopen", lambda req, timeout: io.BytesIO(b" " * (2 * 1024 * 1024 + 1)))
    with pytest.raises(ValueError, match="byte limit"):
        PublicCandleTransport().get("https://example.invalid", {})


@pytest.mark.parametrize("venue", ["bingx", "coinex", "bitmart", "weex"])
def test_public_research_and_scheduled_feeds_share_verified_pair(home, monkeypatch, venue):
    pair = SPOT_FEEDS[venue].pair
    interval = ROUTES[venue][3][1]
    timestamps = [NOW - offset * TF_MS["4h"] for offset in range(50, 0, -1)]
    transport = FakeGetTransport(envelope(venue, [row(venue, t) for t in timestamps], interval))
    _use_transport(monkeypatch, transport)
    result = _load(home, venue=venue, pair="BTC/USDT", bars=50)
    assert result["ok"] and result["bars_loaded"] == 50, result
    assert [c.ts_ms for c in read_cache(home, venue, pair, "4h")[0]] == timestamps
    assert [c.ts_ms for c in cli._default_fetch(venue, pair, "4h", transport)] == timestamps
    assert len(transport.urls) == 2


def binanceus_metadata(**updates):
    symbol = {
        "symbol": "BTCUSD",
        "baseAsset": "BTC",
        "quoteAsset": "USD",
        "status": "TRADING",
        "isSpotTradingAllowed": True,
        "filters": [
            {"filterType": "LOT_SIZE", "minQty": "0.00001", "stepSize": "0.00001"},
            {"filterType": "PRICE_FILTER", "tickSize": "0.01"},
            {"filterType": "MIN_NOTIONAL", "minNotional": "1"},
        ],
    }
    return {"symbols": [{**symbol, **updates}]}


@pytest.mark.parametrize(
    "updates", [{"quoteAsset": "USDT"}, {"status": "BREAK"}, {"isSpotTradingAllowed": False}, {"symbol": "BTCUSDT"}]
)
def test_separate_us_venue_refuses_wrong_or_inactive_market(updates):
    transport = FakeGetTransport(binanceus_metadata(**updates))
    with pytest.raises(InstrumentMetadataError):
        InstrumentMetadataClient(transport).fetch_rules("binanceus", "BTCUSD")
    assert transport.urls == ["https://api.binance.us/api/v3/exchangeInfo?symbol=BTCUSD"]


def test_scheduled_binance_us_tick_uses_us_rules_usd_cash_and_public_btc_candles(
    home,
    workstation,  # noqa: F811
    fresh_keyring,
    monkeypatch,
):
    revision = _validate_pack(workstation, "binanceus", "BTCUSD")
    _arm(workstation, "binanceus", "BTCUSD", revision)
    pin_observation(monkeypatch, spot_public.time.time_ns())
    current = spot_public.time.time_ns() // 1_000_000 // TF_MS["1h"] * TF_MS["1h"]
    rows = [row("binanceus", current + (i - 3) * TF_MS["1h"], close=c) for i, c in enumerate(["11", "10", "13", "12"])]

    rows[-1][1:5] = ["13", "14", "12.90", "13.25"]

    class PublicGet:
        def __init__(self):
            self.urls = []

        def get(self, url, headers):
            assert headers == {} and urlsplit(url).netloc == "api.binance.us"
            self.urls.append(urlsplit(url).path)
            if urlsplit(url).path == "/api/v3/exchangeInfo":
                return binanceus_metadata()
            assert urlsplit(url).path == "/api/v3/klines"
            return rows

    transport = PublicGet()
    assert cli.cmd_tick(["--venue", "binanceus"], transport=transport) == 0
    position, paper_run = _read_position_and_run(workstation)
    assert set(transport.urls) == {"/api/v3/exchangeInfo", "/api/v3/klines"}
    assert paper_run["venue"] == "binanceus" and paper_run["recent_fills"][0]["side"] == "buy"
    assert 0 < Decimal(position["free_cash"]) < 1000
    assert position["holdings"][0]["symbol"] == "BTC"
    assert run._fee_bps_for_venue("binanceus") == 2
    assert not (home / "run" / "paper-binance.json").exists()
