"""Shared-capital backtest: several packs, one Decimal ledger, declared order.

``krellbot.backtest.portfolio.PortfolioBacktester`` runs N packs over
time-aligned candles against one cash balance. Packs act in declared order
within a bar, each finishing its bar step before the next. An entry the
shared cash cannot fund is a typed ``insufficient_cash`` refusal, never a
fill of quantity 0. Return is measured against total starting capital. One
pack alone gets the single backtest's records bar for bar, so the single
engine's receipt, records and pinned digests stay what they were.

Every scenario below is explicitly synthetic local data, never market data.
Expected values are worked out by hand from literal prices with Decimal
arithmetic that mirrors the engine's locked rules (buy at
``open * (1 + slip)``, a fee of ``notional * fee_bps / 10000`` on every fill,
an entry budget of ``max_account_pct`` of the cash free at that moment,
entry quantity rounded down to 8 decimals). The code under test is never
used to produce an expected value.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import random
from decimal import Decimal, FloatOperation, localcontext

import pytest

from krellbot.api.jobs import canonical_receipt_bytes
from krellbot.backtest import portfolio as portfolio_module
from krellbot.backtest.engine import Backtester, BarRecord
from krellbot.backtest.portfolio import (
    INSUFFICIENT_CASH,
    PortfolioBacktester,
    PortfolioPack,
    PortfolioRefused,
    PortfolioResult,
)
from krellbot.backtest.receipt import build_receipt
from krellbot.backtest.trades import record_legs, round_trips
from krellbot.pack.lint import check as lint_check
from krellbot.pack.model import Candle
from tests.test_backtest_trade_excursions import BUY, CASH0, PINNED_RECORDS_SHA256, H
from tests.test_backtest_trade_excursions import _candles as _excursion_candles
from tests.test_backtest_trade_excursions import _pack as _excursion_pack

LOT = Decimal("0.00000001")


def _pack(pack_id: str, pct: int, *, timeframe: str = "1h") -> dict:
    """sma2 crossover, 50% stop: an entry fires when close rises after a bar
    that did not rise; an exit when close falls after a bar that did not fall."""
    return {
        "schema_version": 1,
        "id": pack_id,
        "version": "1.0.0",
        "label": f"Synthetic shared-capital pack {pack_id}",
        "author": "krellbot tests",
        "origin": "Synthetic regression data for the shared-capital backtest; not market data.",
        "timeframe": timeframe,
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma2"],
        "exit": ["close", "crosses_below", "sma2"],
        "risk": {"max_account_pct": pct, "stop": {"type": "pct", "pct": 50}},
        "markets": [{"venue": "kraken", "pair": "SUIUSD"}],
    }


def _series(bars, *, start: int = 0) -> list[Candle]:
    """(open, high, low, close) per bar, one hour apart from ``start``."""
    out = []
    for i, bar in enumerate(bars):
        o, h, low, c = bar if len(bar) == 4 else bar * 4
        out.append(
            Candle(
                ts_ms=(start + i) * H,
                open=Decimal(o),
                high=Decimal(h),
                low=Decimal(low),
                close=Decimal(c),
                volume=Decimal(1),
            )
        )
    return out


def _digest(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _result_bytes(result: PortfolioResult) -> bytes:
    return json.dumps(result.to_json(), sort_keys=True, separators=(",", ":")).encode("utf-8")


# ---------------------------------------------------------------------------
# An entry the shared cash cannot fund (10 bps fee, no slippage)
# ---------------------------------------------------------------------------
#
# Both packs (max_account_pct 100) signal an entry at bar 2 and fill at bar
# 3's open: A at 100, B at 50. Capital 10010.0000015.
#
#   A first: 10010.0000015 / (100 * 1.001) = 100.0000000149850... -> 100.00000001
#            spend 100.00000001 * 100 * 1.001 = 10010.000001001
#            cash left 0.000000499
#   B next:  budget 0.000000499; one lot costs 0.00000001 * 50 * 1.001
#            = 0.0000005005 > 0.000000499 -> insufficient_cash
#
# Declared the other way round, B buys 200.00000002 for the same spend and
# leaves the same 0.000000499, below A's lot of 0.00000001 * 100 * 1.001
# = 0.000001001.
UNFUNDED_CAPITAL = Decimal("10010.0000015")
UNFUNDED_A = _series(
    [("100",), ("100",), ("100", "110", "100", "110"), ("100", "112", "100", "112"), ("112",), ("112",)]
)
UNFUNDED_B = _series([("50",), ("50",), ("50", "55", "50", "55"), ("50", "56", "50", "56"), ("56",), ("56",)])
LEFTOVER = Decimal("0.000000499")
A_LOT_COST = LOT * Decimal(100) * Decimal("1.001")  # 0.000001001
B_LOT_COST = LOT * Decimal(50) * Decimal("1.001")  # 0.0000005005


def _unfunded(order: str) -> PortfolioResult:
    legs = {
        "A": PortfolioPack(_pack("pack-a", 100), "AAAUSD", UNFUNDED_A),
        "B": PortfolioPack(_pack("pack-b", 100), "BBBUSD", UNFUNDED_B),
    }
    return PortfolioBacktester(
        [legs[name] for name in order],
        starting_capital=UNFUNDED_CAPITAL,
        fee_bps=10,
    ).run()


def test_the_unfunded_entry_arithmetic_matches_its_literals() -> None:
    assert ((UNFUNDED_CAPITAL / Decimal("100.1")) // LOT) * LOT == Decimal("100.00000001")
    assert ((UNFUNDED_CAPITAL / Decimal("50.05")) // LOT) * LOT == Decimal("200.00000002")
    spend_a = Decimal("100.00000001") * 100 * Decimal("1.001")
    spend_b = Decimal("200.00000002") * 50 * Decimal("1.001")
    assert spend_a == spend_b == Decimal("10010.000001001")
    assert UNFUNDED_CAPITAL - spend_a == LEFTOVER
    assert B_LOT_COST == Decimal("0.0000005005") > LEFTOVER
    assert A_LOT_COST == Decimal("0.000001001") > LEFTOVER


def test_an_entry_the_shared_cash_cannot_fund_is_a_typed_refusal_not_a_zero_fill() -> None:
    result = _unfunded("AB")
    a, b = result.packs
    assert [(f.bar, f.side, f.price, f.qty, f.fee) for f in a.fills] == [
        (3, "buy", Decimal(100), Decimal("100.00000001"), Decimal("10.000000001"))
    ]
    # B's entry bought nothing: no fill at all, and one refusal naming why.
    assert b.fills == ()
    assert [(x.intent, x.outcome) for x in b.attempts] == [("entry", INSUFFICIENT_CASH)]
    assert len(b.refusals) == 1
    refusal = b.refusals[0]
    assert refusal.code == INSUFFICIENT_CASH == "insufficient_cash"
    assert (refusal.pack_index, refusal.pack_id, refusal.pair) == (1, "pack-b", "BBBUSD")
    assert (refusal.bar, refusal.ts_ms) == (3, 3 * H)
    assert refusal.fill_price == Decimal(50)
    assert refusal.available_cash == LEFTOVER
    assert refusal.wanted_notional == LEFTOVER  # 100% of the cash left
    assert refusal.cost_minimum == B_LOT_COST
    assert refusal.wanted_notional < refusal.cost_minimum
    # On the wire every figure is exact Decimal text.
    assert result.to_json()["packs"][1]["refusals"] == [
        {
            "code": "insufficient_cash",
            "pack_index": 1,
            "pack_id": "pack-b",
            "pair": "BBBUSD",
            "bar": 3,
            "ts_ms": 3 * H,
            "fill_price": "50.0",
            "wanted_notional": "4.99E-7",
            "available_cash": "4.99E-7",
            # 0.00000001 * 50.0 = 5.00E-7; its fee 5.00E-7 * 10 / 10000 = 5E-10
            "cost_minimum": "5.005E-7",
        }
    ]
    # Nothing anywhere filled at quantity 0, and B held nothing at any bar.
    for pack in result.packs:
        assert all(f.qty > 0 for f in pack.fills)
    assert all(point.positions[1] == 0 for point in result.equity_curve)
    assert result.final_cash == LEFTOVER
    assert result.final_equity == LEFTOVER + Decimal("100.00000001") * 112


def test_a_refusal_names_the_budget_its_sizing_rule_wanted_from_the_cash_left() -> None:
    # B now sizes at 25%: its budget is a quarter of the 0.000000499 A left,
    # not a quarter of the starting capital or of the portfolio's equity.
    result = PortfolioBacktester(
        [
            PortfolioPack(_pack("pack-a", 100), "AAAUSD", UNFUNDED_A),
            PortfolioPack(_pack("pack-b", 25), "BBBUSD", UNFUNDED_B),
        ],
        starting_capital=UNFUNDED_CAPITAL,
        fee_bps=10,
    ).run()
    (refusal,) = result.packs[1].refusals
    assert refusal.available_cash == LEFTOVER
    assert refusal.wanted_notional == Decimal("0.00000012475")  # 0.000000499 * 25 / 100
    assert refusal.cost_minimum == B_LOT_COST
    assert result.packs[1].fills == ()


def test_declared_order_decides_which_entry_is_funded() -> None:
    ab = _unfunded("AB")
    ba = _unfunded("BA")
    assert [p.pack_id for p in ab.packs] == ["pack-a", "pack-b"]
    assert [p.pack_id for p in ba.packs] == ["pack-b", "pack-a"]
    assert ab.to_json()["declared_order"] == [
        {"index": 0, "pack_id": "pack-a", "pair": "AAAUSD"},
        {"index": 1, "pack_id": "pack-b", "pair": "BBBUSD"},
    ]
    assert ba.to_json()["declared_order"] == [
        {"index": 0, "pack_id": "pack-b", "pair": "BBBUSD"},
        {"index": 1, "pack_id": "pack-a", "pair": "AAAUSD"},
    ]
    funded = {p.pack_id: [(f.bar, f.qty) for f in p.fills] for p in ab.packs}
    refused = {p.pack_id: [(r.bar, r.cost_minimum) for r in p.refusals] for p in ab.packs}
    assert funded == {"pack-a": [(3, Decimal("100.00000001"))], "pack-b": []}
    assert refused == {"pack-a": [], "pack-b": [(3, B_LOT_COST)]}
    # Swap the order and the outcome swaps: B is funded, A is refused.
    funded = {p.pack_id: [(f.bar, f.qty) for f in p.fills] for p in ba.packs}
    refused = {p.pack_id: [(r.bar, r.pack_index, r.cost_minimum) for r in p.refusals] for p in ba.packs}
    assert funded == {"pack-b": [(3, Decimal("200.00000002"))], "pack-a": []}
    assert refused == {"pack-b": [], "pack-a": [(3, 1, A_LOT_COST)]}
    assert ba.packs[1].refusals[0].available_cash == LEFTOVER
    assert ba.final_equity == LEFTOVER + Decimal("200.00000002") * 56


# ---------------------------------------------------------------------------
# Within a bar each pack finishes its step before the next one starts
# ---------------------------------------------------------------------------
#
# Capital 10000, no costs. B (100%) buys 200 at bar 3's open of 50 and holds
# every unit of cash; its exit signal at bar 4 sells at bar 5's open of 60
# (12000). A (100%) signals an entry at bar 4 that fills at bar 5's open of
# 100: the same open as B's exit.
#   A declared first: A acts at bar 5 before B sells, finds 0 cash and is
#     refused; B then sells. Final equity 12000.
#   B declared first: B sells, then A buys 12000 / 100 = 120. Final equity
#     120 * 112 = 13440.
ORDER_A = _series([("100",)] * 4 + [("100", "110", "100", "110"), ("100", "112", "100", "112"), ("112",)])
ORDER_B = _series(
    [
        ("50",),
        ("50",),
        ("50", "55", "50", "55"),
        ("50", "60", "50", "60"),
        ("60", "60", "58", "58"),
        ("60", "60", "58", "58"),
        ("58",),
    ]
)


def _same_bar(order: str) -> PortfolioResult:
    legs = {
        "A": PortfolioPack(_pack("pack-a", 100), "AAAUSD", ORDER_A),
        "B": PortfolioPack(_pack("pack-b", 100), "BBBUSD", ORDER_B),
    }
    return PortfolioBacktester([legs[name] for name in order], starting_capital=Decimal(10000)).run()


def test_a_later_packs_exit_does_not_fund_an_earlier_packs_entry_on_the_same_bar() -> None:
    result = _same_bar("AB")
    a, b = result.packs
    assert [(f.bar, f.side, f.qty, f.price) for f in b.fills] == [
        (3, "buy", Decimal(200), Decimal(50)),
        (5, "sell", Decimal(200), Decimal(60)),
    ]
    assert a.fills == ()
    assert [(r.bar, r.available_cash, r.wanted_notional, r.cost_minimum) for r in a.refusals] == [
        (5, Decimal(0), Decimal(0), LOT * 100)
    ]
    assert result.final_equity == Decimal(12000)


def test_an_earlier_packs_exit_funds_a_later_packs_entry_on_the_same_bar() -> None:
    result = _same_bar("BA")
    b, a = result.packs
    assert [(f.bar, f.side, f.qty) for f in b.fills] == [(3, "buy", Decimal(200)), (5, "sell", Decimal(200))]
    assert [(f.bar, f.side, f.qty, f.price) for f in a.fills] == [(5, "buy", Decimal(120), Decimal(100))]
    assert a.refusals == ()
    assert result.final_cash == 0
    assert result.final_equity == Decimal(13440)


# Capital 10000, no costs. A (100%, 10% stop) signals at bar 2 (close 110,
# stop 99) and buys 100 at bar 3's open of 100, holding all the cash. Bar 5
# opens at 100 and trades down to 80, so A's stop fills at min(99, 100) = 99
# for 9900, later in the bar than its open. B (100%) signals at bar 4 and its
# entry fills at bar 5's open of 50.
#   A declared first: A's stop acts first and its proceeds fund B's entry at
#     that same open, 9900 / 50 = 198. This is the documented simplification,
#     the same as the paper tick's per-arm order.
#   B declared first: B acts before A's stop, finds no cash and is refused.
STOP_A = _series(
    [
        ("100",),
        ("100",),
        ("100", "110", "100", "110"),
        ("100", "112", "100", "112"),
        ("112",),
        ("100", "100", "80", "90"),
        ("90",),
    ]
)
STOP_B = _series([("50",)] * 4 + [("50", "55", "50", "55"), ("50", "56", "50", "56"), ("56",)])


def _same_bar_stop(order: str) -> PortfolioResult:
    stopper = _pack("pack-a", 100)
    stopper["risk"]["stop"] = {"type": "pct", "pct": 10}
    legs = {
        "A": PortfolioPack(stopper, "AAAUSD", STOP_A),
        "B": PortfolioPack(_pack("pack-b", 100), "BBBUSD", STOP_B),
    }
    return PortfolioBacktester([legs[name] for name in order], starting_capital=Decimal(10000)).run()


def test_an_earlier_packs_stop_funds_a_later_packs_entry_at_the_same_open() -> None:
    result = _same_bar_stop("AB")
    a, b = result.packs
    assert [(f.bar, f.side, f.qty, f.price, f.is_stop) for f in a.fills] == [
        (3, "buy", Decimal(100), Decimal(100), False),
        (5, "sell", Decimal(100), Decimal(99), True),
    ]
    assert [(x.bar, x.intent, x.outcome) for x in a.attempts] == [(3, "entry", "filled"), (5, "stop", "filled")]
    assert [(f.bar, f.side, f.qty, f.price) for f in b.fills] == [(5, "buy", Decimal(198), Decimal(50))]
    assert b.refusals == ()
    assert result.equity_curve[5].cash == 0
    assert result.final_equity == Decimal(198) * 56


def test_a_later_packs_stop_does_not_fund_an_earlier_packs_entry_at_the_same_open() -> None:
    result = _same_bar_stop("BA")
    b, a = result.packs
    assert [(f.bar, f.side, f.qty, f.price, f.is_stop) for f in a.fills] == [
        (3, "buy", Decimal(100), Decimal(100), False),
        (5, "sell", Decimal(100), Decimal(99), True),
    ]
    assert b.fills == ()
    assert [(r.bar, r.available_cash, r.wanted_notional, r.cost_minimum) for r in b.refusals] == [
        (5, Decimal(0), Decimal(0), LOT * 50)
    ]
    assert [(x.bar, x.intent, x.outcome) for x in b.attempts] == [(5, "entry", "insufficient_cash")]
    assert result.final_cash == result.final_equity == Decimal(9900)


# ---------------------------------------------------------------------------
# Return against total starting capital (no costs)
# ---------------------------------------------------------------------------
#
# Capital 10000. A (50%) and B (50%) both signal at bar 2 and fill at bar 3.
#   A: budget 10000 * 50% = 5000 at 100 -> 50, cash 5000
#   B: budget  5000 * 50% = 2500 at  50 -> 50, cash 2500 (free cash, not equity)
#   A exits at bar 5's open of 120 -> +6000, cash 8500
#   B still holds 50 at the last close of 40 -> 2000
# Final equity 10500: +5% of the 10000 starting capital. (Against the 7500
# that was deployed it would read +6.67%; that is not the measure.)
RETURN_A = _series(
    [
        ("100",),
        ("100",),
        ("100", "110", "100", "110"),
        ("100", "120", "100", "120"),
        ("120", "120", "115", "115"),
        ("120", "120", "110", "110"),
        ("110",),
    ]
)
RETURN_B = _series(
    [
        ("50",),
        ("50",),
        ("50", "55", "50", "55"),
        ("50", "60", "50", "60"),
        ("60",),
        ("60",),
        ("60", "60", "40", "40"),
    ]
)
#              bar:  0       1       2       3       4       5       6
RETURN_CASH = ["10000", "10000", "10000", "2500", "2500", "8500", "8500"]
# bar 3: 2500 + 50*120 + 50*60; bar 4: 2500 + 50*115 + 50*60;
# bar 5: 8500 + 50*60;          bar 6: 8500 + 50*40
RETURN_EQUITY = ["10000", "10000", "10000", "11500", "11250", "11500", "10500"]


def _return_run() -> PortfolioResult:
    return PortfolioBacktester(
        [
            PortfolioPack(_pack("pack-a", 50), "AAAUSD", RETURN_A),
            PortfolioPack(_pack("pack-b", 50), "BBBUSD", RETURN_B),
        ],
        starting_capital=Decimal(10000),
    ).run()


def test_return_is_measured_against_total_starting_capital() -> None:
    result = _return_run()
    a, b = result.packs
    assert [(f.bar, f.side, f.qty, f.price) for f in a.fills] == [
        (3, "buy", Decimal(50), Decimal(100)),
        (5, "sell", Decimal(50), Decimal(120)),
    ]
    assert [(f.bar, f.side, f.qty, f.price) for f in b.fills] == [(3, "buy", Decimal(50), Decimal(50))]
    assert [p.cash for p in result.equity_curve] == [Decimal(v) for v in RETURN_CASH]
    assert [p.equity for p in result.equity_curve] == [Decimal(v) for v in RETURN_EQUITY]
    assert [p.positions for p in result.equity_curve][3] == (Decimal(50), Decimal(50))
    assert result.equity_curve[-1].positions == (Decimal(0), Decimal(50))
    assert (a.trade_count, b.trade_count) == (1, 0)
    assert result.starting_capital == Decimal(10000)
    assert result.final_equity == Decimal(10500)
    assert result.total_return_pct == Decimal(5)
    # (10500 / 10000 - 1) * 100, the receipt's formula. The text carries the
    # 9 decimals of 50.00000000 * 100.0 = 5000.000000000.
    assert result.to_json()["total_return_pct"] == "5.000000000"
    # Each pack's net result is cash in less cash out plus what it still
    # holds; together they are the portfolio's, over the one capital.
    a_net = 50 * Decimal(120) - 50 * Decimal(100)
    b_net = 50 * Decimal(40) - 50 * Decimal(50)
    assert (a_net + b_net) / Decimal(10000) * 100 == result.total_return_pct


# ---------------------------------------------------------------------------
# One pack alone is the single backtest
# ---------------------------------------------------------------------------


def _record_rows(records) -> list[dict]:
    """The rows ``PINNED_RECORDS_SHA256`` digests (tests/test_backtest_trade_excursions.py)."""
    rows = [
        {k: (str(v) if isinstance(v, Decimal) else v) for k, v in dataclasses.asdict(r).items() if k != "fill"}
        for r in records
    ]
    for row, record in zip(rows, records, strict=True):
        row["fill"] = None if record.fill is None else {k: str(v) for k, v in record.fill.items()}
    return rows


def _single_records(result: PortfolioResult, candles: list[Candle]) -> list[BarRecord]:
    """A one-pack portfolio's run in the single engine's ``BarRecord`` shape.

    The fill slot is the bar's last filled leg; a refused entry takes the slot
    the single engine gives a buy of quantity 0 (the bar's open, qty and fee 0).
    """
    (pack,) = result.packs
    records = []
    for point, candle in zip(result.equity_curve, candles, strict=True):
        legs = [f for f in pack.fills if f.bar == point.bar]
        refused = [r for r in pack.refusals if r.bar == point.bar]
        slot = None
        if legs:
            leg = legs[-1]
            slot = {"side": leg.side, "price": leg.price, "qty": leg.qty, "fee": leg.fee, "is_stop": leg.is_stop}
        elif refused:
            slot = {"side": "buy", "price": candle.open, "qty": Decimal(0), "fee": Decimal(0), "is_stop": False}
        records.append(
            BarRecord(
                t=point.bar,
                ts_ms=point.ts_ms,
                open=candle.open,
                high=candle.high,
                low=candle.low,
                close=candle.close,
                cash_after=point.cash,
                qty_after=point.positions[0],
                equity=point.equity,
                fill=slot,
            )
        )
    return records


def _receipt_sha256(pack: dict, records, trade_count: int, cash: Decimal) -> str:
    receipt = build_receipt(
        pack,
        records,
        trade_count,
        data_manifest_sha256="0" * 64,
        venue="kraken",
        pair="SUIUSD",
        tf="1h",
        fee_bps=10,
        slippage_bps=20,
        slippage_mult=1.0,
        starting_cash=cash,
    )
    return hashlib.sha256(canonical_receipt_bytes(receipt)).hexdigest()


def _alone(cash: Decimal) -> tuple[Backtester, list[BarRecord], PortfolioResult]:
    single = Backtester(_excursion_pack(), _excursion_candles(), starting_cash=cash, fee_bps=10, slippage_bps=20)
    records = single.run()
    result = PortfolioBacktester(
        [PortfolioPack(_excursion_pack(), "SUIUSD", _excursion_candles())],
        starting_capital=cash,
        fee_bps=10,
        slippage_bps=20,
        slippage_mult=Decimal("1.0"),
    ).run()
    return single, records, result


def test_one_pack_alone_reproduces_the_pinned_single_backtest_bar_for_bar() -> None:
    # The trade-excursions fixture: a signal exit, a stop two bars in, a stop
    # on its own entry candle and a position still held at the last bar.
    single, records, result = _alone(CASH0)
    rebuilt = _single_records(result, _excursion_candles())
    assert _record_rows(rebuilt) == _record_rows(records)
    # main's digest of the single engine's records for this fixture.
    assert _digest(_record_rows(rebuilt)) == PINNED_RECORDS_SHA256
    (pack,) = result.packs
    assert pack.trade_count == single.trade_count == 3
    assert pack.refusals == ()
    # Every leg, the entry an entry-candle stop hides included, is the leg the
    # trade list derives from the single run, as exact Decimal text.
    legs = record_legs(records, starting_cash=CASH0, fee_bps=10, slippage_bps=20, slippage_mult=1.0)
    assert legs is not None
    expected = [{"bar": t, **{k: str(v) for k, v in leg.items()}} for t, bar in enumerate(legs) for leg in bar]
    got = [
        {"bar": f.bar, **{k: str(v) for k, v in f.to_json().items() if k not in ("bar", "ts_ms")}} for f in pack.fills
    ]
    assert got == expected
    assert [f.bar for f in pack.fills] == [3, 5, 8, 10, 13, 13, 16]
    assert result.final_equity == records[-1].equity
    assert str(result.final_equity) == str(records[-1].equity)
    assert result.total_return_pct == (records[-1].equity / CASH0 - 1) * 100
    # The receipt built from the portfolio's records is the single receipt.
    assert _receipt_sha256(_excursion_pack(), rebuilt, pack.trade_count, CASH0) == _receipt_sha256(
        _excursion_pack(), records, single.trade_count, CASH0
    )


def test_attempts_name_each_order_as_an_entry_a_signal_exit_or_a_stop() -> None:
    # The trade-excursions fixture: entry, signal exit; entry, stop two bars
    # later; entry stopped on its own candle (two attempts on bar 13); entry
    # still held at the last bar.
    _single, _records, result = _alone(CASH0)
    (pack,) = result.packs
    assert [(x.bar, x.intent, x.outcome) for x in pack.attempts] == [
        (3, "entry", "filled"),
        (5, "exit", "filled"),
        (8, "entry", "filled"),
        (10, "stop", "filled"),
        (13, "entry", "filled"),
        (13, "stop", "filled"),
        (16, "entry", "filled"),
    ]
    assert [x["intent"] for x in result.to_json()["packs"][0]["attempts"]] == [
        "entry",
        "exit",
        "entry",
        "stop",
        "entry",
        "stop",
        "entry",
    ]


def test_one_pack_alone_refuses_exactly_the_entries_the_single_backtest_misses() -> None:
    # 0.0000001 cannot buy one lot of anything priced above 10: the single
    # engine records zero-quantity buys at bars 3, 8, 13 and 16, which its
    # trade list reads as missed entries.
    cash = Decimal("0.0000001")
    single, records, result = _alone(cash)
    rebuilt = _single_records(result, _excursion_candles())
    assert _record_rows(rebuilt) == _record_rows(records)
    trades = round_trips(
        records,
        stop_prices=[t.stop_price for t in single.targets],
        starting_cash=cash,
        fee_bps=10,
        slippage_bps=20,
        slippage_mult=1.0,
    )
    assert trades is not None
    (pack,) = result.packs
    assert pack.fills == ()
    assert [(r.ts_ms, r.fill_price) for r in pack.refusals] == [(m.ts_ms, m.price) for m in trades.missed_entries]
    assert [(r.bar, r.fill_price) for r in pack.refusals] == [
        (3, Decimal(110) * BUY),
        (8, Decimal(130) * BUY),
        (13, Decimal(125) * BUY),
        (16, Decimal(120) * BUY),
    ]
    for refusal in pack.refusals:
        assert refusal.available_cash == refusal.wanted_notional == cash
        assert refusal.cost_minimum == LOT * refusal.fill_price * Decimal("1.001")
        assert refusal.wanted_notional < refusal.cost_minimum
    assert result.final_equity == cash
    assert _receipt_sha256(_excursion_pack(), rebuilt, pack.trade_count, cash) == _receipt_sha256(
        _excursion_pack(), records, single.trade_count, cash
    )


def _random_case(seed: int) -> tuple[dict, list[Candle], Decimal, int, int, Decimal]:
    rng = random.Random(seed)
    pack = _pack("random", rng.choice([1, 25, 50, 100]))
    pack["indicators"]["sma2"]["len"] = rng.choice([2, 3])
    pack["risk"]["stop"] = {"type": "pct", "pct": rng.choice([1, 2, 5, 10, 30])}
    price = Decimal(rng.choice(["0.5", "12", "100", "2500.25"]))
    candles = []
    for i in range(rng.randint(3, 60)):
        o = price
        c = (o * (1 + Decimal(rng.randint(-60, 60)) / 1000)).quantize(Decimal("0.0001"))
        hi = max(o, c) * (1 + Decimal(rng.randint(0, 40)) / 1000)
        lo = min(o, c) * (1 - Decimal(rng.randint(0, 80)) / 1000)
        candles.append(Candle(ts_ms=i * H, open=o, high=hi, low=lo, close=c, volume=Decimal(1)))
        price = (c * (1 + Decimal(rng.randint(-30, 30)) / 1000)).quantize(Decimal("0.0001"))
    cash = Decimal(rng.choice(["10000", "11033.022", "0.0000001", "0.05", "1"]))
    return pack, candles, cash, rng.choice([0, 10, 26]), rng.choice([0, 5, 20]), Decimal(rng.choice(["1.0", "1.5"]))


@pytest.mark.parametrize("seed", range(40))
def test_one_pack_alone_matches_the_single_backtest_on_seeded_series(seed: int) -> None:
    pack, candles, cash, fee_bps, slippage_bps, mult = _random_case(seed)
    single = Backtester(
        pack, candles, starting_cash=cash, fee_bps=fee_bps, slippage_bps=slippage_bps, slippage_mult=mult
    )
    records = single.run()
    result = PortfolioBacktester(
        [PortfolioPack(pack, "SUIUSD", candles)],
        starting_capital=cash,
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
        slippage_mult=mult,
    ).run()
    assert _record_rows(_single_records(result, candles)) == _record_rows(records)
    assert result.packs[0].trade_count == single.trade_count


# ---------------------------------------------------------------------------
# Refusals at construction
# ---------------------------------------------------------------------------


def _leg(pack_id: str = "pack-a", pair: str = "AAAUSD", candles=None, **pack_kw) -> PortfolioPack:
    return PortfolioPack(_pack(pack_id, 50, **pack_kw), pair, RETURN_A if candles is None else candles)


def _refused(packs, **kw) -> PortfolioRefused:
    kw.setdefault("starting_capital", Decimal(10000))
    with pytest.raises(PortfolioRefused) as caught:
        PortfolioBacktester(packs, **kw)
    return caught.value


def test_two_packs_on_one_pair_are_refused() -> None:
    refused = _refused([_leg("pack-a", "AAAUSD"), _leg("pack-b", "BBBUSD"), _leg("pack-c", "AAAUSD")])
    assert refused.code == "duplicate_pair"
    assert refused.detail == {"pair": "AAAUSD", "first_pair": "AAAUSD", "first_index": 0, "index": 2}
    # The same pack on two pairs is fine.
    PortfolioBacktester([_leg("pack-a", "AAAUSD"), _leg("pack-a", "BBBUSD")], starting_capital=Decimal(1))


@pytest.mark.parametrize("spelling", ["aaausd", "AAA/USD", "aaa-usd", " AAA-USD ", "Aaa/Usd"])
def test_two_spellings_of_one_pair_are_one_pair(spelling: str) -> None:
    # Compared as data.instruments.human_pair gives them, "/" dropped.
    refused = _refused([_leg("pack-a", "AAAUSD"), _leg("pack-b", spelling)])
    assert refused.code == "duplicate_pair"
    assert refused.detail == {"pair": spelling, "first_pair": "AAAUSD", "first_index": 0, "index": 1}


def test_pairs_that_only_look_alike_stay_distinct_and_keep_their_spelling() -> None:
    result = PortfolioBacktester(
        [_leg("pack-a", "AAA-USD"), _leg("pack-b", "AAA-USDT"), _leg("pack-c", "AAUSD")],
        starting_capital=Decimal(10000),
    ).run()
    assert [p.pair for p in result.packs] == ["AAA-USD", "AAA-USDT", "AAUSD"]
    assert [d["pair"] for d in result.to_json()["declared_order"]] == ["AAA-USD", "AAA-USDT", "AAUSD"]


def test_an_empty_pack_list_is_refused() -> None:
    assert _refused([]).code == "no_packs"
    assert _refused(iter(())).code == "no_packs"


@pytest.mark.parametrize(
    ("capital", "code"),
    [
        (Decimal(0), "capital_not_positive"),
        (Decimal("-0.01"), "capital_not_positive"),
        (Decimal("NaN"), "capital_not_positive"),
        (Decimal("Infinity"), "capital_not_positive"),
        (Decimal("1E21"), "numeric_out_of_range"),
        (10000.0, "capital_not_decimal"),
        (10000, "capital_not_decimal"),
        ("10000", "capital_not_decimal"),
    ],
)
def test_capital_must_be_a_positive_decimal(capital, code: str) -> None:
    assert _refused([_leg()], starting_capital=capital).code == code


def test_empty_series_are_refused() -> None:
    refused = _refused([_leg("pack-a", "AAAUSD"), _leg("pack-b", "BBBUSD", candles=[])])
    assert (refused.code, refused.detail) == ("empty_series", {"index": 1})


@pytest.mark.parametrize(
    ("candles", "detail"),
    [
        # Ends a bar early.
        (RETURN_B[:-1], {"index": 1, "bar_count": 6, "expected_bar_count": 7}),
        # Starts a bar late.
        (_series([("50",)] * 7, start=1), {"index": 1, "bar": 0, "ts_ms": H, "expected_ts_ms": 0}),
        # A gap of its own: bar 3 missing, one more bar at the end.
        (
            RETURN_B[:3] + _series([("50",)] * 4, start=4),
            {"index": 1, "bar": 3, "ts_ms": 4 * H, "expected_ts_ms": 3 * H},
        ),
    ],
)
def test_misaligned_series_are_refused_never_trimmed_or_filled(candles, detail: dict) -> None:
    refused = _refused([_leg("pack-a", "AAAUSD"), _leg("pack-b", "BBBUSD", candles=candles)])
    assert refused.code == "series_misaligned"
    assert refused.detail == detail


def test_a_gap_every_series_shares_is_aligned() -> None:
    gapped = [c for c in RETURN_A if c.ts_ms != 3 * H]
    other = [c for c in RETURN_B if c.ts_ms != 3 * H]
    result = PortfolioBacktester(
        [_leg("pack-a", "AAAUSD", candles=gapped), _leg("pack-b", "BBBUSD", candles=other)],
        starting_capital=Decimal(10000),
    ).run()
    assert [p.ts_ms for p in result.equity_curve] == [0, H, 2 * H, 4 * H, 5 * H, 6 * H]


def test_mixed_timeframes_are_refused() -> None:
    refused = _refused([_leg("pack-a", "AAAUSD"), _leg("pack-b", "BBBUSD", timeframe="4h")])
    assert (refused.code, refused.detail) == ("mixed_timeframes", {"timeframes": ["1h", "4h"]})


@pytest.mark.parametrize(
    "kw",
    [
        {"fee_bps": -1},
        {"fee_bps": 1.5},
        {"fee_bps": True},
        {"slippage_bps": -5},
        {"slippage_mult": 1.0},
        {"slippage_mult": Decimal(-1)},
        {"slippage_mult": Decimal("NaN")},
    ],
)
def test_costs_must_be_whole_basis_points_and_a_decimal_multiplier(kw: dict) -> None:
    assert _refused([_leg()], **kw).code == "costs_invalid"


def test_packs_the_engine_cannot_size_are_refused() -> None:
    def with_pct(pct):
        pack = _pack("pack-a", 50)
        pack["risk"]["max_account_pct"] = pct
        return PortfolioPack(pack, "AAAUSD", RETURN_A)

    # What the pack lint refuses: not a whole number, a bool, out of range.
    for pct in (0, 101, 50.5, 100.5, "50", True, None, float("nan"), float("inf")):
        assert _refused([with_pct(pct)]).code == "pack_invalid"
    assert _refused([PortfolioPack({"id": "x"}, "AAAUSD", RETURN_A)]).code == "pack_invalid"
    assert _refused([PortfolioPack(_pack("pack-a", 50), "", RETURN_A)]).code == "pack_invalid"
    assert _refused([PortfolioPack(_pack("pack-a", 50), "   ", RETURN_A)]).code == "pack_invalid"
    assert _refused([(_pack("pack-a", 50), "AAAUSD", RETURN_A)]).code == "pack_invalid"


def test_a_whole_number_float_max_account_pct_runs_as_the_single_engine_runs_it() -> None:
    # JSON Schema counts 25.0 as an integer, so the pack lint accepts it, and
    # the single engine reads it through int(). The portfolio does the same.
    whole_float = _pack("pack-a", 25)
    whole_float["risk"]["max_account_pct"] = 25.0
    assert lint_check(whole_float) == []
    records = Backtester(whole_float, RETURN_A, starting_cash=Decimal(10000)).run()
    result = PortfolioBacktester(
        [PortfolioPack(whole_float, "AAAUSD", RETURN_A)], starting_capital=Decimal(10000)
    ).run()
    assert _record_rows(_single_records(result, RETURN_A)) == _record_rows(records)
    # 25% of 10000 at 100: 25 units, exactly as max_account_pct 25 buys.
    assert [(f.bar, f.qty) for f in result.packs[0].fills] == [(3, Decimal(25)), (5, Decimal(25))]
    as_int = PortfolioBacktester(
        [PortfolioPack(_pack("pack-a", 25), "AAAUSD", RETURN_A)], starting_capital=Decimal(10000)
    ).run()
    assert result.equity_curve == as_int.equity_curve
    assert result.packs[0].fills == as_int.packs[0].fills
    assert result.packs[0].max_account_pct == 25
    assert result.to_json()["packs"][0]["max_account_pct"] == 25
    assert _floats(result.to_json()) == []


def test_series_with_float_or_non_positive_prices_are_refused() -> None:
    floaty = list(RETURN_B)
    floaty[2] = dataclasses.replace(floaty[2], open=55.0)
    zero = list(RETURN_B)
    zero[4] = dataclasses.replace(zero[4], low=Decimal(0))
    for candles, bar in ((floaty, 2), (zero, 4)):
        refused = _refused([_leg("pack-a", "AAAUSD"), _leg("pack-b", "BBBUSD", candles=candles)])
        assert (refused.code, refused.detail) == ("series_invalid", {"index": 1, "bar": bar})


def test_every_refusal_code_is_a_fixed_constant() -> None:
    codes = {
        "NO_PACKS": "no_packs",
        "PACK_INVALID": "pack_invalid",
        "CAPITAL_NOT_DECIMAL": "capital_not_decimal",
        "CAPITAL_NOT_POSITIVE": "capital_not_positive",
        "NUMERIC_OUT_OF_RANGE": "numeric_out_of_range",
        "COSTS_INVALID": "costs_invalid",
        "DUPLICATE_PAIR": "duplicate_pair",
        "MIXED_TIMEFRAMES": "mixed_timeframes",
        "EMPTY_SERIES": "empty_series",
        "SERIES_INVALID": "series_invalid",
        "SERIES_MISALIGNED": "series_misaligned",
        "INSUFFICIENT_CASH": "insufficient_cash",
    }
    assert {name: getattr(portfolio_module, name) for name in codes} == codes
    assert issubclass(PortfolioRefused, ValueError)


# ---------------------------------------------------------------------------
# Determinism and Decimal throughout
# ---------------------------------------------------------------------------

# This engine's result for the two-pack return scenario, as canonical JSON
# bytes, pinned when it was written: a later change to any figure, text or
# key of the result has to be a deliberate one.
PINNED_RETURN_RESULT_SHA256 = "b41a25009ec912fb2beded749c5928df27a848ef6eda2c649265cd1f497c8b21"


def test_the_same_inputs_give_byte_identical_output() -> None:
    first = _return_run()
    second = _return_run()
    assert _result_bytes(first) == _result_bytes(second)
    backtester = PortfolioBacktester(
        [
            PortfolioPack(_pack("pack-a", 100), "AAAUSD", UNFUNDED_A),
            PortfolioPack(_pack("pack-b", 100), "BBBUSD", UNFUNDED_B),
        ],
        starting_capital=UNFUNDED_CAPITAL,
        fee_bps=10,
    )
    # run() starts from the starting capital every time.
    assert _result_bytes(backtester.run()) == _result_bytes(backtester.run()) == _result_bytes(_unfunded("AB"))
    assert hashlib.sha256(_result_bytes(first)).hexdigest() == PINNED_RETURN_RESULT_SHA256


def _floats(value, path="$") -> list[str]:
    if isinstance(value, float):
        return [path]
    if isinstance(value, dict):
        return [p for k, v in value.items() for p in _floats(v, f"{path}.{k}")]
    if isinstance(value, list | tuple):
        return [p for i, v in enumerate(value) for p in _floats(v, f"{path}[{i}]")]
    return []


MONEY_FIELDS = {
    "price",
    "qty",
    "fee",
    "fill_price",
    "wanted_notional",
    "available_cash",
    "cost_minimum",
    "final_qty",
    "cash",
    "equity",
    "starting_capital",
    "slippage_mult",
    "final_cash",
    "final_equity",
    "total_return_pct",
}


def _money_values(obj) -> list[tuple[str, object]]:
    out = []
    if dataclasses.is_dataclass(obj):
        for f in dataclasses.fields(obj):
            value = getattr(obj, f.name)
            if f.name in MONEY_FIELDS:
                out.append((f.name, value))
            elif f.name == "positions":
                out.extend(("positions", q) for q in value)
            else:
                out.extend(_money_values(value))
    elif isinstance(obj, tuple):
        for item in obj:
            out.extend(_money_values(item))
    return out


@pytest.mark.parametrize("make", [_return_run, lambda: _unfunded("AB"), lambda: _same_bar("AB")])
def test_every_money_figure_is_decimal_and_no_float_reaches_the_output(make) -> None:
    with localcontext() as ctx:
        # Any comparison or arithmetic mixing float and Decimal now raises.
        ctx.traps[FloatOperation] = True
        result = make()
    values = _money_values(result)
    assert len(values) > 20
    assert [name for name, value in values if not isinstance(value, Decimal)] == []
    assert _floats(result.to_json()) == []
    # Decimal text survives JSON exactly.
    payload = json.loads(json.dumps(result.to_json()))
    assert Decimal(payload["final_equity"]) == result.final_equity
