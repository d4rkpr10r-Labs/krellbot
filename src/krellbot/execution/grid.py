"""Pure grid replay. Each recording starts with fresh cash and no wallet permissions."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import (
    ROUND_DOWN,
    ROUND_HALF_EVEN,
    Context,
    Decimal,
    DivisionByZero,
    InvalidOperation,
    Overflow,
    localcontext,
)

from krellbot.backtest.receipt import pack_sha256 as digest
from krellbot.data.candles import TF_MS
from krellbot.domain.spot_fill_models import GRID_MODELS, declaration
from krellbot.pack import evaluate
from krellbot.pack.formats import pack_format
from krellbot.pack.lint import check_document
from krellbot.pack.model import Candle
from krellbot.pack.spot_plan import signal_rules

ZERO = Decimal(0)
LOT = Decimal("0.00000001")
OHLCV = {"open", "high", "low", "close", "volume"}
# Bounds keep one replay to seconds and its result to tens of megabytes. A year of
# hourly books at the recorder's 50 levels a side is 876,000 rows.
MAX_BOOK_ROWS = 1_000_000
MAX_FILLS = 100_000
# Every field is fixed, so the caller's decimal context never changes a result or a digest.
CONTEXT = Context(
    prec=60,
    rounding=ROUND_HALF_EVEN,
    Emin=-999999,
    Emax=999999,
    capitals=1,
    clamp=0,
    flags=[],
    traps=[InvalidOperation, DivisionByZero, Overflow],
)


def _number(value, *, allow_zero=False):
    if not isinstance(value, str) or not re.fullmatch(r"(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,12})?", value):
        raise ValueError("expected a fixed-point string")
    amount = Decimal(value)
    if not allow_zero and not amount:
        raise ValueError("expected a positive amount")
    return amount


def _book(book, expected_ms):
    """Check one recorded book and return its rows, best first."""
    if (
        not isinstance(book, dict)
        or set(book) != {"observed_at_ms", "asks", "bids"}
        or (type(book["observed_at_ms"]) is not int or book["observed_at_ms"] != expected_ms)
    ):
        raise ValueError("missing or unaligned book")
    depth = {}
    for side in ("asks", "bids"):
        rows = book[side]
        if not isinstance(rows, list) or len(rows) > 100:
            raise ValueError("invalid book side")
        levels = []
        for row in rows:
            if not isinstance(row, list) or len(row) != 2:
                raise ValueError("invalid book level")
            price, qty = map(_number, row)
            if levels and (price <= levels[-1][0] if side == "asks" else price >= levels[-1][0]):
                raise ValueError("unordered book")
            levels.append((price, qty))
        depth[side] = levels
    if depth["bids"] and depth["asks"] and depth["bids"][0][0] >= depth["asks"][0][0]:
        raise ValueError("crossed book")
    return depth


def _inputs(pack, tape, depth):
    if not isinstance(tape, dict) or set(tape) != {"venue", "pair", "timeframe", "cash", "fee_bps", "frames"}:
        raise ValueError("invalid grid recording")
    market = {"venue": tape["venue"], "pair": tape["pair"]}
    if market not in pack["markets"] or tape["timeframe"] != pack["timeframe"]:
        raise ValueError("recording market or timeframe mismatch")
    frames = tape["frames"]
    if not isinstance(frames, list) or not 2 <= len(frames) <= 100000:
        raise ValueError("expected 2–100000 frames")
    if type(tape["fee_bps"]) is not int or not 0 <= tape["fee_bps"] <= 10000:
        raise ValueError("invalid fee")
    period = TF_MS[pack["timeframe"]]
    candles = []
    book_rows = 0
    for row in frames:
        if not isinstance(row, dict) or set(row) != OHLCV | {"ts_ms"} | ({"book"} if depth else set()):
            raise ValueError("missing or extra candle or book fields")
        ts = row["ts_ms"]
        if type(ts) is not int or not 0 <= ts < 10**15 or (candles and ts != candles[-1].ts_ms + period):
            raise ValueError("expected consecutive timestamps")
        bar = Candle(ts, **{field: _number(row[field], allow_zero=field == "volume") for field in OHLCV})
        if not bar.low <= min(bar.open, bar.close) <= max(bar.open, bar.close) <= bar.high:
            raise ValueError("invalid candle range")
        candles.append(bar)
        if depth:
            # Every book is checked before any bar is replayed. The replay reads each again in turn.
            book = _book(row["book"], ts + period)
            book_rows += len(book["asks"]) + len(book["bids"])
            if book_rows > MAX_BOOK_ROWS:
                raise ValueError(f"expected at most {MAX_BOOK_ROWS} book rows")
    return _number(tape["cash"]), Decimal(tape["fee_bps"]) / 10000, candles


class Depth:
    """One side of the recorded books. Never assign a shown unit to two orders.

    As in event-contract paper fills, size taken at a price stays spent in later frames while that
    price is shown, capped by the shown size, so only an increase counts as new size. A spent price
    missing inside the shown rows resets. Absence beyond the deepest shown row proves nothing, so
    that size stays spent.
    """

    def __init__(self, asks):
        self.asks = asks
        self.beyond = []  # (price, spent) outside the shown rows, from the worst price to the best.
        self.spent = {}  # Spent size at each shown price, best first.
        self.rows = []  # [price, unspent] for this frame, best first.

    def show(self, rows):
        """Start a frame with its recorded rows."""
        # Last frame's prices are all better than anything kept beyond its rows.
        self.beyond += [(price, qty) for price, qty in reversed(self.spent.items()) if qty]
        carried = {}
        if rows:
            deepest = rows[-1][0]
            while self.beyond and (self.beyond[-1][0] <= deepest if self.asks else self.beyond[-1][0] >= deepest):
                price, qty = self.beyond.pop()
                carried[price] = qty
        else:
            self.beyond.clear()
        self.spent = {price: min(qty, carried.get(price, ZERO)) for price, qty in rows}
        self.rows = [[price, qty - self.spent[price]] for price, qty in rows if qty - self.spent[price] >= LOT]

    def take(self, wanted, limit=None):
        """Consume unspent size best first, never past the limit. Return (price, qty) pairs."""
        taken = []
        while self.rows and wanted >= LOT:
            row = self.rows[0]
            price = row[0]
            if limit is not None and (price > limit if self.asks else price < limit):
                break
            qty = min(wanted, row[1]).quantize(LOT, rounding=ROUND_DOWN)
            row[1] -= qty
            wanted -= qty
            self.spent[price] += qty
            taken.append((price, qty))
            if row[1] < LOT:
                self.rows.pop(0)
        return taken


def _text(value):
    return format(value, "f")


@dataclass
class Level:
    index: int
    buy: Decimal
    sell: Decimal
    budget: Decimal
    held: Decimal = ZERO
    basis: Decimal = ZERO
    realized: Decimal = ZERO
    stop: Decimal = ZERO
    pending: str = ""

    def status(self, close):
        return {
            "level": self.index,
            "buy": _text(self.buy),
            "sell": _text(self.sell),
            "held": _text(self.held),
            "realized": _text(self.realized),
            "unrealized": _text(self.held * close - self.basis),
            "stop": _text(self.stop) if self.held else None,
            "pending_exit": self.pending or None,
        }


def _orders(levels, signal, close, cash, fee):
    """Reserve even unfilled higher-priority buys before quoting the lower levels."""
    if not signal.long or any(level.pending for level in levels):
        return {}
    orders = {}
    for level in sorted(levels, key=lambda level: -level.buy):
        if level.held or close <= level.buy:
            continue
        unit = level.buy * (1 + fee)
        wanted = (min(cash, level.budget) / unit).quantize(LOT, rounding=ROUND_DOWN)
        if wanted:
            orders[level.index] = wanted
            cash -= wanted * unit
    return orders


def replay_grid(pack: dict, tape: dict, *, frozen: frozenset = frozenset(), close_ms: int | None = None) -> dict:
    """Replay a validated 1.1 grid over one recording. Malformed input raises ValueError.

    Only a forward paper account (``application.forward``) passes the other two. ``frozen`` holds the opening times
    of bars that place no new buy. From the first bar opening at or after ``close_ms`` nothing buys and each level
    sells what it holds as a manual exit.
    """
    try:
        with localcontext(CONTEXT):
            return _replay(pack, tape, frozen, close_ms)
    except RecursionError:
        raise ValueError("plan or recording nests too deeply") from None


def _replay(pack: dict, tape: dict, frozen: frozenset = frozenset(), close_ms: int | None = None) -> dict:
    """Signals come from the preceding closed bar. Never touch a forward paper account."""
    if pack_format(pack) != "spot_plan" or check_document(pack) or "grid" not in pack["execution"]:
        raise ValueError("expected a validated spot grid")
    plan = pack["execution"]
    grid = plan["grid"]
    depth = grid["model"] == "depth_constrained"
    cash, fee_rate, bars = _inputs(pack, tape, depth)
    capital = cash * int(pack["risk"]["max_account_pct"]) / 100
    targets = evaluate.run_series(signal_rules(pack), bars)
    levels = [
        Level(
            i + 1,
            Decimal(row["limit_price"]),
            Decimal(grid["sell_limits"][i]),
            capital * int(row["weight_bps"]) / 10000,
        )
        for i, row in enumerate(plan["entries"])
    ]
    period = TF_MS[pack["timeframe"]]
    asks, bids = Depth(asks=True), Depth(asks=False)
    best_bid = None
    events = []
    decisions = []

    def fill(level, index, side, price, qty, reason):
        nonlocal cash
        if len(events) >= MAX_FILLS:
            raise ValueError(f"expected at most {MAX_FILLS} fills")
        fee = qty * price * fee_rate
        if side == "buy":
            spent = qty * price + fee
            cash -= spent
            level.basis += spent
            level.held += qty
        else:
            proceeds = qty * price - fee
            cash += proceeds
            # A level holds units from one fill at one price, so its cost per unit is exact.
            cost = level.basis if qty == level.held else qty * (level.basis / level.held)
            level.realized += proceeds - cost
            level.basis -= cost
            level.held -= qty
            if not level.held:
                level.pending = ""
        events.append(
            {
                "bar": index,
                "level": level.index,
                "side": side,
                "price": _text(price),
                "qty": _text(qty),
                "fee": _text(fee),
                "reason": reason,
                "cash": _text(cash),
            }
        )

    def rest(level, index, side, recorded, wanted, limit):
        """Recorded depth decides whether a resting limit fills and caps its size. It fills at its limit."""
        qty = sum((qty for _price, qty in recorded.take(wanted, limit)), ZERO)
        if qty:
            fill(level, index, side, limit, qty, "limit")

    def stopped(level, candle):
        """The stop wins a bar whose low reached it. In book mode a closing best bid at or below it counts too."""
        return candle.low <= level.stop or (best_bid is not None and best_bid <= level.stop)

    def sell_into_bids(level, index):
        """Pack exits and stops sell into recorded bids at their prices. A stop never sells above it."""
        reason = level.pending
        sales = []
        for price, qty in bids.take(level.held):
            price = min(price, level.stop) if reason == "stop" else price
            if sales and sales[-1][0] == price:
                sales[-1][1] += qty
            else:
                sales.append([price, qty])
        for price, qty in sales:
            fill(level, index, "sell", price, qty, reason)

    for i, candle in enumerate(bars):
        if not i:
            continue
        signal = targets[i - 1]
        closing = close_ms is not None and candle.ts_ms >= close_ms
        decisions.append({"bar": i, "signal": signal.reason, "first_fill": len(events)})
        if depth:
            book = _book(tape["frames"][i]["book"], candle.ts_ms + period)
            asks.show(book["asks"])
            bids.show(book["bids"])
            best_bid = book["bids"][0][0] if book["bids"] else None
        # Start-of-frame inventory alone can earn a profit sale.
        sellers = sorted(
            (level for level in levels if level.held), key=lambda level: level.sell if depth else level.index
        )
        orders = _orders(levels, signal, bars[i - 1].close, cash, fee_rate)
        for level in sellers:
            if closing and not level.pending:
                level.pending = "manual_exit"
            if signal.reason == "exit" and not level.pending:  # A triggered stop keeps its reason and cap.
                level.pending = "signal_exit"
            if not depth:
                if level.pending:
                    fill(level, i, "sell", candle.open, level.held, level.pending)
                elif candle.low <= level.stop:
                    fill(level, i, "sell", min(candle.open, level.stop), level.held, "stop")
                elif candle.high > level.sell:
                    fill(level, i, "sell", level.sell, level.held, "limit")
                continue
            if stopped(level, candle):
                level.pending = "stop"
            if level.pending:
                sell_into_bids(level, i)
            else:
                rest(level, i, "sell", bids, level.held, level.sell)
        if closing or candle.ts_ms in frozen or not signal.long or any(level.pending for level in levels):
            continue
        for index, wanted in orders.items():
            level = levels[index - 1]
            if depth:
                rest(level, i, "buy", asks, wanted, level.buy)
            elif candle.low < level.buy:
                fill(level, i, "buy", level.buy, wanted, "limit")
            if not level.held:
                continue
            entry = level.basis / level.held / (1 + fee_rate)
            prior = bars[i - 1].close
            level.stop = (
                entry * signal.stop_price / prior
                if pack["risk"]["stop"]["type"] == "pct"
                else max(ZERO, entry - (prior - signal.stop_price))
            )
            # The stop wins its purchase bar too: the bar may have bought before it fell through the stop.
            if not depth:
                if candle.low <= level.stop:
                    fill(level, i, "sell", min(candle.open, level.stop), level.held, "stop")
            elif stopped(level, candle):
                level.pending = "stop"
                sell_into_bids(level, i)
                if level.pending:
                    break  # No level buys while another still has stop or exit units to sell.

    ledger = {"cash": _text(cash), "levels": [level.status(bars[-1].close) for level in levels]}
    # After a close request no buy rests, and a level exits once the next bar opens at or after the close.
    exiting = close_ms is not None and bars[-1].ts_ms + period >= close_ms
    orders = {} if close_ms is not None else _orders(levels, targets[-1], bars[-1].close, cash, fee_rate)
    for status, level in zip(ledger["levels"], levels, strict=True):
        status["resting"] = None
        if level.held:
            if exiting and not level.pending:
                status["pending_exit"] = "manual_exit"
            elif targets[-1].reason == "exit" and not level.pending:
                status["pending_exit"] = "signal_exit"
            if not status["pending_exit"]:
                status["resting"] = {"side": "sell", "price": _text(level.sell), "qty": _text(level.held)}
        elif level.index in orders:
            status["resting"] = {"side": "buy", "price": _text(level.buy), "qty": _text(orders[level.index])}
    return {
        "version": 1,
        "mode": "paper_replay",
        "model": declaration(grid["model"], pack["timeframe"], GRID_MODELS),
        **ledger,
        "fills": events,
        "decisions": decisions,
        "sha256": {
            "pack": digest(pack),
            "recording": digest(tape),
            "cash": digest(ledger),
            "decisions": digest({"signals": decisions, "fills": events}),
        },
    }
