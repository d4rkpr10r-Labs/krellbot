"""Check one public order book snapshot from a stream, or make one REST read instead (ADR 0406).

A library only. Nothing here connects to a stream, and no screen, worker or recording uses it yet. The
caller supplies ``receive``, which returns one frame and its local receipt time, and the REST read to
fall back on. Incremental messages never seed depth. Until a versioned stream format exists, no stream
book can pass for a REST book, so nothing can record, price or show one.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from decimal import Decimal

from krellbot.data import spot_books
from krellbot.data.kalshi_public import _book_levels, _ticker
from krellbot.domain.event_prices import BUY_NO, BUY_YES, SELL_NO, SELL_YES, EventContractBook, decimal_text
from krellbot.predictions.polymarket import _levels, valid_recorded_identity
from krellbot.predictions.public_http import MAX_BODY

# A frame received longer ago than this is stale.
MAX_DELAY_MS = 15_000
# The longest JSON number a book needs: an amount has at most 12 digits, a point and 18 decimals, a
# sequence at most 20 digits. A longer number refuses the frame before it is converted.
_NUMBER = 40
# A Polymarket book time, as the REST reader accepts it.
_STAMP = re.compile(r"[1-9][0-9]{0,15}")
# Kraken's v2 stream names these pairs differently from its REST Depth reply. Other pairs read REST.
KRAKEN = {"XBTUSD": "BTC/USD", "XBTEUR": "BTC/EUR", "ETHUSD": "ETH/USD", "ETHEUR": "ETH/EUR"}


def choose_mode(rest, stream):
    """The default transport from paired end-to-end ages in ms, one pair per trial.

    Streaming needs at least 30 complete pairs and a strictly lower nearest-rank p95. Unknown, unpaired,
    failed (None) or tied evidence keeps REST.
    """
    if not isinstance(rest, (list, tuple)) or not isinstance(stream, (list, tuple)):
        return "rest"
    if len(rest) != len(stream) or len(stream) < 30:
        return "rest"
    if any(type(n) is not int or n < 0 for series in (rest, stream) for n in series):
        return "rest"
    index = math.ceil(0.95 * len(rest)) - 1
    return "stream" if sorted(stream)[index] < sorted(rest)[index] else "rest"


def _integer(text):
    if len(text) > _NUMBER:
        raise ValueError("JSON number too long")
    return int(text)


def _decimal(text):
    if len(text) > _NUMBER:
        raise ValueError("JSON number too long")
    return Decimal(text)


def _amount_text(value):
    """Exact plain text for an amount, which Kraken's stream sends as a JSON number. Never a float."""
    if isinstance(value, str):
        return value
    if type(value) is int:
        return str(value)
    # Within the REST reader's bounds before it is written out, so 1e999999999 never expands.
    if isinstance(value, Decimal) and value.is_finite() and value.as_tuple().exponent >= -18 and value.adjusted() < 12:
        return format(value, "f")
    raise ValueError("Unsupported amount")


def _kalshi(key, raw, at):
    if raw["type"] != "orderbook_snapshot" or any(type(raw[k]) is not int or raw[k] < 1 for k in ("seq", "sid")):
        raise ValueError
    msg = raw["msg"]
    # The key is checked as the REST reader checks it before a request.
    if msg["market_ticker"] != _ticker(key):
        raise ValueError
    book = EventContractBook.from_leg_bids(_book_levels(msg["yes_dollars_fp"]), _book_levels(msg["no_dollars_fp"]))
    # The snapshot has no book time, so its age starts at local receipt.
    result = {"observed_at_ms": at, "received_at_ms": at, "clock": "local_receipt"}
    # Each level reads as KalshiPublic.get_book writes it.
    for side, intent in (("yes_bids", SELL_YES), ("yes_asks", BUY_YES), ("no_bids", SELL_NO), ("no_asks", BUY_NO)):
        result[side] = [
            {"price": decimal_text(r.price), "quantity": decimal_text(r.qty)} for r in book.executable(intent)
        ]
    return result


def _poly(key, instrument, raw, at):
    if not valid_recorded_identity(instrument, key) or not isinstance(raw, list) or len(raw) != 2:
        raise ValueError
    by_asset = {item["asset_id"]: item for item in raw}
    result = {"observed_at_ms": at, "received_at_ms": at, "clock": "provider"}
    for leg in ("yes", "no"):
        msg = by_asset[instrument[leg + "_asset_id"]]
        market, stamp = msg["market"], msg["timestamp"]
        # As the REST reader checks them, and a book time no later than its receipt.
        if msg["event_type"] != "book" or not isinstance(market, str) or market.lower() != instrument["condition_id"]:
            raise ValueError
        if not _STAMP.fullmatch(str(stamp)) or int(stamp) > at:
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
        sides = {
            side: [[_amount_text(row["price"]), _amount_text(row["qty"])] for row in message[side]]
            for side in ("asks", "bids")
        }
    else:
        if raw["product_id"] != key or raw.get("auction_mode", False) is not False:
            raise ValueError
        sides = {side: raw[side] for side in ("asks", "bids")}
    book = {}
    for side, levels in sides.items():
        if not isinstance(levels, list) or not all(isinstance(r, list) and len(r) == 2 for r in levels):
            raise ValueError
        # The REST reader's own check. The stream sends no order count, so each level gets a placeholder.
        book[side] = spot_books._levels([[*r, 1] for r in levels], asks=side == "asks")
    if Decimal(book["bids"][0][0]) >= Decimal(book["asks"][0][0]):
        raise ValueError
    # No schema, status or exchange sequence: a stream book can never pass for a recorded REST book.
    return {
        "transport": "stream",
        # No book time, so the age starts at local receipt.
        "clock": "local_receipt",
        "venue": provider,
        "pair": key,
        "observed_ms": at,
        "max_levels_per_side": spot_books.DEPTH,
        "truncated": any(len(s) > spot_books.DEPTH for s in sides.values()),
        "payload_sha256": hashlib.sha256(blob).hexdigest(),
        **book,
    }


def _decode(provider, key, instrument, blob, at, now):
    if (
        type(at) is not int
        or type(now) is not int
        or at < 0
        or not 0 <= now - at <= MAX_DELAY_MS
        or not isinstance(blob, bytes)
        or len(blob) > MAX_BODY
    ):
        raise ValueError
    raw = json.loads(
        blob.decode("utf-8"),
        object_pairs_hook=spot_books._unique,
        parse_constant=spot_books._finite,
        parse_float=_decimal,
        parse_int=_integer,
    )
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
    # `venue`, never `provider`: every reader of a REST event book (capture, paper runs and the book
    # screen) checks `provider` before it uses a book, so none can record, price or show this one.
    return {"transport": "stream", "venue": provider, "market_id": key, **result}


class StreamBooks:
    """Read a book by stream or by REST. REST is the default.

    ``receive(provider, key, instrument)`` returns one frame's bytes and its local receipt time in ms.
    ``rest`` is the existing REST read of the same book, with its own bounds, deadline and request budget.
    A failed stream read, or a frame that fails a check, falls back to exactly one call of ``rest``,
    whose result or error is returned unchanged. ``last_fallback`` keeps the class name of the error
    behind the latest fallback, never its text, so a wiring bug stays visible.
    """

    def __init__(self, receive, *, clock_ms, mode="rest"):
        if mode not in ("rest", "stream"):
            raise ValueError("Unknown book mode.")
        self.receive, self.clock, self.mode = receive, clock_ms, mode
        self.counts = {"stream": 0, "rest": 0, "fallback": 0}
        self.last_fallback = None

    def read(self, provider, key, rest, instrument=None):
        if self.mode == "stream":
            try:
                frame, received = self.receive(provider, key, instrument)
                book = _decode(provider, key, instrument, frame, received, self.clock())
            except Exception as exc:  # noqa: BLE001 - any failed read or refused frame falls back once
                self.counts["fallback"] += 1
                self.last_fallback = type(exc).__name__
            else:
                self.counts["stream"] += 1
                return book
        self.counts["rest"] += 1
        return rest()
