"""Bounded, independent full-book observations. Incremental messages never seed depth."""

from __future__ import annotations

import hashlib
import json
import math
from decimal import Context, Decimal, localcontext

from krellbot.data import spot_books
from krellbot.data.kalshi_public import _book_levels
from krellbot.domain.event_prices import BUY_NO, BUY_YES, SELL_NO, SELL_YES, EventContractBook, decimal_text
from krellbot.predictions.polymarket import _levels, valid_recorded_identity

MAX_DELAY_MS = 15_000
KRAKEN = {"XBTUSD": "BTC/USD", "XBTEUR": "BTC/EUR", "ETHUSD": "ETH/USD", "ETHEUR": "ETH/EUR"}


def choose_mode(rest, stream):
    """Inputs are paired end-to-end age observations. A missing observation is a failed trial."""
    if len(rest) != len(stream) or len(stream) < 30:
        return "rest"
    if any(type(n) is not int or n < 0 for series in (rest, stream) for n in series):
        return "rest"
    index = math.ceil(0.95 * len(rest)) - 1
    return "stream" if sorted(stream)[index] < sorted(rest)[index] else "rest"


def _kalshi(key, raw, at):
    if raw["type"] != "orderbook_snapshot" or any(type(raw[k]) is not int or raw[k] < 1 for k in ("seq", "sid")):
        raise ValueError
    msg = raw["msg"]
    if msg["market_ticker"] != key:
        raise ValueError
    yes = list(_book_levels(msg["yes_dollars_fp"]))
    no = list(_book_levels(msg["no_dollars_fp"]))
    if any(len({p for p, _ in leg}) != len(leg) or any(q <= 0 for _, q in leg) for leg in (yes, no)):
        raise ValueError
    book = EventContractBook.from_leg_bids(yes, no)
    result = {"observed_at_ms": at}
    for side, intent in (("yes_bids", SELL_YES), ("yes_asks", BUY_YES), ("no_bids", SELL_NO), ("no_asks", BUY_NO)):
        result[side] = [
            {"price": decimal_text(r.price.normalize()), "quantity": decimal_text(r.qty.normalize())}
            for r in book.executable(intent)
        ]
    return result


def _poly(key, instrument, raw, at):
    if not valid_recorded_identity(instrument, key) or not isinstance(raw, list) or len(raw) != 2:
        raise ValueError
    by_asset = {item["asset_id"]: item for item in raw}
    result = {"observed_at_ms": at}
    for leg in ("yes", "no"):
        msg = by_asset[instrument[leg + "_asset_id"]]
        if msg["event_type"] != "book" or msg["market"].lower() != instrument["condition_id"]:
            raise ValueError
        stamp = msg["timestamp"]
        if not isinstance(stamp, str) or not stamp.isascii() or not stamp.isdigit() or not 0 < int(stamp) <= at:
            raise ValueError
        result["observed_at_ms"] = min(result["observed_at_ms"], int(stamp))
        for side in ("bids", "asks"):
            result[leg + "_" + side] = _levels(msg[side], bids=side == "bids")
    return result


def _spot(provider, key, raw, at, blob):
    if not spot_books.supported(provider, key) or raw["type"] != "snapshot":
        raise ValueError
    if provider == "kraken":
        (message,) = raw["data"]
        if raw["channel"] != "book" or message["symbol"] != KRAKEN[key]:
            raise ValueError
        sides = {side: [[str(row["price"]), str(row["qty"])] for row in message[side]] for side in ("asks", "bids")}
    else:
        if raw["product_id"] != key or raw.get("auction_mode", False) is not False:
            raise ValueError
        sides = {side: raw[side] for side in ("asks", "bids")}
    result = {}
    for side, levels in sides.items():
        if not isinstance(levels, list) or not all(isinstance(r, list) and len(r) == 2 for r in levels):
            raise ValueError
        result[side] = spot_books._levels([r + [1] for r in levels], asks=side == "asks")
    if Decimal(result["bids"][0][0]) >= Decimal(result["asks"][0][0]):
        raise ValueError
    return {
        "schema_version": "stream/1",
        "venue": provider,
        "pair": key,
        "status": "observed",
        "observed_ms": at,
        "max_levels_per_side": spot_books.DEPTH,
        "truncated": any(len(s) > spot_books.DEPTH for s in sides.values()),
        "source_sequence": None,
        "payload_sha256": hashlib.sha256(blob).hexdigest(),
        **result,
    }


def _decode(provider, key, instrument, blob, at, now):
    if (
        type(at) is not int
        or at < 0
        or not 0 <= now - at <= MAX_DELAY_MS
        or not isinstance(blob, bytes)
        or len(blob) > 4 * 1024 * 1024
    ):
        raise ValueError
    raw = json.loads(blob.decode("utf-8"), object_pairs_hook=spot_books._unique, parse_float=Decimal)
    if provider in ("kraken", "coinbase"):
        return _spot(provider, key, raw, at, blob)
    if provider == "kalshi":
        result = _kalshi(key, raw, at)
    elif provider == "polymarket":
        result = _poly(key, instrument, raw, at)
    else:
        raise ValueError
    if now - result["observed_at_ms"] > MAX_DELAY_MS:
        raise ValueError
    for leg in ("yes", "no"):
        bids, asks = result[leg + "_bids"], result[leg + "_asks"]
        if bids and asks and Decimal(bids[0]["price"]) >= Decimal(asks[0]["price"]):
            raise ValueError
    return {**result, "provider": provider, "market_id": key}


class StreamBooks:
    """The caller supplies the existing budgeted REST operation. Its failures propagate unchanged."""

    def __init__(self, receive, *, clock_ms, mode="rest"):
        if mode not in ("rest", "stream"):
            raise ValueError("Unknown book mode.")
        self.receive, self.clock, self.mode = receive, clock_ms, mode
        self.counts = {"stream": 0, "rest": 0, "fallback": 0}

    def read(self, provider, key, rest, instrument=None):
        if self.mode == "stream":
            try:
                raw, received = self.receive(provider, key, instrument)
                with localcontext(Context(prec=48)):
                    result = _decode(provider, key, instrument, raw, received, self.clock())
            except (
                ArithmeticError,
                AttributeError,
                KeyError,
                IndexError,
                OSError,
                TypeError,
                ValueError,
                RecursionError,
            ):
                self.counts["fallback"] += 1
            else:
                self.counts["stream"] += 1
                return result
        self.counts["rest"] += 1
        return rest()
