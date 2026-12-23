"""Backtest engine: turn a DSL pack and a candle series into a receipt.

Public surface:
    * `Backtester` - runs the bar-by-bar loop with Decimal ledger
    * `run` - convenience wrapper for `Backtester(...).run()`
    * `Backtester.step_bar` / `LoopState` - one pack's bar step, the seam the
      shared-capital engine (`backtest/portfolio.py`) drives per pack

Locked rules (the default ``next_open`` fill model):
    * Signal on the close of bar t -> fill at the open of bar t+1
    * Stop, while long, checked on bar t before the signal fill of that bar
    * Stop, while long, fills on the triggering bar at min(stop, open) * (1 - sell_slip), before any signal fill.
    * A fresh long is protected on its entry candle immediately after its open fill.
    * Buy fill = open * (1 + buy_slip); sell fill = open * (1 - sell_slip)
    * Fee on every fill, subtracted from cash on buys, deducted from proceeds on sells
    * Equity each bar = cash + qty * close
    * No trade when the desired side equals the current side

The ``bar_close`` fill model, a sensitivity scenario only, differs in two ways:
    * Signal on the close of bar t -> fill at that close, with the same slippage
    * Bar t's low came before that fill, so a fresh long's stop first protects bar t+1

A bar at or after ``decision_end`` (default: none) still fills what the bar
before it queued, and its stop is checked and raised as usual, but its own
entry or exit signal never fills.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from decimal import ROUND_DOWN, Decimal

from krellbot.data.candles import TF_MS
from krellbot.domain.protections import Close, assess
from krellbot.pack.evaluate import run_series
from krellbot.pack.model import Candle, Target

from .ledger import Ledger

ZERO = Decimal(0)
ONE = Decimal(1)
TEN_THOUSAND = Decimal(10000)
QTY_QUANT = Decimal("0.00000001")
# Decimal default context prec=28 plus 8 quantity decimals keeps money
# arithmetic exact only below 1e20; beyond it the engine refuses instead of
# rounding or clamping. See ``NumericRangeExceeded``.
MAX_MONEY = Decimal("1E20")
STATIC_STOP = "static_v1"
RATCHETED_STOP = "ratcheted_v1"
STOP_MODELS = {
    STATIC_STOP: "Keep the entry signal’s protective stop until the position closes.",
    RATCHETED_STOP: "After each continuing entry signal, raise the stop if higher. The new level applies from the next bar.",
}


class NumericRangeExceeded(OverflowError):
    """Raised when ``starting_cash`` or per-bar ``equity`` exceeds ``MAX_MONEY``.

    The engine never silently clamps positions or rounds money. Once a
    value crosses the supported numeric domain the caller (``ResearchService``)
    turns this into a typed ``numeric_out_of_range`` refusal so the user
    sees why their run was rejected.
    """


@dataclass
class BarRecord:
    """One bar's outcome for the equity curve."""

    t: int
    ts_ms: int
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    cash_after: Decimal
    qty_after: Decimal
    equity: Decimal
    fill: dict | None = None  # terminal fill of the bar: {side, price, qty, fee, is_stop}


@dataclass
class PendingFill:
    """A fill decided at the close of bar t.

    It executes at open[t+1], or at once at close[t] in the bar-close model.
    """

    side: str  # "buy" or "sell"
    base_price: Decimal  # open[t+1] or close[t] (signal); min(stop, open) (stop)
    is_stop: bool = False


@dataclass
class LoopState:
    """One pack's bar-loop state besides its ledger, carried from bar to bar.

    ``stop_price`` is the resting stop, ``pending`` the fill queued at the
    last close, ``trade_count`` the closed round trips and
    ``round_trip_open_qty`` the quantity of the round trip still open.
    """

    stop_price: Decimal | None = None
    pending: PendingFill | None = None
    trade_count: int = 0
    round_trip_open_qty: Decimal | None = None
    closed: list[Close] = field(default_factory=list)
    round_trip_cash: Decimal = ZERO


class Backtester:
    """Run a single backtest. Decimal throughout, no clock, no IO."""

    def __init__(
        self,
        pack: dict,
        candles: list[Candle],
        starting_cash: Decimal = Decimal(10000),
        fee_bps: int = 0,
        slippage_bps: int = 0,
        slippage_mult: float = 1.0,
        *,
        stop_model: str = STATIC_STOP,
        fill_model: str = "next_open",
        decision_end: int | None = None,
    ) -> None:
        if fill_model not in ("next_open", "bar_close"):
            raise ValueError("Bar simulation requires a supported bar pricing rule")
        self.fill_model = fill_model
        # Bars from this index on act on no signal (see the module docstring).
        self.decision_end = len(candles) if decision_end is None else decision_end
        if stop_model not in STOP_MODELS:
            raise ValueError("Unknown stop model")
        self.stop_model = stop_model
        self.pack = pack
        self.candles = candles
        self.starting_cash = starting_cash
        self.fee_bps = int(fee_bps)
        self.slippage_bps = int(slippage_bps)
        self.slippage_mult = Decimal(str(slippage_mult))
        self.slip = (Decimal(self.slippage_bps) / TEN_THOUSAND) * self.slippage_mult
        self._targets: tuple[Target, ...] = ()
        self.protections: list[dict] = []

    @property
    def targets(self) -> tuple[Target, ...]:
        """Every bar's Target from the last ``run()``, read-only; empty before it.

        The trade list reads a trade's planned stop here (the entry signal's
        ``stop_price``). Exposing them changes nothing ``run()`` records.
        """
        return self._targets

    def run(self) -> list[BarRecord]:
        """Execute the bar-by-bar loop. Returns one record per bar."""
        if self.starting_cash > MAX_MONEY:
            raise NumericRangeExceeded(
                f"starting_cash {self.starting_cash} exceeds the supported numeric range ({MAX_MONEY})"
            )
        ledger = Ledger(cash=self.starting_cash)
        state = LoopState()
        records: list[BarRecord] = []
        targets = self.prepare_targets()

        for t, candle in enumerate(self.candles):
            legs = self.step_bar(t, targets[t], ledger, state)
            # The single fill slot records the bar's terminal leg: for an
            # entry stopped on its own candle, the stop. The ledger reconciles
            # both legs without widening BarRecord.
            fill_record = legs[-1] if legs else None

            equity = ledger.cash + ledger.qty * candle.close
            if equity > MAX_MONEY:
                raise NumericRangeExceeded(f"equity exceeded {MAX_MONEY} at ts_ms={candle.ts_ms}")
            assert ledger.cash >= ZERO, f"cash negative at t={t}: {ledger.cash}"
            assert equity == ledger.cash + ledger.qty * candle.close
            records.append(
                BarRecord(
                    t=t,
                    ts_ms=candle.ts_ms,
                    open=candle.open,
                    high=candle.high,
                    low=candle.low,
                    close=candle.close,
                    cash_after=ledger.cash,
                    qty_after=ledger.qty,
                    equity=equity,
                    fill=fill_record,
                )
            )

        self.trade_count = state.trade_count
        return records

    _cost_signals: tuple[Target, ...] | None = None

    def _reuse_cost_signals(self, source: Backtester) -> None:
        """Reuse immutable decisions once for identical packs and frozen candle objects.

        They are the signals ``source.run()`` traded on, never its overridable ``targets`` view.
        """
        if (
            len(source._targets) == len(source.candles) == len(self.candles)
            and json.dumps(source.pack, sort_keys=True) == json.dumps(self.pack, sort_keys=True)
            and all(a is b for a, b in zip(source.candles, self.candles, strict=True))
        ):
            self._cost_signals = source._targets

    def prepare_targets(self) -> list[Target]:
        """Evaluate every bar's Target once and keep them for ``targets``.

        Bit-identical to per-prefix evaluation because every pack indicator
        is causal (see run_series).
        """
        self.protections.clear()
        if self._cost_signals is not None:
            self._targets, self._cost_signals = self._cost_signals, None
            return list(self._targets)
        targets = run_series(self.pack, self.candles)
        self._targets = tuple(targets)
        return targets

    def step_bar(self, t: int, target: Target, ledger: Ledger, state: LoopState) -> list[dict]:
        """Run bar ``t`` of this pack against ``ledger``; return its fill legs.

        At the open: a resting long whose stop this bar's low reaches is
        stopped before any signal fill; otherwise the fill queued at the last
        close executes, and a long it opens is protected on this candle too.
        At the close, unless a stop fired, ``target`` queues the next bar's
        fill; in the bar-close model it fills at this close instead, and its
        stop first protects the next bar. From ``decision_end`` on, a bar
        acts on no signal. Each leg is ``{side, price, qty, fee, is_stop}``
        in execution order; a buy the ledger cannot fund is a leg with
        ``qty`` 0. The ledger and ``state`` are updated in place; nothing
        else is read or written, so a caller may hand each pack the ledger
        in turn.
        """
        candle = self.candles[t]
        legs: list[dict] = []
        stop_fired = False
        # A resting long is stopped on this bar, before a signal fill.
        if ledger.qty > ZERO and state.stop_price is not None and candle.low <= state.stop_price:
            stop_fired = True
            state.pending = None
            legs.append(self._stop_out(state, ledger, candle))
        elif state.pending is not None:
            pending = state.pending
            legs.append(self._signal_leg(pending, ledger, state))
            # A long filled at this open is protected for this candle too.
            if (
                pending.side == "buy"
                and ledger.qty > ZERO
                and state.stop_price is not None
                and candle.low <= state.stop_price
            ):
                stop_fired = True
                legs.append(self._stop_out(state, ledger, candle))
            state.pending = None

        # A stop raised from this close cannot trigger on this candle's earlier low.
        if (
            self.stop_model == RATCHETED_STOP
            and ledger.qty > ZERO
            and target.reason == "entry"
            and target.stop_price is not None
            and (state.stop_price is None or target.stop_price > state.stop_price)
        ):
            state.stop_price = target.stop_price

        rules = self.pack.get("risk", {}).get("protections")
        held = False
        if rules:
            self._record_protection_fills(state, legs, candle)
            report = assess(
                rules,
                state.closed,
                bar_ms=candle.ts_ms,
                period_ms=TF_MS[self.pack["timeframe"]],
                capital=self.starting_cash,
            )
            self.protections.append(report)
            held = report["status"] != "clear"

        # Past the decisions, a bar is stepped for its stop and a queued fill alone.
        if t >= self.decision_end:
            return legs
        at_close = self.fill_model == "bar_close"
        if not stop_fired and (at_close or t + 1 < len(self.candles)):
            if target.reason == "entry" and ledger.qty == ZERO and not held:
                state.stop_price = target.stop_price
                state.pending = PendingFill(
                    side="buy", base_price=candle.close if at_close else self.candles[t + 1].open
                )
            elif target.reason == "exit" and ledger.qty > ZERO:
                state.pending = PendingFill(
                    side="sell", base_price=candle.close if at_close else self.candles[t + 1].open
                )
            # This candle's low predates a close fill. Its stop first protects the next candle.
            if at_close and state.pending is not None:
                legs.append(self._signal_leg(state.pending, ledger, state))
                state.pending = None
                if rules:
                    # A signal sale on the close first affects the next entry decision.
                    self._record_protection_fills(state, [legs[-1]], candle)
        return legs

    @staticmethod
    def _record_protection_fills(state: LoopState, legs: list[dict], candle: Candle) -> None:
        for leg in legs:
            if not leg["qty"]:
                continue
            amount = leg["price"] * leg["qty"]
            if leg["side"] == "buy":
                state.round_trip_cash -= amount + leg["fee"]
            else:
                net = state.round_trip_cash + amount - leg["fee"]
                state.closed.append(Close(candle.ts_ms, net, leg["is_stop"]))
                state.closed = state.closed[-100:]
                state.round_trip_cash = ZERO

    def _signal_leg(self, pending: PendingFill, ledger: Ledger, state: LoopState) -> dict:
        fill = self._execute_pending(pending, ledger, pending.base_price)
        if pending.side == "buy" and state.round_trip_open_qty is None:
            state.round_trip_open_qty = ledger.qty
        if pending.side == "sell" and state.round_trip_open_qty is not None:
            state.trade_count += 1
            state.round_trip_open_qty = None
        return {
            "side": pending.side,
            "price": fill,
            "qty": ledger.last_fill_qty,
            "fee": ledger.last_fill_fee,
            "is_stop": pending.is_stop,
        }

    def _stop_out(self, state: LoopState, ledger: Ledger, candle: Candle) -> dict:
        """Sell the whole long at ``min(stop, open)`` less slippage; return the leg."""
        assert state.stop_price is not None
        base = min(state.stop_price, candle.open)
        fill = self._execute_pending(
            PendingFill(side="sell", base_price=base, is_stop=True),
            ledger,
            candle.open,
        )
        state.trade_count += 1
        state.round_trip_open_qty = None
        state.stop_price = None
        return {
            "side": "sell",
            "price": fill,
            "qty": ledger.last_fill_qty,
            "fee": ledger.last_fill_fee,
            "is_stop": True,
        }

    def buy_price(self, base_price: Decimal) -> Decimal:
        """The price a buy queued at ``base_price`` fills at: plus buy slippage."""
        return base_price * (ONE + self.slip)

    def _execute_pending(self, pending: PendingFill, ledger: Ledger, candle_open: Decimal) -> Decimal:
        """Apply a pending fill at its base price. Updates ledger in place.

        ``candle_open`` is the price reported for a buy the ledger cannot
        fund: the open it would fill at, or the signal's close in the
        bar-close model.
        """
        if pending.side == "buy":
            fill_price = self.buy_price(pending.base_price)
            equity = ledger.cash  # qty == 0 here
            qty = _buy_qty(
                cash=ledger.cash,
                fill_price=fill_price,
                fee_bps=self.fee_bps,
                max_account_pct=int(self.pack["risk"]["max_account_pct"]),
                equity=equity,
            )
            if qty <= ZERO:
                ledger.last_fill_qty = ZERO
                ledger.last_fill_fee = ZERO
                return candle_open
            cost = qty * fill_price
            fee = cost * Decimal(self.fee_bps) / TEN_THOUSAND
            ledger.cash -= cost + fee
            ledger.qty += qty
            ledger.last_fill_qty = qty
            ledger.last_fill_fee = fee
            return fill_price
        # sell
        fill_price = pending.base_price * (ONE - self.slip)
        qty = ledger.qty
        if qty <= ZERO:
            ledger.last_fill_qty = ZERO
            ledger.last_fill_fee = ZERO
            return fill_price
        proceeds = qty * fill_price
        fee = proceeds * Decimal(self.fee_bps) / TEN_THOUSAND
        ledger.cash += proceeds - fee
        ledger.qty = ZERO
        ledger.last_fill_qty = qty
        ledger.last_fill_fee = fee
        return fill_price


def entry_budget(cash: Decimal, equity: Decimal, max_account_pct: int) -> Decimal:
    """The most an entry may spend, fee included: min(equity * max_account_pct / 100, cash)."""
    budget_pct = equity * Decimal(max_account_pct) / Decimal(100)
    return min(budget_pct, cash)


def _buy_qty(
    cash: Decimal,
    fill_price: Decimal,
    fee_bps: int,
    max_account_pct: int,
    equity: Decimal,
) -> Decimal:
    """Compute the entry quantity, rounded DOWN to 8 decimals.

    Budget = min(equity * max_account_pct / 100, cash). The qty is sized so
    that the total spend (cost + fee) does not exceed the budget. We round
    DOWN to 8 decimals, so the spend is always <= budget, never above.
    """
    if fill_price <= ZERO or max_account_pct <= 0:
        return ZERO
    budget = entry_budget(cash=cash, equity=equity, max_account_pct=max_account_pct)
    if budget <= ZERO:
        return ZERO
    fee_mult = ONE + Decimal(fee_bps) / TEN_THOUSAND
    raw = budget / (fill_price * fee_mult)
    qty = raw.quantize(QTY_QUANT, rounding=ROUND_DOWN)
    if qty <= ZERO:
        return ZERO
    cost = qty * fill_price
    fee = cost * Decimal(fee_bps) / TEN_THOUSAND
    # Safety: the brief says cash must stay >= 0. Quantized spend must fit.
    if cost + fee > cash:
        # Reduce to the largest qty whose total cost fits in `cash`.
        max_total = cash
        # cost + fee = cost * (1 + fee_bps/10000) = cost * fee_mult
        max_cost = max_total / fee_mult
        qty = (max_cost / fill_price).quantize(QTY_QUANT, rounding=ROUND_DOWN)
        qty = max(qty, ZERO)
    return qty
