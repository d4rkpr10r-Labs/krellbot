"""Shared-capital backtest: several packs against one Decimal ledger.

Public surface:
    * `PortfolioPack` - one pack, the pair it trades and that pair's candles
    * `PortfolioBacktester` - checks its inputs when built, then `run()`
    * `PortfolioRefused` - the typed construction refusal (`code`, `detail`)
    * `PortfolioResult` - per-pack attempts, fills and refusals, the total
      equity curve and the return against total starting capital;
      `to_json()` gives it as exact Decimal text

Locked rules:
    * One cash balance. A single `Ledger` holds the shared quote cash, as the
      packs on one venue share its paper wallet. While a pack acts, the
      ledger's ``qty`` holds that pack's position; it is put back after.
    * The single engine decides every fill. Each pack's signals, sizing,
      fees, slippage and stops run through `Backtester.step_bar`, so one
      pack alone gets the single backtest's fills and equity, bar for bar.
    * Declared order. Within a bar the packs act one after another in the
      order given (decision 21), and each finishes its whole bar step before
      the next starts: first its stop or its queued fill, then its close
      signal. A queued fill fills at the bar's open. A stop fills at
      ``min(stop, open)``, so when the bar opens above the stop it fills
      later in the bar than the open.
    * An entry is sized from the cash left once every pack declared before
      it has acted on this bar, the proceeds of their stops included. So an
      earlier pack's stop that fills after the open still funds a later
      pack's entry at that same open. This is a simplification, and it
      matches `run.tick`, which sizes each arm from the venue's free cash in
      config order. A later pack's exit or stop never funds an earlier
      pack's entry on the same bar.
    * Sizing. An entry may spend ``max_account_pct`` of the shared cash free
      at that moment, as the single engine sizes from its own cash when flat
      and the paper tick from the venue's free cash. When that budget cannot
      buy one 0.00000001 lot, fee included, the entry is an
      ``insufficient_cash`` refusal, never a fill of quantity 0. There are no
      partial fills: a funded entry fills its whole size.
    * Alignment. Every series carries the same bars: the same length and
      the same ``ts_ms`` at every index. Nothing is trimmed, filled or
      resampled; series that differ are refused, and so are packs on
      different timeframes. Choosing a common window is the caller's step.
    * Distinct pairs only (decision 18): two packs on one pair are refused.
      Pairs are compared after `data.instruments.human_pair` with its ``/``
      dropped, so ``SUIUSD``, ``suiusd``, ``SUI/USD`` and ``sui-usd`` are
      one pair. A venue's own aliases (Kraken ``XXBTZUSD`` and ``BTC/USD``)
      need that venue's symbols, which this engine does not have.
    * Return is measured against total starting capital:
      ``(final equity / starting capital - 1) * 100``, the receipt's formula.
    * Decimal throughout; no float on any money path, no clock, no IO.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, NoReturn

from krellbot.data.instruments import human_pair
from krellbot.pack.model import Candle

from .engine import (
    MAX_MONEY,
    QTY_QUANT,
    TEN_THOUSAND,
    ZERO,
    Backtester,
    LoopState,
    NumericRangeExceeded,
    entry_budget,
)
from .ledger import Ledger
from .receipt import pack_sha256

ONE = Decimal(1)
HUNDRED = Decimal(100)

RESULT_KIND = "portfolio_backtest"
RESULT_SCHEMA_VERSION = 1

# Construction refusal codes.
NO_PACKS = "no_packs"
PACK_INVALID = "pack_invalid"
CAPITAL_NOT_DECIMAL = "capital_not_decimal"
CAPITAL_NOT_POSITIVE = "capital_not_positive"
NUMERIC_OUT_OF_RANGE = "numeric_out_of_range"
COSTS_INVALID = "costs_invalid"
DUPLICATE_PAIR = "duplicate_pair"
MIXED_TIMEFRAMES = "mixed_timeframes"
EMPTY_SERIES = "empty_series"
SERIES_INVALID = "series_invalid"
SERIES_MISALIGNED = "series_misaligned"

# The refusal an unfunded entry gets while the run goes on.
INSUFFICIENT_CASH = "insufficient_cash"

# Attempt intents and outcomes.
INTENT_ENTRY = "entry"
INTENT_EXIT = "exit"
INTENT_STOP = "stop"
OUTCOME_FILLED = "filled"


class PortfolioRefused(ValueError):
    """The inputs cannot run as one shared-capital backtest.

    ``code`` is one of the fixed construction codes above; ``detail`` names
    what was wrong (pack index, bar, timestamps) as ints and strings.
    """

    def __init__(self, code: str, message: str, detail: dict[str, Any] | None = None) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.detail = dict(detail or {})


@dataclass(frozen=True)
class PortfolioPack:
    """One pack in the portfolio: the pack, its pair and that pair's candles."""

    pack: dict
    pair: str
    candles: Sequence[Candle]


@dataclass(frozen=True)
class Attempt:
    """One order a pack's signal or stop sent to a bar's open, and what came of it."""

    bar: int
    ts_ms: int
    intent: str  # INTENT_ENTRY, INTENT_EXIT or INTENT_STOP
    outcome: str  # OUTCOME_FILLED or INSUFFICIENT_CASH

    def to_json(self) -> dict[str, Any]:
        return {"bar": self.bar, "ts_ms": self.ts_ms, "intent": self.intent, "outcome": self.outcome}


@dataclass(frozen=True)
class Fill:
    """One filled leg, exactly as the single engine priced it."""

    bar: int
    ts_ms: int
    side: str
    price: Decimal
    qty: Decimal
    fee: Decimal
    is_stop: bool

    def to_json(self) -> dict[str, Any]:
        return {
            "bar": self.bar,
            "ts_ms": self.ts_ms,
            "side": self.side,
            "price": str(self.price),
            "qty": str(self.qty),
            "fee": str(self.fee),
            "is_stop": self.is_stop,
        }


@dataclass(frozen=True)
class Refusal:
    """An entry the shared cash could not fund.

    The trigger is the single engine's own sizing, which bought nothing.
    ``wanted_notional`` is the entry's sizing budget (``max_account_pct`` of
    ``available_cash``). ``cost_minimum`` is what one 0.00000001 lot costs at
    ``fill_price``, fee included: a closed-form figure reported beside the
    budget, which is below it at any ordinary price precision.
    """

    code: str
    pack_index: int
    pack_id: str
    pair: str
    bar: int
    ts_ms: int
    fill_price: Decimal
    wanted_notional: Decimal
    available_cash: Decimal
    cost_minimum: Decimal

    def to_json(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "pack_index": self.pack_index,
            "pack_id": self.pack_id,
            "pair": self.pair,
            "bar": self.bar,
            "ts_ms": self.ts_ms,
            "fill_price": str(self.fill_price),
            "wanted_notional": str(self.wanted_notional),
            "available_cash": str(self.available_cash),
            "cost_minimum": str(self.cost_minimum),
        }


@dataclass(frozen=True)
class PackOutcome:
    """One pack's run: in declared order, with every attempt, fill and refusal."""

    index: int
    pack_id: str
    pack_version: str
    pack_sha256: str
    pair: str
    max_account_pct: int
    attempts: tuple[Attempt, ...]
    fills: tuple[Fill, ...]
    refusals: tuple[Refusal, ...]
    trade_count: int
    final_qty: Decimal

    def to_json(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "pack_id": self.pack_id,
            "pack_version": self.pack_version,
            "pack_sha256": self.pack_sha256,
            "pair": self.pair,
            "max_account_pct": self.max_account_pct,
            "attempts": [a.to_json() for a in self.attempts],
            "fills": [f.to_json() for f in self.fills],
            "refusals": [r.to_json() for r in self.refusals],
            "trade_count": self.trade_count,
            "final_qty": str(self.final_qty),
        }


@dataclass(frozen=True)
class EquityPoint:
    """The portfolio at one bar's close: shared cash, total equity, positions.

    ``equity`` is ``cash`` plus each pack's position at its own close, added
    in declared order; ``positions`` holds those quantities in that order.
    """

    bar: int
    ts_ms: int
    cash: Decimal
    equity: Decimal
    positions: tuple[Decimal, ...]

    def to_json(self) -> dict[str, Any]:
        return {
            "bar": self.bar,
            "ts_ms": self.ts_ms,
            "cash": str(self.cash),
            "equity": str(self.equity),
            "positions": [str(q) for q in self.positions],
        }


@dataclass(frozen=True)
class PortfolioResult:
    """A shared-capital backtest. Simulated: never market performance."""

    timeframe: str
    starting_capital: Decimal
    fee_bps: int
    slippage_bps: int
    slippage_mult: Decimal
    packs: tuple[PackOutcome, ...]
    equity_curve: tuple[EquityPoint, ...]
    final_cash: Decimal
    final_equity: Decimal
    total_return_pct: Decimal

    def to_json(self) -> dict[str, Any]:
        """The result as JSON-ready values: every Decimal as its exact text."""
        return {
            "kind": RESULT_KIND,
            "schema_version": RESULT_SCHEMA_VERSION,
            "timeframe": self.timeframe,
            "starting_capital": str(self.starting_capital),
            "fee_bps": self.fee_bps,
            "slippage_bps": self.slippage_bps,
            "slippage_mult": str(self.slippage_mult),
            "bar_count": len(self.equity_curve),
            "declared_order": [{"index": p.index, "pack_id": p.pack_id, "pair": p.pair} for p in self.packs],
            "packs": [p.to_json() for p in self.packs],
            "equity_curve": [point.to_json() for point in self.equity_curve],
            "final_cash": str(self.final_cash),
            "final_equity": str(self.final_equity),
            "total_return_pct": str(self.total_return_pct),
        }


def pair_key(pair: str) -> str:
    """The form two pairs are compared in: `human_pair` with its ``/`` dropped.

    ``SUIUSD``, ``suiusd``, ``SUI/USD`` and `` sui-usd `` all give ``SUIUSD``.
    """
    return human_pair(pair).replace("/", "")


def min_entry_cost(fill_price: Decimal, fee_bps: int) -> Decimal:
    """What the smallest entry the engine can fill costs: one 0.00000001 lot plus its fee.

    The fee is the engine's: ``cost * fee_bps / 10000``.
    """
    cost = QTY_QUANT * fill_price
    return cost + cost * Decimal(fee_bps) / TEN_THOUSAND


@dataclass
class _Lane:
    """One pack's running state inside `PortfolioBacktester.run`."""

    index: int
    pack_id: str
    pack_version: str
    pack_sha256: str
    pair: str
    max_account_pct: int
    engine: Backtester
    targets: list
    state: LoopState = field(default_factory=LoopState)
    qty: Decimal = ZERO
    attempts: list[Attempt] = field(default_factory=list)
    fills: list[Fill] = field(default_factory=list)
    refusals: list[Refusal] = field(default_factory=list)


class PortfolioBacktester:
    """Run N packs over time-aligned candles against one Decimal ledger.

    Construction checks what the shared run needs and raises
    `PortfolioRefused` with a fixed code before anything runs:
        * the pack list, pairs, timeframes and ``max_account_pct``;
        * the capital and costs;
        * every series' prices and alignment.

    It does not lint the pack DSL; callers lint packs first, as research
    does. So ``run()`` can still raise what ``Backtester.run`` raises on the
    same input:
        * an evaluation error from a pack the lint would refuse;
        * `NumericRangeExceeded`;
        * ``decimal.InvalidOperation``;
        * the engine's cash-negative ``AssertionError`` at extreme magnitudes.

    ``run()`` is pure and repeatable.
    """

    def __init__(
        self,
        packs: Iterable[PortfolioPack],
        *,
        starting_capital: Decimal,
        fee_bps: int = 0,
        slippage_bps: int = 0,
        slippage_mult: Decimal = Decimal("1.0"),
    ) -> None:
        legs = tuple(packs)
        if not legs:
            _refuse(NO_PACKS, "a portfolio needs at least one pack")
        _check_capital(starting_capital)
        _check_costs(fee_bps, slippage_bps, slippage_mult)
        seen_pairs: dict[str, int] = {}
        for index, leg in enumerate(legs):
            _check_pack(index, leg)
            first = seen_pairs.setdefault(pair_key(leg.pair), index)
            if first != index:
                _refuse(
                    DUPLICATE_PAIR,
                    "two packs on one pair cannot share capital; give each pack its own pair",
                    pair=leg.pair,
                    first_pair=legs[first].pair,
                    first_index=first,
                    index=index,
                )
        timeframes = [leg.pack["timeframe"] for leg in legs]
        if len(set(timeframes)) != 1:
            _refuse(MIXED_TIMEFRAMES, "every pack must run on one timeframe", timeframes=timeframes)
        for index, leg in enumerate(legs):
            _check_series(index, leg.candles)
        _check_aligned(legs)

        self.packs = legs
        self.starting_capital = starting_capital
        self.fee_bps = fee_bps
        self.slippage_bps = slippage_bps
        self.slippage_mult = slippage_mult
        self.timeframe: str = timeframes[0]

    def run(self) -> PortfolioResult:
        """Step every bar, packs in declared order, against one cash ledger."""
        book = Ledger(cash=self.starting_capital)
        lanes = [self._lane(index, leg) for index, leg in enumerate(self.packs)]
        clock = lanes[0].engine.candles
        curve: list[EquityPoint] = []
        for t, bar in enumerate(clock):
            for lane in lanes:
                self._step(lane, t, book)
            equity = book.cash
            for lane in lanes:
                equity = equity + lane.qty * lane.engine.candles[t].close
            if equity > MAX_MONEY:
                raise NumericRangeExceeded(f"equity exceeded {MAX_MONEY} at ts_ms={bar.ts_ms}")
            assert book.cash >= ZERO, f"cash negative at t={t}: {book.cash}"
            curve.append(
                EquityPoint(
                    bar=t,
                    ts_ms=bar.ts_ms,
                    cash=book.cash,
                    equity=equity,
                    positions=tuple(lane.qty for lane in lanes),
                )
            )
        final_equity = curve[-1].equity
        return PortfolioResult(
            timeframe=self.timeframe,
            starting_capital=self.starting_capital,
            fee_bps=self.fee_bps,
            slippage_bps=self.slippage_bps,
            slippage_mult=self.slippage_mult,
            packs=tuple(_outcome(lane) for lane in lanes),
            equity_curve=tuple(curve),
            final_cash=book.cash,
            final_equity=final_equity,
            total_return_pct=(final_equity / self.starting_capital - ONE) * HUNDRED,
        )

    def _lane(self, index: int, leg: PortfolioPack) -> _Lane:
        engine = Backtester(
            leg.pack,
            list(leg.candles),
            starting_cash=self.starting_capital,
            fee_bps=self.fee_bps,
            slippage_bps=self.slippage_bps,
            slippage_mult=self.slippage_mult,
        )
        return _Lane(
            index=index,
            pack_id=_text(leg.pack.get("id")),
            pack_version=_text(leg.pack.get("version")),
            pack_sha256=pack_sha256(leg.pack),
            pair=leg.pair,
            # Converted as Backtester._execute_pending converts it.
            max_account_pct=int(leg.pack["risk"]["max_account_pct"]),
            engine=engine,
            targets=engine.prepare_targets(),
        )

    def _step(self, lane: _Lane, t: int, book: Ledger) -> None:
        """One pack's bar step on the shared ledger; record what it did."""
        pending = lane.state.pending
        cash_before = book.cash
        book.qty = lane.qty
        legs = lane.engine.step_bar(t, lane.targets[t], book, lane.state)
        lane.qty = book.qty
        book.qty = ZERO
        ts_ms = lane.engine.candles[t].ts_ms
        for leg in legs:
            if leg["side"] == "buy" and leg["qty"] == ZERO:
                # The engine sized this entry to nothing: the shared cash
                # could not fund one lot. It is refused, never filled at 0.
                assert pending is not None and pending.side == "buy"
                fill_price = lane.engine.buy_price(pending.base_price)
                lane.refusals.append(
                    Refusal(
                        code=INSUFFICIENT_CASH,
                        pack_index=lane.index,
                        pack_id=lane.pack_id,
                        pair=lane.pair,
                        bar=t,
                        ts_ms=ts_ms,
                        fill_price=fill_price,
                        # The single engine sizes a flat pack with equity = cash.
                        wanted_notional=entry_budget(
                            cash=cash_before, equity=cash_before, max_account_pct=lane.max_account_pct
                        ),
                        available_cash=cash_before,
                        cost_minimum=min_entry_cost(fill_price, self.fee_bps),
                    )
                )
                lane.attempts.append(Attempt(bar=t, ts_ms=ts_ms, intent=INTENT_ENTRY, outcome=INSUFFICIENT_CASH))
                continue
            assert leg["qty"] > ZERO, f"{leg['side']} of quantity {leg['qty']} at t={t}"
            if leg["is_stop"]:
                intent = INTENT_STOP
            elif leg["side"] == "buy":
                intent = INTENT_ENTRY
            else:
                intent = INTENT_EXIT
            lane.fills.append(
                Fill(
                    bar=t,
                    ts_ms=ts_ms,
                    side=leg["side"],
                    price=leg["price"],
                    qty=leg["qty"],
                    fee=leg["fee"],
                    is_stop=bool(leg["is_stop"]),
                )
            )
            lane.attempts.append(Attempt(bar=t, ts_ms=ts_ms, intent=intent, outcome=OUTCOME_FILLED))


def _outcome(lane: _Lane) -> PackOutcome:
    return PackOutcome(
        index=lane.index,
        pack_id=lane.pack_id,
        pack_version=lane.pack_version,
        pack_sha256=lane.pack_sha256,
        pair=lane.pair,
        max_account_pct=lane.max_account_pct,
        attempts=tuple(lane.attempts),
        fills=tuple(lane.fills),
        refusals=tuple(lane.refusals),
        trade_count=lane.state.trade_count,
        final_qty=lane.qty,
    )


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _refuse(code: str, message: str, **detail: Any) -> NoReturn:
    raise PortfolioRefused(code, message, detail)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _check_capital(capital: Any) -> None:
    if not isinstance(capital, Decimal):
        _refuse(CAPITAL_NOT_DECIMAL, "starting capital must be a Decimal", type=type(capital).__name__)
    if not capital.is_finite() or capital <= ZERO:
        _refuse(CAPITAL_NOT_POSITIVE, "starting capital must be above zero", starting_capital=str(capital))
    if capital > MAX_MONEY:
        _refuse(
            NUMERIC_OUT_OF_RANGE,
            f"starting capital exceeds the supported numeric range ({MAX_MONEY})",
            starting_capital=str(capital),
        )


def _check_costs(fee_bps: Any, slippage_bps: Any, slippage_mult: Any) -> None:
    for name, value in (("fee_bps", fee_bps), ("slippage_bps", slippage_bps)):
        if not _is_int(value) or value < 0:
            _refuse(COSTS_INVALID, f"{name} must be a whole number of basis points, zero or more", field=name)
    if not isinstance(slippage_mult, Decimal) or not slippage_mult.is_finite() or slippage_mult < ZERO:
        _refuse(COSTS_INVALID, "slippage_mult must be a Decimal, zero or more", field="slippage_mult")


def _check_pack(index: int, leg: Any) -> None:
    if not isinstance(leg, PortfolioPack):
        _refuse(PACK_INVALID, "each entry must be a PortfolioPack", index=index)
    if not isinstance(leg.pair, str) or not pair_key(leg.pair):
        _refuse(PACK_INVALID, "each pack needs the pair it trades", index=index)
    pack = leg.pack
    risk = pack.get("risk") if isinstance(pack, dict) else None
    pct = risk.get("max_account_pct") if isinstance(risk, dict) else None
    # The pack lint's integer: a whole number, ``25`` or ``25.0``, never a
    # bool. The engine reads it through ``int()``, so 25.0 runs as 25.
    whole = _is_int(pct) or (isinstance(pct, float) and pct.is_integer())
    if not whole or not 1 <= int(pct) <= 100:
        _refuse(PACK_INVALID, "risk.max_account_pct must be a whole number from 1 to 100", index=index)
    if not isinstance(pack.get("timeframe"), str):
        _refuse(PACK_INVALID, "the pack must name its timeframe", index=index)
    try:
        pack_sha256(pack)
    except (TypeError, ValueError):
        _refuse(PACK_INVALID, "the pack must be plain JSON", index=index)


def _check_series(index: int, candles: Any) -> None:
    if not isinstance(candles, Sequence) or len(candles) == 0:
        _refuse(EMPTY_SERIES, "every pack needs candles", index=index)
    for bar, candle in enumerate(candles):
        if not isinstance(candle, Candle) or not _is_int(candle.ts_ms):
            _refuse(SERIES_INVALID, "every bar must be a Candle with an integer ts_ms", index=index, bar=bar)
        for price in (candle.open, candle.high, candle.low, candle.close):
            if not isinstance(price, Decimal) or not price.is_finite() or price <= ZERO:
                _refuse(SERIES_INVALID, "every price must be a Decimal above zero", index=index, bar=bar)


def _check_aligned(legs: Sequence[PortfolioPack]) -> None:
    """Every series must carry the first one's bars: same length, same ts_ms."""
    clock = [candle.ts_ms for candle in legs[0].candles]
    for index, leg in enumerate(legs[1:], start=1):
        stamps = [candle.ts_ms for candle in leg.candles]
        if stamps == clock:
            continue
        for bar, (want, got) in enumerate(zip(clock, stamps)):
            if want != got:
                _refuse(
                    SERIES_MISALIGNED,
                    "every series must carry the same bars; choose a common window first",
                    index=index,
                    bar=bar,
                    ts_ms=got,
                    expected_ts_ms=want,
                )
        _refuse(
            SERIES_MISALIGNED,
            "every series must carry the same bars; choose a common window first",
            index=index,
            bar_count=len(stamps),
            expected_bar_count=len(clock),
        )
