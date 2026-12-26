"""Replay one isolated short or linear perpetual position over local recordings of trades, marks and carry rates.

The local margin-replay route calls it (`api/grid.py`, ADR 1006), and so does a forward paper account
(`application/forward.py`, ADR 1011). It reads no wallet, arms nothing and sends nothing.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from decimal import Decimal, Inexact, localcontext
from fractions import Fraction

from krellbot.application.research_portfolio import market_identity
from krellbot.backtest.receipt import pack_sha256 as digest
from krellbot.data.candles import TF_MS
from krellbot.domain.replay_arithmetic import replay_context
from krellbot.domain.spot_fill_models import MARGIN_MODELS, declaration
from krellbot.execution.grid import ZERO, _inputs, _number, _text
from krellbot.pack import evaluate
from krellbot.pack.formats import pack_format
from krellbot.pack.lint import check_document
from krellbot.pack.spot_plan import signal_rules

# A result stays within tens of megabytes, as a grid or basket replay's does.
MAX_FILLS = 100_000
TAPE_KEYS = {"venue", "pair", "timeframe", "cash", "fee_bps", "frames", "marks", "instrument", "rates"}
TERMS = {
    "venue",
    "pair",
    "product",
    "quote",
    "lot",
    "max_leverage",
    "maintenance_bps",
    "liquidation_fee_bps",
    "rate_period_bars",
    "first_rate_ms",
    "source",
}
WHOLE_TERMS = ("max_leverage", "maintenance_bps", "liquidation_fee_bps", "rate_period_bars", "first_rate_ms")
# The ledger never rounds: an amount that needs more than 60 significant digits is refused.
EXACT = replay_context()
EXACT.traps[Inexact] = True
TOO_PRECISE = "amounts exceed exact decimal precision"
RATES = "expected one carry rate for each scheduled time"
# Recorded prices have at most 12 decimals. A computed price or margin rounds to them, against the position.
SCALE = 10**12


def replay_margin(pack: dict, tape: dict, *, close_ms: int | None = None) -> dict:
    """Replay a validated 1.1 margin plan over one recording. Malformed input raises ValueError.

    Only a forward paper account passes ``close_ms``. From the first bar opening at or after it nothing opens. A
    position still open there settles any carry due at that open, then closes at the trade open as a manual exit,
    unless its mark liquidates it or the open gaps through its stop first.
    """
    try:
        with localcontext(replay_context()):
            return _replay(pack, tape, close_ms)
    except RecursionError:
        raise ValueError("plan or recording nests too deeply") from None
    except Inexact:
        raise ValueError(TOO_PRECISE) from None


def _decimals(value: Fraction, *, up: bool) -> Decimal:
    """An exact price rounded up or down to 12 decimals, without trailing zeros."""
    whole = math.ceil(value * SCALE) if up else math.floor(value * SCALE)
    return Decimal(whole).scaleb(-12).normalize()


def _reached(price: Decimal, level: Decimal, long: bool) -> bool:
    """Whether a price is at or past a level that protects a long from below or a short from above."""
    return price <= level if long else price >= level


@dataclass(frozen=True)
class _Inputs:
    """A checked plan and recording."""

    identity: str
    cash: Decimal
    fee: Decimal
    bars: list
    marks: list
    terms: dict
    lot: Decimal
    rates: dict
    frozen: frozenset


@dataclass
class _Position:
    long: bool
    qty: Decimal
    entry: Decimal
    collateral: Decimal  # The posted margin and the carry settled since.
    stop: Decimal

    def value(self, price: Decimal) -> Decimal:
        """The isolated collateral marked at a price: what a close there returns before fees."""
        move = price - self.entry if self.long else self.entry - price
        return self.collateral + self.qty * move

    def failing(self, mark: Decimal, maintenance: Decimal) -> bool:
        """Whether the collateral marked here is at or below the maintenance margin this mark requires."""
        return self.value(mark) <= self.qty * mark * maintenance

    def liquidation(self, maintenance: Decimal) -> Decimal | None:
        """The first recordable mark at which the position fails, or None when no positive mark can fail it."""
        qty, entry, collateral, rate = map(Fraction, (self.qty, self.entry, self.collateral, maintenance))
        if self.long:
            price = _decimals((qty * entry - collateral) / (qty * (1 - rate)), up=False)
        else:
            price = _decimals((qty * entry + collateral) / (qty * (1 + rate)), up=True)
        return price if price > 0 else None


def _rates(terms: dict, rows: object, bars: list, period: int) -> dict:
    """One rate for each scheduled time from the first period on, in order. A recording may hold none."""
    step = terms["rate_period_bars"] * period
    start, first = bars[0].ts_ms, terms["first_rate_ms"]
    if not 1 <= terms["rate_period_bars"] <= 1_000_000 or not start <= first < start + step or (first - start) % period:
        raise ValueError("unaligned carry calendar")
    stamps = range(first, bars[-1].ts_ms + 1, step)
    if not isinstance(rows, list) or len(rows) != len(stamps):
        raise ValueError(RATES)
    borrow = terms["product"] == "spot_margin_short"
    rates = {}
    for row, stamp in zip(rows, stamps, strict=True):
        if (
            not isinstance(row, dict)
            or set(row) != {"ts_ms", "rate"}
            or type(row["ts_ms"]) is not int
            or row["ts_ms"] != stamp
        ):
            raise ValueError(RATES)
        text = row["rate"]
        negative = isinstance(text, str) and text.startswith("-")
        if negative and borrow:
            raise ValueError("invalid carry rate")
        rate = _number(text[1:] if negative else text, allow_zero=True)
        if rate >= 1:
            raise ValueError("invalid carry rate")
        rates[stamp] = ZERO - rate if negative else rate  # Zero less zero is zero, never a negative zero.
    return rates


def _prepare(pack, tape) -> _Inputs:
    """Check the plan, the contract terms and every frame, mark and rate before any bar is replayed."""
    try:
        invalid = pack_format(pack) != "spot_plan" or check_document(pack) or "margin" not in pack["execution"]
    except OverflowError:  # The mode rules read numbers as floats, so a huge integer cannot be checked.
        invalid = True
    if invalid:
        raise ValueError("expected a validated margin plan")
    try:
        identity = digest(pack)
    except (TypeError, ValueError):  # Only JSON values have a digest.
        raise ValueError("expected a validated margin plan") from None
    if not isinstance(tape, dict) or not TAPE_KEYS <= set(tape) <= TAPE_KEYS | {"frozen_ms"}:
        raise ValueError("invalid margin recording")
    subject = {key: tape[key] for key in ("venue", "pair", "timeframe", "cash", "fee_bps")}
    cash, fee, bars = _inputs(pack, {**subject, "frames": tape["frames"]}, False)
    _, _, marks = _inputs(pack, {**subject, "frames": tape["marks"]}, False)
    if [bar.ts_ms for bar in bars] != [mark.ts_ms for mark in marks]:
        raise ValueError("marks must match the trade frames")
    if fee >= 1:  # A close would return nothing, and sizing needs a fee below the whole amount.
        raise ValueError("invalid fee")
    plan = pack["execution"]["margin"]
    terms = tape["instrument"]
    if not isinstance(terms, dict) or set(terms) != TERMS or terms["source"] != "public_recording":
        raise ValueError("expected the instrument's public contract terms")
    market = market_identity(tape["venue"], tape["pair"])
    if market is None:
        raise ValueError("unreadable market pair")
    # A linear contract settles in the pair's quote currency.
    named = [terms[key] for key in ("venue", "pair", "product", "quote")]
    if named != [tape["venue"], tape["pair"], plan["product"], market[1]]:
        raise ValueError("contract terms do not match the plan and recording")
    if any(type(terms[key]) is not int for key in WHOLE_TERMS):
        raise ValueError("expected integral contract terms")
    lot = _number(terms["lot"])
    # Initial margin must exceed maintenance, or a position could fail at its own entry price.
    if not (
        plan["leverage"] <= terms["max_leverage"] <= 1000
        and 0 < terms["maintenance_bps"] * plan["leverage"] < 10000
        and 0 <= terms["liquidation_fee_bps"] < 10000
    ):
        raise ValueError("invalid margin terms")
    rates = _rates(terms, tape["rates"], bars, TF_MS[pack["timeframe"]])
    frozen = tape.get("frozen_ms", [])
    if (
        not isinstance(frozen, list)
        or len(frozen) > len(bars)
        or any(type(stamp) is not int for stamp in frozen)
        or len(set(frozen)) != len(frozen)
        or not set(frozen) <= {bar.ts_ms for bar in bars}
    ):
        raise ValueError("invalid frozen timestamps")
    return _Inputs(identity, cash, fee, bars, marks, terms, lot, rates, frozenset(frozen))


def _replay(pack, tape, close_ms=None):
    """Signals come from the preceding closed bar. Only the ledger must be exact."""
    inputs = _prepare(pack, tape)
    targets = evaluate.run_series(signal_rules(pack), inputs.bars)
    with localcontext(EXACT):
        return _simulate(pack, tape, inputs, targets, close_ms)


def _simulate(pack, tape, inputs, targets, close_ms=None):
    """Each bar runs in time order: its open, then its extremes, then its close values the position."""
    cash, fee, terms, lot = inputs.cash, inputs.fee, inputs.terms, inputs.lot
    plan = pack["execution"]["margin"]
    long = plan["side"] == "long"
    perpetual = plan["product"] == "linear_perpetual"
    leverage = plan["leverage"]
    maintenance = Decimal(terms["maintenance_bps"]) / 10000
    penalty = Decimal(terms["liquidation_fee_bps"]) / 10000
    distance = Fraction(Decimal(str(pack["risk"]["stop"]["pct"]))) / 100
    cap = Decimal(int(pack["risk"]["max_account_pct"])) / 100
    per_notional = Fraction(1, leverage) + Fraction(fee)  # Margin and fee for each unit of notional.
    starting_cash = cash
    position: _Position | None = None
    net_carry = uncovered = ZERO
    liquidations = 0
    carry, fills, decisions = [], [], []

    def record(index, side, qty, price, charged, reason, collateral, change, shortfall):
        if len(fills) >= MAX_FILLS:
            raise ValueError(f"expected at most {MAX_FILLS} fills")
        fills.append(
            {
                "bar": index,
                "side": side,
                "qty": _text(qty),
                "price": _text(price),
                "fee": _text(charged),
                "reason": reason,
                "collateral": _text(collateral),
                "cash_change": _text(change),
                "uncovered": _text(shortfall),
                "cash": _text(cash),
            }
        )

    def enter(index, bar, mark):
        """Open at the trade open with the most whole lots whose margin and fee fit the account cap."""
        nonlocal cash, position
        budget = cash * cap
        lots = math.floor(Fraction(budget) / (Fraction(bar.open) * per_notional * Fraction(lot)))
        if not lots:
            return "below_lot"
        qty = lot * lots
        notional = qty * bar.open
        charged = notional * fee
        margin = min(_decimals(Fraction(notional) / leverage, up=True), budget - charged)
        if long:
            stop = _decimals(Fraction(bar.open) * (1 - distance), up=False)
        else:
            stop = _decimals(Fraction(bar.open) * (1 + distance), up=True)
        opened = _Position(long, qty, bar.open, margin, stop)
        if opened.failing(mark.open, maintenance):  # A venue refuses a position its mark would liquidate at once.
            return "below_maintenance"
        paid = margin + charged
        cash -= paid
        position = opened
        record(index, "buy" if long else "sell", qty, bar.open, charged, "entry", margin, ZERO - paid, ZERO)
        return "entry"

    def close(index, price, reason):
        """Fees take no more than the collateral holds at the price. Only a loss beyond it is uncovered."""
        nonlocal cash, position, uncovered, liquidations
        value = position.value(price)
        due = position.qty * price * ((fee + penalty) if reason == "liquidation" else fee)
        held = value if value > 0 else ZERO
        charged = min(held, due)
        returned = held - charged if charged < held else ZERO  # Fees that take it all return a plain zero.
        shortfall = ZERO - value if value < 0 else ZERO  # Never taken from cash.
        cash += returned
        uncovered += shortfall
        if reason == "liquidation":
            liquidations += 1
        record(index, "sell" if long else "buy", position.qty, price, charged, reason, value, returned, shortfall)
        position = None

    for i in range(1, len(inputs.bars)):
        bar, mark, signal = inputs.bars[i], inputs.marks[i], targets[i - 1].reason
        first = len(fills)
        closing = close_ms is not None and bar.ts_ms >= close_ms
        if position is not None:
            reason = "hold"
            if bar.ts_ms in inputs.rates:
                # Positive funding: a long pays a short. Borrow interest: the short pays. Both on the opening mark.
                rate = inputs.rates[bar.ts_ms]
                amount = position.qty * mark.open * rate
                change = amount if perpetual and not long else ZERO - amount
                position.collateral += change
                net_carry += change
                carry.append(
                    {"bar": i, "rate": _text(rate), "mark": _text(mark.open), "collateral_change": _text(change)}
                )
            # At the open only the open is known. Liquidation comes first, then a gap through the stop, then the exit.
            if position.failing(mark.open, maintenance):
                close(i, mark.open, "liquidation")
                reason = "liquidation"
            elif _reached(bar.open, position.stop, long):
                close(i, bar.open, "stop")
                reason = "stop"
            elif closing:
                close(i, bar.open, "manual_exit")
            elif signal == "exit":
                close(i, bar.open, "signal_exit")
                reason = "signal_exit"
        elif signal == "entry" and not closing:
            reason = "frozen" if bar.ts_ms in inputs.frozen else enter(i, bar, mark)
        else:
            reason = signal
        if closing:  # A closing bar reads as the close, whatever closed the position at its open.
            reason = "close"
        if position is not None:
            # During the bar, also on the entry bar. A mark extreme past the liquidation price wins an ambiguous bar.
            liquidation = position.liquidation(maintenance)
            if liquidation is not None and _reached(mark.low if long else mark.high, liquidation, long):
                close(i, liquidation, "liquidation")
                reason = "liquidation"
            elif _reached(bar.low if long else bar.high, position.stop, long):
                close(i, position.stop, "stop")
                reason = "stop"
        if position is None:
            value = due = signed = ZERO
            entry = stop = liquidation = None
        else:  # Nothing changes the collateral during the bar, so its liquidation price still holds at the close.
            value = position.value(mark.close)
            due = position.qty * mark.close * maintenance
            signed = position.qty if long else ZERO - position.qty
            entry, stop = position.entry, position.stop
        equity = cash + value
        decisions.append(
            {
                "bar": i,
                "signal": signal,
                "reason": reason,
                "first_fill": first,
                "cash": _text(cash),
                "collateral": _text(value),
                "maintenance": _text(due),
                "equity": _text(equity),
                "signed_quantity": _text(signed),
                "stop": None if stop is None else _text(stop),
                "liquidation_price": None if liquidation is None else _text(liquidation),
            }
        )
    ledger = {
        "starting_cash": _text(starting_cash),
        "quote": terms["quote"],
        "product": plan["product"],
        "side": plan["side"],
        "leverage": leverage,
        "cash": _text(cash),
        "equity": _text(equity),
        "collateral": _text(value),
        "signed_quantity": _text(signed),
        "entry_price": None if entry is None else _text(entry),
        "stop": None if stop is None else _text(stop),
        "liquidation_price": None if liquidation is None else _text(liquidation),
        "net_carry": _text(net_carry),
        "liquidations": liquidations,
        "uncovered": _text(uncovered),
    }
    return {
        "version": 1,
        "mode": "paper_replay",
        "model": declaration(plan["model"], pack["timeframe"], MARGIN_MODELS),
        **ledger,
        "carry": carry,
        "fills": fills,
        "decisions": decisions,
        "sha256": {
            "pack": inputs.identity,
            "recording": digest(tape),
            "cash": digest(ledger),
            "decisions": digest({"signals": decisions, "fills": fills, "carry": carry}),
        },
    }
