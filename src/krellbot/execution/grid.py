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


def _depth(book, expected_ms):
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
            levels.append([price, qty])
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
    return _number(tape["cash"]), Decimal(tape["fee_bps"]) / 10000, candles


def _match(levels, wanted, side, limit):
    """Consume shared depth in price order. Never assign a unit to two orders."""
    for row in levels:
        price, available = row
        if limit is not None and (price > limit if side == "buy" else price < limit):
            break
        qty = min(wanted, available).quantize(LOT, rounding=ROUND_DOWN)
        if qty:
            row[1] -= qty
            wanted -= qty
            yield price, qty
        if not wanted:
            break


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


def _bids(levels, signal, close, cash, fee):
    """Reserve even unfilled higher-priority bids before quoting the lower levels."""
    if not signal.long or any(level.pending for level in levels):
        return {}
    bids = {}
    for level in sorted(levels, key=lambda level: -level.buy):
        if level.held or close <= level.buy:
            continue
        unit = level.buy * (1 + fee)
        wanted = (min(cash, level.budget) / unit).quantize(LOT, rounding=ROUND_DOWN)
        if wanted:
            bids[level.index] = wanted
            cash -= wanted * unit
    return bids


def replay_grid(pack: dict, tape: dict) -> dict:
    """Replay a validated 1.1 grid over one recording. Malformed input raises ValueError."""
    try:
        with localcontext(CONTEXT):
            return _replay(pack, tape)
    except RecursionError:
        raise ValueError("plan or recording nests too deeply") from None


def _replay(pack: dict, tape: dict) -> dict:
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
    events = []
    decisions = []

    def fill(level, index, side, price, qty, reason):
        nonlocal cash
        fee = qty * price * fee_rate
        if side == "buy":
            spent = qty * price + fee
            cash -= spent
            level.basis += spent
            level.held += qty
        else:
            proceeds = qty * price - fee
            cash += proceeds
            cost = level.basis if qty == level.held else level.basis * qty / level.held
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

    for i, candle in enumerate(bars):
        book = _depth(tape["frames"][i]["book"], candle.ts_ms + TF_MS[pack["timeframe"]]) if depth else None
        if not i:
            continue
        signal = targets[i - 1]
        decisions.append({"bar": i, "signal": signal.reason, "first_fill": len(events)})
        # Start-of-frame inventory alone can earn a profit sale.
        sellers = sorted(
            (level for level in levels if level.held), key=lambda level: level.sell if depth else level.index
        )
        bids = _bids(levels, signal, bars[i - 1].close, cash, fee_rate)
        for level in sellers:
            if signal.reason == "exit":
                level.pending = "signal_exit"
            if book is None:
                if level.pending:
                    fill(level, i, "sell", candle.open, level.held, level.pending)
                elif candle.low <= level.stop:
                    fill(level, i, "sell", min(candle.open, level.stop), level.held, "stop")
                elif candle.high > level.sell:
                    fill(level, i, "sell", level.sell, level.held, "limit")
            else:
                # The stop wins a bar whose low reached it, as in bar mode, and never sells above it.
                if candle.low <= level.stop or (book["bids"] and book["bids"][0][0] <= level.stop):
                    level.pending = "stop"
                for price, qty in _match(book["bids"], level.held, "sell", None if level.pending else level.sell):
                    sale = min(price, level.stop) if level.pending == "stop" else price
                    fill(level, i, "sell", sale, qty, level.pending or "limit")
        if not signal.long or any(level.pending for level in levels):
            continue
        for index, wanted in bids.items():
            level = levels[index - 1]
            if book is not None:
                for price, qty in _match(book["asks"], wanted, "buy", level.buy):
                    fill(level, i, "buy", price, qty, "limit")
            elif candle.low < level.buy:
                fill(level, i, "buy", level.buy, wanted, "limit")
            if level.held:
                entry = level.basis / level.held / (1 + fee_rate)
                prior = bars[i - 1].close
                level.stop = (
                    entry * signal.stop_price / prior
                    if pack["risk"]["stop"]["type"] == "pct"
                    else max(ZERO, entry - (prior - signal.stop_price))
                )
                if book is None and candle.low <= level.stop:
                    fill(level, i, "sell", min(candle.open, level.stop), level.held, "stop")

    ledger = {"cash": _text(cash), "levels": [level.status(bars[-1].close) for level in levels]}
    bids = _bids(levels, targets[-1], bars[-1].close, cash, fee_rate)
    for status, level in zip(ledger["levels"], levels, strict=True):
        status["resting"] = None
        if level.held:
            if targets[-1].reason == "exit":
                status["pending_exit"] = "signal_exit"
            if not status["pending_exit"]:
                status["resting"] = {"side": "sell", "price": _text(level.sell), "qty": _text(level.held)}
        elif level.index in bids:
            status["resting"] = {"side": "buy", "price": _text(level.buy), "qty": _text(bids[level.index])}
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
