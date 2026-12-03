"""Bounded public prints and trade-price candles across Kalshi's archive cutoffs."""

from __future__ import annotations

import re
import time
from itertools import pairwise
from urllib.parse import quote, urlencode

from krellbot.data.kalshi_public import BASE_URL, _cursor, _rows, _ticker, _time
from krellbot.domain.event_prices import parse_fixed_point
from krellbot.predictions.public_http import FixtureTransport, PredictionReadError, PublicPredictionTransport

TRADE_PAGE_SIZE = 500
TRADE_PAGE_CAP = 4  # Per tier. A continuing cursor produces an explicit incomplete result.
CANDLE_PAGE_PERIODS = 500
MAX_CANDLE_PERIODS = 1500
MAX_SECONDS = 7 * 86400
_LIMITATIONS = [
    "Trades and candles do not contain historical order-book depth or queue position.",
    "These records cannot be used to simulate fills in prediction replay.",
]
_TRADE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")


def _fixed(value, places):
    if not isinstance(value, str) or len(value) > 32:
        raise ValueError("invalid fixed-point field")
    number = parse_fixed_point("history", value, max_places=places)
    if number.is_signed():
        raise ValueError("negative value")
    # Equal decimal values from the two API schemas must deduplicate exactly.
    return value.rstrip("0").rstrip(".") if "." in value else value


def _unique(index, key, row):
    if key in index and index[key] != row:
        raise ValueError("inconsistent overlapping observations")
    index[key] = row


def _trade(raw, ticker):
    if raw["ticker"] != ticker or not _TRADE_ID.fullmatch(raw["trade_id"]):
        raise ValueError("unexpected trade identity")
    qty = _fixed(raw["count_fp"], 2)
    if qty == "0":
        raise ValueError("zero executed quantity")
    return {
        "trade_id": raw["trade_id"],
        "at_ms": _time(raw["created_time"]),
        "yes_price": _fixed(raw["yes_price_dollars"], 6),
        "no_price": _fixed(raw["no_price_dollars"], 6),
        "quantity": qty,
    }


def _trades(get, ticker, start, end, cutoff):
    boundary = cutoff // 1000
    # The provider filters on seconds and timestamps can be fractional.
    # Include the cutoff second in both tiers; retain each trade ID once.
    partitions = []
    if end >= boundary:
        partitions.append(("live", "/markets/trades", max(start, boundary), end))
    if start * 1000 < cutoff:
        partitions.append(("historical", "/historical/trades", start, min(end, boundary)))
    index = {}
    gaps = []
    for _, path, low, high in partitions:
        params = {"ticker": ticker, "min_ts": max(0, low - 1), "max_ts": high + 1, "limit": TRADE_PAGE_SIZE}
        seen = set()
        for _ in range(TRADE_PAGE_CAP):
            page = get(path, params)
            rows = _rows(page["trades"])
            if len(rows) > TRADE_PAGE_SIZE:
                raise ValueError("oversized trade page")
            for raw in rows:
                trade = _trade(raw, ticker)
                if low <= trade["at_ms"] // 1000 <= high:
                    _unique(index, trade["trade_id"], trade)
            cursor = _cursor(page["cursor"])
            if not cursor:
                break
            if cursor in seen:
                gaps.append({"start_ts": low, "end_ts": high, "reason": "Provider repeated a trade page cursor."})
                break
            seen.add(cursor)
            params["cursor"] = cursor
        else:
            gaps.append(
                {"start_ts": low, "end_ts": high, "reason": "Trade page limit reached. Request a smaller interval."}
            )
    rows = sorted(index.values(), key=lambda row: (row["at_ms"], row["trade_id"]))
    complete = not gaps
    if not rows and complete:
        gaps.append({"start_ts": start, "end_ts": end, "reason": "The provider returned no trades for this interval."})
    return rows, [p[0] for p in partitions], gaps, complete


def _candle_route(get, ticker, cutoff):
    identifier = quote(ticker, safe="")
    try:
        market = get("/markets/" + identifier)["market"]
        archived = False
    except PredictionReadError as exc:
        if exc.status != 404:
            raise
        market = get("/historical/markets/" + identifier)["market"]
        archived = True
    if market["ticker"] != ticker:
        raise ValueError("unexpected market identity")
    settled = market.get("settlement_ts")
    if archived or (settled is not None and _time(settled) < cutoff):
        return "historical", f"/historical/markets/{identifier}/candlesticks"
    event_id = _ticker(market["event_ticker"])
    event = get("/events/" + quote(event_id, safe=""))["event"]
    if event["event_ticker"] != event_id:
        raise ValueError("unexpected event identity")
    series = quote(_ticker(event["series_ticker"]), safe="")
    return "live", f"/series/{series}/markets/{identifier}/candlesticks"


def _candle(raw, historical):
    at = raw["end_period_ts"]
    if type(at) is not int or at < 0:
        raise ValueError("invalid candle end")
    prices = raw["price"]
    if not isinstance(prices, dict):
        raise TypeError("invalid trade-price distribution")
    row = {"at_ms": at * 1000, "volume": _fixed(raw["volume" if historical else "volume_fp"], 2)}
    for key in ("open", "high", "low", "close"):
        field = key if historical else key + "_dollars"
        value = prices[field] if historical else prices.get(field)
        row[key] = None if value is None else _fixed(value, 6)
    return row


def _candles(get, ticker, start, end, period, cutoff):
    tier, path = _candle_route(get, ticker, cutoff)
    step = period * 60
    left = start
    index = {}
    while True:
        right = min(left + CANDLE_PAGE_PERIODS * step, end)
        page = get(path, {"start_ts": left, "end_ts": right, "period_interval": period})
        if page["ticker"] != ticker:
            raise ValueError("unexpected candle market")
        records = _rows(page["candlesticks"])
        if len(records) > CANDLE_PAGE_PERIODS + 2:
            raise ValueError("oversized candle page")
        for raw in records:
            row = _candle(raw, tier == "historical")
            at = row["at_ms"] // 1000
            if not left <= at <= right:
                raise ValueError("candle outside requested interval")
            _unique(index, at, row)
        if right == end:
            break
        left = right  # Both endpoints include end-period timestamps on the boundary.
    rows = [index[at] for at in sorted(index)]
    gaps = []
    if not rows:
        gaps.append({"start_ts": start, "end_ts": end, "reason": "The provider returned no candles for this interval."})
    else:
        # Describe spans between observed ends. Daily provider bars need not
        # be aligned to UTC midnight; never fill a missing bar or infer trades.
        ends = sorted(index)
        empty_intervals = []
        if ends[0] - start >= step:
            empty_intervals.append((start, ends[0] - 1))
        for a, b in pairwise(ends):
            if b - a >= 2 * step:
                empty_intervals.append((a + 1, b - 1))
        if end - ends[-1] >= step:
            empty_intervals.append((ends[-1] + 1, end))
        gaps.extend(
            {"start_ts": a, "end_ts": b, "reason": "No candle ends were returned in this interval."}
            for a, b in empty_intervals
        )
    return rows, [tier], gaps, True


def read_history(home, market_id, params, *, offline, transport=None):
    """Return a bounded research export. All HTTP requests are fixed-host public GETs."""
    invalid = PredictionReadError(
        400,
        "invalid_history_request",
        "Use a Kalshi ticker, trades or candles, and a range of up to seven days in Unix seconds.",
    )
    resource = params.get("resource")
    try:
        _ticker(market_id)
        if (
            params.get("provider", "kalshi") != "kalshi"
            or resource not in ("trades", "candles")
            or set(params) - {"provider", "resource", "start_ts", "end_ts", "period_minutes"}
            or not all(re.fullmatch(r"[0-9]{1,10}", params.get(key, "")) for key in ("start_ts", "end_ts"))
        ):
            raise ValueError
        start, end = int(params["start_ts"]), int(params["end_ts"])
        if not start < end <= int(time.time()) or end - start > MAX_SECONDS:
            raise ValueError
        period = None
        if resource == "candles":
            if params.get("period_minutes", "60") not in ("1", "60", "1440"):
                raise ValueError
            period = int(params.get("period_minutes", "60"))
            if end - start > MAX_CANDLE_PERIODS * period * 60:
                raise PredictionReadError(
                    400,
                    "invalid_history_request",
                    "Choose a shorter interval or a longer candle period (maximum 1,500 periods).",
                )
        elif "period_minutes" in params:
            raise ValueError
    except (ValueError, TypeError):
        raise invalid from None

    if offline:
        transport = FixtureTransport(home, "kalshi")
    elif transport is None:
        transport = PublicPredictionTransport("kalshi")

    def get(path, query=None):
        return transport.get_json(BASE_URL + path + ("?" + urlencode(query) if query else ""))

    try:
        cut = get("/historical/cutoff")
        cutoffs = {
            "market_settled_ms": _time(cut["market_settled_ts"]),
            "trades_created_ms": _time(cut["trades_created_ts"]),
        }
        if resource == "trades":
            rows, sources, gaps, complete = _trades(get, market_id, start, end, cutoffs["trades_created_ms"])
        else:
            rows, sources, gaps, complete = _candles(get, market_id, start, end, period, cutoffs["market_settled_ms"])
    except (TypeError, ValueError, KeyError, ArithmeticError, OverflowError, RecursionError) as exc:
        raise PredictionReadError(
            502, "prediction_bad_response", "Kalshi returned invalid historical market data."
        ) from exc
    return {
        "format": "kalshi-public-history-v1",
        "provider": "kalshi",
        "market_id": market_id,
        "origin": "Fixture" if offline else "Public",
        "resource": resource,
        "start_ts": start,
        "end_ts": end,
        "period_minutes": period,
        "cutoffs": cutoffs,
        "sources": sources,
        "rows": rows,
        "first_ms": rows[0]["at_ms"] if rows else None,
        "last_ms": rows[-1]["at_ms"] if rows else None,
        "gaps": gaps,
        "complete": complete,
        "limitations": _LIMITATIONS,
    }
