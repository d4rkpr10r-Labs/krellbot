"""Public spot candle routes for the paper scheduler and Krell's research tool.

Each route names its spot instrument explicitly. Keeping venue-native symbols
here prevents a derivative with the same ticker from becoming a price source.
"""

from __future__ import annotations

import json
import time
import urllib.request
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol
from urllib.parse import urlencode

from krellbot.data.candles import TF_MS, is_forming
from krellbot.pack.model import Candle


@dataclass(frozen=True)
class SpotFeed:
    pair: str  # pack/cache spelling
    url: str
    symbol: tuple[str, str]  # query parameter and exchange spelling
    interval_key: str
    intervals: dict[str, str]
    max_rows: int
    limit_key: str | None = "limit"


_HOURS = {"1h": "1h", "4h": "4h", "1d": "1d"}
_LONG_HOURS = {"1h": "1hour", "4h": "4hour", "1d": "1day"}
_MINUTES = {"1h": "60", "4h": "240", "1d": "1440"}

SPOT_FEEDS = {
    "hollaex": SpotFeed(
        "BTC-USDT",
        "https://api.hollaex.com/v2/chart",
        ("symbol", "btc-usdt"),
        "resolution",
        {**_MINUTES, "1d": "1D"},
        500,
        None,
    ),
    "okx": SpotFeed(
        "BTC-USDT",
        "https://www.okx.com/api/v5/market/candles",
        ("instId", "BTC-USDT"),
        "bar",
        {"1h": "1H", "4h": "4H", "1d": "1Dutc"},
        300,
    ),
    "bybit": SpotFeed(
        "BTCUSDT",
        "https://api.bybit.com/v5/market/kline",
        ("symbol", "BTCUSDT"),
        "interval",
        {**_MINUTES, "1d": "D"},
        1000,
    ),
    "gate": SpotFeed(
        "BTC-USDT",
        "https://api.gateio.ws/api/v4/spot/candlesticks",
        ("currency_pair", "BTC_USDT"),
        "interval",
        _HOURS,
        1000,
    ),
    "kucoin": SpotFeed(
        "BTC-USDT",
        "https://api.kucoin.com/api/v1/market/candles",
        ("symbol", "BTC-USDT"),
        "type",
        _LONG_HOURS,
        1500,
        None,
    ),
    "bitget": SpotFeed(
        "BTCUSDT",
        "https://api.bitget.com/api/v2/spot/market/candles",
        ("symbol", "BTCUSDT"),
        "granularity",
        {**_HOURS, "1d": "1Dutc"},
        1000,
    ),
    "htx": SpotFeed(
        "BTCUSDT",
        "https://api.htx.com/market/history/kline",
        ("symbol", "btcusdt"),
        "period",
        {"1h": "60min", "4h": "4hour", "1d": "1day"},
        2000,
        "size",
    ),
    "cryptocom": SpotFeed(
        "BTC-USDT",
        "https://api.crypto.com/exchange/v1/public/get-candlestick",
        ("instrument_name", "BTC_USDT"),
        "timeframe",
        {**_HOURS, "1d": "1D"},
        300,
        "count",
    ),
    "lbank": SpotFeed(
        "BTC-USDT",
        "https://api.lbank.info/v2/kline.do",
        ("symbol", "btc_usdt"),
        "type",
        {"1h": "hour1", "4h": "hour4", "1d": "day1"},
        1000,
        "size",
    ),
    "binanceus": SpotFeed(
        "BTCUSD", "https://api.binance.us/api/v3/klines", ("symbol", "BTCUSD"), "interval", _HOURS, 1000
    ),
    "phemex": SpotFeed(
        "BTCUSDT",
        "https://api.phemex.com/exchange/public/md/v2/kline",
        ("symbol", "sBTCUSDT"),
        "resolution",
        {"1h": "3600", "4h": "14400", "1d": "86400"},
        1000,
    ),
    "bingx": SpotFeed(
        "BTC-USDT",
        "https://open-api.bingx.com/openApi/spot/v1/market/kline",
        ("symbol", "BTC-USDT"),
        "interval",
        _HOURS,
        1000,
    ),
    "coinex": SpotFeed(
        "BTCUSDT", "https://api.coinex.com/v2/spot/kline", ("market", "BTCUSDT"), "period", _LONG_HOURS, 1000
    ),
    "bitmart": SpotFeed(
        "BTC-USDT",
        "https://api-cloud.bitmart.com/spot/quotation/v3/lite-klines",
        ("symbol", "BTC_USDT"),
        "step",
        _MINUTES,
        200,
    ),
    "weex": SpotFeed(
        "BTCUSDT",
        "https://api-spot.weex.com/api/v3/market/klines",
        ("symbol", "BTCUSDT"),
        "interval",
        _HOURS,
        1000,
        None,
    ),
}


# Pack/cache identities and venue wire symbols for the additional verified spot markets.
_EXTRA_SYMBOLS = {
    "okx": {"ETH-USDT": "ETH-USDT", "SOL-USDT": "SOL-USDT"},
    "bybit": {"ETHUSDT": "ETHUSDT", "SOLUSDT": "SOLUSDT"},
    "gate": {"ETH-USDT": "ETH_USDT", "SOL-USDT": "SOL_USDT"},
    "kucoin": {"ETH-USDT": "ETH-USDT", "SOL-USDT": "SOL-USDT"},
}


def supported_spot_pairs(venue: str) -> tuple[str, ...]:
    feed = SPOT_FEEDS.get(venue)
    return (feed.pair, *_EXTRA_SYMBOLS.get(venue, {})) if feed else ()


def _spot_feed(venue: str, pair: str) -> SpotFeed | None:
    feed = SPOT_FEEDS.get(venue)
    if feed is None or pair == feed.pair:
        return feed
    symbol = _EXTRA_SYMBOLS.get(venue, {}).get(pair)
    return replace(feed, pair=pair, symbol=(feed.symbol[0], symbol)) if symbol else None


class PublicGet(Protocol):
    def get(self, url: str, headers: dict[str, str]) -> Any: ...


class PublicCandleTransport:
    """Read one bounded response, preserving JSON decimal prices and volumes."""

    def get(self, url: str, headers: dict[str, str]) -> Any:
        request = urllib.request.Request(url, headers={"user-agent": "krellbot/0.1", **headers})
        return read_public_json(request)


def read_public_json(request: urllib.request.Request) -> Any:
    from krellbot.tls import urlopen

    max_bytes = 2 * 1024 * 1024
    with urlopen(request, timeout=20) as response:
        body = response.read(max_bytes + 1)
    if len(body) > max_bytes:
        raise ValueError("spot candles: response exceeds byte limit")
    return json.loads(body, parse_float=Decimal)


def public_transport_for(venue: str):
    """Choose the GET interface expected by the venue's public candle endpoint."""
    if venue == "hyperliquid":
        from krellbot.data.hyperliquid_public import SpotInfoTransport

        return SpotInfoTransport()
    if venue in SPOT_FEEDS:
        return PublicCandleTransport()
    if venue == "coinbase":
        from krellbot.data.coinbase_public import HttpTransport

        return HttpTransport()
    from krellbot.venues.kraken import HttpTransport

    return HttpTransport()


def _rows(venue: str, payload: Any, feed: SpotFeed, interval: str) -> Any:
    symbol = feed.symbol[1]
    if venue in {"gate", "binanceus", "weex", "hollaex"}:
        return payload
    if not isinstance(payload, dict):
        raise TypeError("spot candles: expected an exchange response")
    if venue == "bybit":
        result = payload.get("result", {})
        if (
            type(payload.get("retCode")) is int
            and payload["retCode"] == 0
            and result.get("category") == "spot"
            and result.get("symbol") == symbol
        ):
            return result["list"]
    elif venue == "phemex":
        if type(payload.get("code")) is int and payload["code"] == 0:
            return payload["data"]["rows"]
    elif venue == "cryptocom":
        result = payload.get("result", {})
        # The published v1 schema uses an integer status and the example
        # serializes it as text with the period in quantity-suffix order.
        alternate = {"1h": "H1", "4h": "H4", "1D": "D1"}[interval]
        if (
            type(payload.get("code")) in (int, str)
            and payload["code"] in (0, "0")
            and result.get("instrument_name") == symbol
            and result.get("interval") in (interval, alternate)
        ):
            return result["data"]
    elif venue == "htx":
        if payload.get("status") == "ok" and payload.get("ch") == f"market.{symbol}.kline.{interval}":
            return payload["data"]
    elif venue == "lbank":
        if payload.get("result") in ("true", True) and payload.get("error_code") in (0, "0"):
            return payload["data"]
    else:
        success = {"okx": "0", "kucoin": "200000", "bitget": "00000", "coinex": 0, "bitmart": 1000, "bingx": 0}
        if type(payload.get("code")) is type(success[venue]) and payload["code"] == success[venue]:
            return payload["data"]
    raise ValueError("spot candles: exchange refused request or returned another market")


def _values(venue: str, row: Any, interval: str) -> tuple[Candle, bool]:
    """Opening timestamp (milliseconds), OHLC, base volume and provider confirmation."""
    confirmed = True
    if venue in {"cryptocom", "htx", "coinex", "hollaex"}:
        if not isinstance(row, dict):
            raise ValueError("spot candles: expected a candle object")
        if venue == "hollaex":
            if row["symbol"] != "btc-usdt":
                raise ValueError("spot candles: wrong market")
            stamp = datetime.fromisoformat(row["time"].replace("Z", "+00:00"))
            if stamp.utcoffset() != timedelta(0):
                raise ValueError("spot candles: expected UTC time")
            row = {**row, "ts_ms": int(stamp.timestamp()) * 1000 + stamp.microsecond // 1000}
            keys = ("ts_ms", "open", "high", "low", "close", "volume")
        elif venue == "coinex":
            if row["market"] != SPOT_FEEDS[venue].symbol[1]:
                raise ValueError("spot candles: wrong market")
            keys = ("created_at", "open", "high", "low", "close", "volume")
        elif venue == "htx":
            keys = ("id", "open", "high", "low", "close", "amount")
        else:
            keys = ("t", "o", "h", "l", "c", "v")
        ts, op, high, low, close, volume = (row[k] for k in keys)
    else:
        if not isinstance(row, list) or len(row) < 6:
            raise ValueError("spot candles: short or malformed row")
        if venue == "gate":
            ts, _, close, high, low, op, volume = row[:7]
            if len(row) > 7:
                if row[7] not in ("true", "false"):
                    raise ValueError("spot candles: invalid close flag")
                confirmed = row[7] == "true"
        elif venue == "phemex":
            from krellbot.data.phemex import decode_kline

            ts, op, high, low, close, volume = decode_kline(row, int(interval))
        elif venue == "kucoin":
            ts, op, close, high, low, volume = row[:6]
        else:
            ts, op, high, low, close, volume = row[:6]
        if venue == "okx":
            if len(row) != 9 or row[8] not in ("0", "1"):
                raise ValueError("spot candles: invalid confirm flag")
            confirmed = row[8] == "1"
    if type(ts) not in (int, str) or not str(ts).isascii() or not str(ts).isdigit():
        raise ValueError("spot candles: invalid opening timestamp")
    ts_ms = int(ts) * (1000 if venue in {"gate", "htx", "kucoin", "lbank", "bitmart", "phemex"} else 1)
    return validated_candle(ts_ms, op, high, low, close, volume), confirmed


def validated_candle(ts_ms: int, op: Any, high: Any, low: Any, close: Any, volume: Any) -> Candle:
    op, high, low, close, volume = (Decimal(str(value)) for value in (op, high, low, close, volume))
    if not all(x.is_finite() for x in (op, high, low, close, volume)):
        raise ValueError("spot candles: non-finite value")
    if not (0 < low <= min(op, close) <= max(op, close) <= high and volume >= 0):
        raise ValueError("spot candles: inconsistent price or volume")
    return Candle(ts_ms, op, high, low, close, volume)


def fetch_spot_candles(
    venue: str, pair: str, timeframe: str, transport: PublicGet, *, include_forming: bool = False
) -> list[Candle]:
    feed = _spot_feed(venue, pair)
    if feed is None or timeframe not in feed.intervals:
        raise ValueError("spot candles: unsupported market or timeframe")
    interval = feed.intervals[timeframe]
    now = time.time_ns() // 1_000_000
    query = {feed.symbol[0]: feed.symbol[1], feed.interval_key: interval}
    if feed.limit_key:
        query[feed.limit_key] = str(feed.max_rows)
    if venue == "bybit":
        query["category"] = "spot"
    elif venue == "cryptocom":
        query["start_ts"] = str((now // TF_MS[timeframe] - feed.max_rows + 1) * TF_MS[timeframe])
        query["end_ts"] = str(now)
    elif venue == "hollaex":
        query["from"] = str((now // TF_MS[timeframe] - feed.max_rows + 1) * TF_MS[timeframe] // 1000)
        query["to"] = str(now // 1000)
    elif venue == "lbank":
        query["time"] = str((now // TF_MS[timeframe] - feed.max_rows + 1) * TF_MS[timeframe] // 1000)
    payload = transport.get(f"{feed.url}?{urlencode(query)}", {})
    try:
        rows = _rows(venue, payload, feed, interval)
        if not isinstance(rows, list) or len(rows) > feed.max_rows:
            raise ValueError("spot candles: invalid response length")
        candles = {}
        for row in rows:
            candle, confirmed = _values(venue, row, interval)
            forming = is_forming(candle, timeframe, now)
            if candle.ts_ms > now or (forming and not include_forming) or (not forming and not confirmed):
                continue
            if candles.setdefault(candle.ts_ms, candle) != candle:
                raise ValueError("spot candles: conflicting bars at one timestamp")
    except (IndexError, KeyError, TypeError, AttributeError, InvalidOperation) as exc:
        raise ValueError("spot candles: invalid exchange response") from exc
    return sorted(candles.values(), key=lambda c: c.ts_ms)


PAGED_SPOT_VENUES = frozenset({"okx", "bybit"})
MAX_HISTORY_BARS = 1500
MAX_HISTORY_PAGES = 8


@dataclass(frozen=True)
class SpotHistory:
    candles: list[Candle]
    pages: int
    end_reason: str


def fetch_spot_history(venue: str, pair: str, timeframe: str, transport: PublicGet, *, bars: int) -> SpotHistory:
    """Page backwards from the newest venue observation, following actual bar times."""
    feed = _spot_feed(venue, pair)
    if venue not in PAGED_SPOT_VENUES or feed is None or timeframe not in feed.intervals:
        raise ValueError("spot history: unsupported market or timeframe")
    if type(bars) is not int or not 1 <= bars <= MAX_HISTORY_BARS:
        raise ValueError("spot history: invalid bar count")
    interval = feed.intervals[timeframe]
    url = "https://www.okx.com/api/v5/market/history-candles" if venue == "okx" else feed.url
    query = {feed.symbol[0]: feed.symbol[1], feed.interval_key: interval}
    if venue == "bybit":
        query["category"] = "spot"
    now = time.time_ns() // 1_000_000
    closed: dict[int, Candle] = {}
    boundary: int | None = None
    reason = "request_limit"
    for page in range(1, MAX_HISTORY_PAGES + 1):
        # Leave one place for the current forming candle or a repeated boundary.
        limit = min(feed.max_rows, bars - len(closed) + 1)
        query["limit"] = str(limit)
        if boundary is not None:
            if venue == "okx":
                query["after"] = str(boundary)
            else:
                query["end"] = str(boundary - 1)
        payload = transport.get(f"{url}?{urlencode(query)}", {})
        rows = _rows(venue, payload, feed, interval)
        if not isinstance(rows, list) or len(rows) > limit:
            raise ValueError("spot history: invalid page size")
        if not rows:
            reason = "provider_page_end"
            break
        earliest = None
        for raw in rows:
            candle, confirmed = _values(venue, raw, interval)
            stamp = candle.ts_ms
            earliest = stamp if earliest is None else min(earliest, stamp)
            if boundary is not None and stamp > boundary:
                raise ValueError("spot history: response exceeds the requested cursor")
            if stamp > now or is_forming(candle, timeframe, now) or not confirmed:
                continue
            if closed.setdefault(stamp, candle) != candle:
                raise ValueError("spot history: conflicting duplicate candle")
        if boundary is not None and earliest >= boundary:
            raise ValueError("spot history: provider cursor did not advance")
        if len(closed) >= bars:
            reason = "complete"
            break
        # A venue may cap an individual response below our requested limit.
        # Ask for earlier observations until the source returns an empty page.
        if earliest == 0:
            reason = "provider_page_end"
            break
        boundary = earliest
    candles = sorted(closed.values(), key=lambda candle: candle.ts_ms)
    return SpotHistory(candles[-bars:], page, reason)
