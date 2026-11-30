"""The backtest trade list: fill legs and round trips from ``BarRecord``s.

Public surface:
    * ``record_legs`` / ``bar_legs`` - every simulated fill leg, reconciled
      with the ledger (the one leg derivation; research fills and costs use it)
    * ``round_trips`` - the round trips, the position still open at the last
      bar and the missed entries
    * ``trade_list_to_json`` - exact decimal text for the analytics side-car

``BarRecord`` keeps one fill slot per bar, and ``Backtester.run()`` records
stay as they are. When a fresh long is stopped on its own entry candle, that
slot holds only the stop, so the entry leg is rebuilt exactly as
``Backtester._execute_pending`` priced it: the bar's open plus slippage, the
stop's quantity, and the fee on that cost. Every bar's legs must reproduce
the ledger's ``cash_after`` and ``qty_after``; if any bar does not, nothing
is reported rather than a guess.

Round trips (docs/metrics.md):
    * Entry and exit are the bars whose fills opened and closed the position.
      ``bars_held`` counts the bar closes the position was held through
      (exit bar minus entry bar; 0 for a stop on the entry candle).
    * ``exit_kind`` is ``stop`` or ``signal``. ``planned_stop`` is the stop the
      entry signal set: the ``target.stop_price`` of the bar before the entry
      bar (the decision trace shows it). ``stop_fill`` is the realized stop
      fill, ``min(stop, open) * (1 - slip)`` on the bar that triggered it.
    * MAE and MFE inclusion rule: every bar from the entry bar to the bar
      before the exit bar gives its low and high (the entry fills at the
      entry bar's open, so that whole bar follows it). The exit bar gives only
      prices known to come before the exit: its open, and for a stop the
      stop's base price ``min(stop, open)``. An open position counts every bar
      through the last one. Both are signed percent changes from the entry
      fill price.
    * ``net_pnl`` is exit proceeds less both fees and the entry cost;
      ``return_pct`` divides it by what the entry spent, fee included.
    * A buy whose quantity rounds down to zero bought nothing: it is a missed
      entry, never a trade.

Decimal throughout, under a fixed 28-digit context; no clock, no IO.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Context, Decimal, localcontext

from .engine import BarRecord

ZERO = Decimal(0)
ONE = Decimal(1)
HUNDRED = Decimal(100)
TEN_THOUSAND = Decimal(10000)

EXIT_STOP = "stop"
EXIT_SIGNAL = "signal"

# The engine's money arithmetic runs at Python's default 28 digits; the trade
# list pins that context so its figures never depend on a caller's.
DECIMAL_CONTEXT = Context(prec=28, rounding=ROUND_HALF_EVEN)


@dataclass(frozen=True)
class RoundTrip:
    """One closed position: entered on one fill, left on the next."""

    entry_ts_ms: int
    exit_ts_ms: int
    bars_held: int
    qty: Decimal
    entry_price: Decimal
    exit_price: Decimal
    entry_fee: Decimal
    exit_fee: Decimal
    fees: Decimal
    exit_kind: str  # EXIT_STOP or EXIT_SIGNAL
    planned_stop: Decimal | None
    stop_fill: Decimal | None
    net_pnl: Decimal
    return_pct: Decimal
    mae_price: Decimal
    mae_pct: Decimal
    mfe_price: Decimal
    mfe_pct: Decimal


@dataclass(frozen=True)
class OpenTrade:
    """The position still held at the last bar; not a round trip."""

    entry_ts_ms: int
    bars_held: int
    qty: Decimal
    entry_price: Decimal
    entry_fee: Decimal
    planned_stop: Decimal | None
    mae_price: Decimal
    mae_pct: Decimal
    mfe_price: Decimal
    mfe_pct: Decimal


@dataclass(frozen=True)
class MissedEntry:
    """An entry whose buy rounded down to zero quantity."""

    ts_ms: int
    price: Decimal  # the fill price the buy would have paid: open * (1 + slip)


@dataclass(frozen=True)
class TradeList:
    trips: tuple[RoundTrip, ...]
    open_trade: OpenTrade | None
    missed_entries: tuple[MissedEntry, ...]


def _slip(slippage_bps: int, slippage_mult: float) -> Decimal:
    """The engine's slippage fraction, built exactly as ``Backtester`` builds it."""
    return (Decimal(int(slippage_bps)) / TEN_THOUSAND) * Decimal(str(slippage_mult))


def record_legs(
    records: Sequence[BarRecord],
    *,
    starting_cash: Decimal,
    fee_bps: int,
    slippage_bps: int,
    slippage_mult: float,
) -> list[list[dict]] | None:
    """Return each record's fill legs, in execution order, or ``None``.

    Each leg is ``{side, price, qty, fee, is_stop}`` with exact Decimal
    values. A zero-quantity buy bought nothing and is left out. The legs of
    an entry-candle stop are the rebuilt buy, then the stop. ``None`` when
    any bar's legs do not reproduce its ledger ``cash_after`` and
    ``qty_after`` exactly.
    """
    fee = Decimal(int(fee_bps))
    slip = _slip(slippage_bps, slippage_mult)
    out: list[list[dict]] = []
    cash = Decimal(starting_cash)
    qty = Decimal(0)
    for record in records:
        legs: list[dict] = []
        slot = record.fill
        if slot is not None:
            if slot["side"] == "sell" and slot["is_stop"] and qty == 0:
                # Entry-candle stop: the buy filled at this bar's open first.
                price = record.open * (Decimal(1) + slip)
                legs.append(
                    {
                        "side": "buy",
                        "price": price,
                        "qty": slot["qty"],
                        "fee": slot["qty"] * price * fee / TEN_THOUSAND,
                        "is_stop": False,
                    }
                )
            if slot["qty"] > 0:
                legs.append(
                    {
                        "side": slot["side"],
                        "price": slot["price"],
                        "qty": slot["qty"],
                        "fee": slot["fee"],
                        "is_stop": bool(slot["is_stop"]),
                    }
                )
        for leg in legs:
            amount = leg["qty"] * leg["price"]
            if leg["side"] == "buy":
                cash -= amount + leg["fee"]
                qty += leg["qty"]
            else:
                cash += amount - leg["fee"]
                qty -= leg["qty"]
        if cash != record.cash_after or qty != record.qty_after:
            return None
        out.append(legs)
    return out


def bar_legs(
    records: Sequence[BarRecord],
    *,
    starting_cash: Decimal,
    fee_bps: int,
    slippage_bps: int,
    slippage_mult: float,
) -> dict[int, list[dict]] | None:
    """``record_legs`` keyed by the ``bar_ts`` each bar's legs filled on.

    Bars without a leg are left out. ``None`` exactly when ``record_legs``
    is ``None``.
    """
    per_record = record_legs(
        records,
        starting_cash=starting_cash,
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
        slippage_mult=slippage_mult,
    )
    if per_record is None:
        return None
    out: dict[int, list[dict]] = {}
    for record, legs in zip(records, per_record, strict=True):
        if legs:
            out[record.ts_ms] = legs
    return out


def round_trips(
    records: Sequence[BarRecord],
    *,
    stop_prices: Sequence[Decimal | None],
    starting_cash: Decimal,
    fee_bps: int,
    slippage_bps: int,
    slippage_mult: float,
) -> TradeList | None:
    """Derive the trade list of one backtest from its records.

    ``stop_prices`` holds every bar's ``target.stop_price`` (``Backtester.targets``),
    one per record; a trade's planned stop is the one on the bar before its
    entry bar. ``None`` when the legs do not reconcile with the ledger, or a
    stop fill is not ``min(planned stop, open)`` less slippage: the records
    and stops then do not describe one run, and nothing is guessed.
    """
    if len(stop_prices) != len(records):
        raise ValueError(f"stop_prices has {len(stop_prices)} entries for {len(records)} records")
    with localcontext(DECIMAL_CONTEXT):
        per_record = record_legs(
            records,
            starting_cash=starting_cash,
            fee_bps=fee_bps,
            slippage_bps=slippage_bps,
            slippage_mult=slippage_mult,
        )
        if per_record is None:
            return None
        slip = _slip(slippage_bps, slippage_mult)
        trips: list[RoundTrip] = []
        missed: list[MissedEntry] = []
        entry: tuple[int, dict] | None = None
        for index, (record, legs) in enumerate(zip(records, per_record, strict=True)):
            slot = record.fill
            if slot is not None and slot["side"] == "buy" and slot["qty"] == 0:
                missed.append(MissedEntry(ts_ms=record.ts_ms, price=record.open * (ONE + slip)))
            for leg in legs:
                if leg["side"] == "buy":
                    if entry is not None:
                        return None
                    entry = (index, leg)
                    continue
                if entry is None:
                    return None
                trip = _close(records, entry, index, leg, stop_prices, slip)
                if trip is None:
                    return None
                trips.append(trip)
                entry = None
        open_trade = _open(records, entry, stop_prices) if entry is not None else None
        return TradeList(trips=tuple(trips), open_trade=open_trade, missed_entries=tuple(missed))


def _planned_stop(stop_prices: Sequence[Decimal | None], entry_index: int) -> Decimal | None:
    """The stop the entry signal set: its target on the bar before the entry bar."""
    return stop_prices[entry_index - 1] if entry_index > 0 else None


def _held_range(records: Sequence[BarRecord], start: int, stop: int) -> tuple[list[Decimal], list[Decimal]]:
    """Lows and highs of ``records[start:stop]``: bars held through their whole range."""
    held = records[start:stop]
    return [r.low for r in held], [r.high for r in held]


def _pct(price: Decimal, entry_price: Decimal) -> Decimal:
    return (price / entry_price - ONE) * HUNDRED


def _close(
    records: Sequence[BarRecord],
    entry: tuple[int, dict],
    exit_index: int,
    leg: dict,
    stop_prices: Sequence[Decimal | None],
    slip: Decimal,
) -> RoundTrip | None:
    entry_index, buy = entry
    exit_bar = records[exit_index]
    planned = _planned_stop(stop_prices, entry_index)
    lows, highs = _held_range(records, entry_index, exit_index)
    # The exit bar: only what came before the exit.
    lows.append(exit_bar.open)
    highs.append(exit_bar.open)
    stop_fill: Decimal | None = None
    if leg["is_stop"]:
        if planned is None:
            return None
        base = min(planned, exit_bar.open)
        if leg["price"] != base * (ONE - slip):
            return None
        stop_fill = leg["price"]
        lows.append(base)
    qty = buy["qty"]
    cost = qty * buy["price"]
    spend = cost + buy["fee"]
    net = qty * leg["price"] - leg["fee"] - cost - buy["fee"]
    low = min(lows)
    high = max(highs)
    return RoundTrip(
        entry_ts_ms=records[entry_index].ts_ms,
        exit_ts_ms=exit_bar.ts_ms,
        bars_held=exit_index - entry_index,
        qty=qty,
        entry_price=buy["price"],
        exit_price=leg["price"],
        entry_fee=buy["fee"],
        exit_fee=leg["fee"],
        fees=buy["fee"] + leg["fee"],
        exit_kind=EXIT_STOP if leg["is_stop"] else EXIT_SIGNAL,
        planned_stop=planned,
        stop_fill=stop_fill,
        net_pnl=net,
        return_pct=net / spend * HUNDRED,
        mae_price=low,
        mae_pct=_pct(low, buy["price"]),
        mfe_price=high,
        mfe_pct=_pct(high, buy["price"]),
    )


def _open(records: Sequence[BarRecord], entry: tuple[int, dict], stop_prices: Sequence[Decimal | None]) -> OpenTrade:
    entry_index, buy = entry
    lows, highs = _held_range(records, entry_index, len(records))
    low = min(lows)
    high = max(highs)
    return OpenTrade(
        entry_ts_ms=records[entry_index].ts_ms,
        bars_held=len(records) - entry_index,
        qty=buy["qty"],
        entry_price=buy["price"],
        entry_fee=buy["fee"],
        planned_stop=_planned_stop(stop_prices, entry_index),
        mae_price=low,
        mae_pct=_pct(low, buy["price"]),
        mfe_price=high,
        mfe_pct=_pct(high, buy["price"]),
    )


def _text(value: Decimal | None) -> str | None:
    """Plain fixed-point text (no exponent), or ``None``."""
    return None if value is None else format(value, "f")


def trade_list_to_json(trade_list: TradeList) -> dict:
    """``{trades, open_trade, missed_entries}`` with exact decimal text."""

    def trip(t: RoundTrip) -> dict:
        return {
            "entry_ts_ms": t.entry_ts_ms,
            "exit_ts_ms": t.exit_ts_ms,
            "bars_held": t.bars_held,
            "qty": _text(t.qty),
            "entry_price": _text(t.entry_price),
            "exit_price": _text(t.exit_price),
            "entry_fee": _text(t.entry_fee),
            "exit_fee": _text(t.exit_fee),
            "fees": _text(t.fees),
            "exit_kind": t.exit_kind,
            "planned_stop": _text(t.planned_stop),
            "stop_fill": _text(t.stop_fill),
            "net_pnl": _text(t.net_pnl),
            "return_pct": _text(t.return_pct),
            "mae_price": _text(t.mae_price),
            "mae_pct": _text(t.mae_pct),
            "mfe_price": _text(t.mfe_price),
            "mfe_pct": _text(t.mfe_pct),
        }

    held = trade_list.open_trade
    return {
        "trades": [trip(t) for t in trade_list.trips],
        "open_trade": None
        if held is None
        else {
            "entry_ts_ms": held.entry_ts_ms,
            "bars_held": held.bars_held,
            "qty": _text(held.qty),
            "entry_price": _text(held.entry_price),
            "entry_fee": _text(held.entry_fee),
            "planned_stop": _text(held.planned_stop),
            "mae_price": _text(held.mae_price),
            "mae_pct": _text(held.mae_pct),
            "mfe_price": _text(held.mfe_price),
            "mfe_pct": _text(held.mfe_pct),
        },
        "missed_entries": [{"ts_ms": m.ts_ms, "price": _text(m.price)} for m in trade_list.missed_entries],
    }
