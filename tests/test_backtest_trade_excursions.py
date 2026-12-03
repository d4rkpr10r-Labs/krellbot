"""The backtest trade list: round trips, stops, excursions and missed entries.

``krellbot.backtest.trades`` derives round trips from ``BarRecord``s. Each
trip names its entry and exit bar, the bars held, the entry and exit fill
prices, both fees, how it left (a stop or a signal), the stop the entry
signal planned (the trace's ``target.stop_price``) beside the realized stop
fill, and its excursions. A position still held at the last bar is an open
trade, never a round trip; a buy whose quantity rounds to zero is a missed
entry, never a trade. The analytics side-car (trades and risk metrics) is
served at ``GET /api/v1/jobs/{job_id}/analytics``; the 13-key receipt, the
research detail and the stored ``{legacy_receipt, trace}`` result stay
byte-identical.

Every scenario below is explicitly synthetic local data, never market data.
Expected values are worked out by hand from literal prices with Decimal
arithmetic that mirrors the engine's locked rules (buy at
``open * (1 + slip)``, sell at ``open * (1 - slip)``, a stop at
``min(stop, open) * (1 - slip)`` on the bar that triggers it, a fee of
``notional * fee_bps / 10000`` on every fill, entry quantity rounded down to
8 decimals). The code under test is never used to produce an expected value.
"""

from __future__ import annotations

import csv
import hashlib
import json
import statistics
import time
from dataclasses import asdict
from decimal import ROUND_DOWN, Decimal
from pathlib import Path

import pytest

from krellbot.api.jobs import canonical_receipt_bytes
from krellbot.application import research as research_module
from krellbot.application.research import ResearchRequest, ResearchService, fills_to_json
from krellbot.backtest.engine import Backtester
from krellbot.backtest.trades import round_trips
from krellbot.domain.trace import shared_decision_trace
from krellbot.pack.evaluate import run_series
from krellbot.pack.model import Candle
from tests.test_ns06_api import TEST_PORT, asgi_call
from tests.test_ns06_jobs import _bootstrap_session, _build_app, _get_job, _submit_job

H = 3_600_000
QTY = Decimal("0.00000001")
VOLUME = "100"
CASH0 = Decimal("11033.022")
FEE = Decimal("0.001")  # 10 bps
BUY = Decimal("1.002")  # 1 + 20 bps slippage
SELL = Decimal("0.998")  # 1 - 20 bps slippage

# sma2 crossover with a 10% stop. With sma2 = (close[t] + close[t-1]) / 2,
# the entry fires on bar t when close rises after a bar that did not rise;
# the exit fires when close falls after a bar that did not fall.
#
#   bar  2 entry signal, stop 110 * 0.9 = 99
#   bar  3 buys at 110 * 1.002 = 110.22; its low 105 holds the stop
#   bar  4 close 108 < 115 after a rise -> exit signal
#   bar  5 sells at 112 * 0.998 = 111.776 (its low 100 holds the stop 99)
#   bar  7 entry signal, stop 130 * 0.9 = 117
#   bar  8 buys at 130 * 1.002 = 130.26
#   bar 10 low 110 <= 117 -> stop sells at min(117, 136) * 0.998 = 116.766
#   bar 12 entry signal, stop 125 * 0.9 = 112.5
#   bar 13 buys at 125 * 1.002 = 125.25 and its low 110 breaches 112.5 on
#          the entry candle -> stop sells at min(112.5, 125) * 0.998 = 112.275
#   bar 15 entry signal, stop 120 * 0.9 = 108
#   bar 16 buys at 120 * 1.002 = 120.24, still held at the last bar (17)
#
# Bars 5, 10 and 13 carry highs and lows outside what the position saw
# before it left, so the excursion rule is visible in the expected values.
BARS = (
    (0, "100", "100", "100", "100"),
    (1, "100", "100", "100", "100"),
    (2, "100", "110", "100", "110"),
    (3, "110", "120", "105", "115"),
    (4, "115", "118", "104", "108"),
    (5, "112", "125", "100", "100"),
    (6, "100", "100", "100", "100"),
    (7, "100", "130", "100", "130"),
    (8, "130", "135", "125", "132"),
    (9, "132", "140", "128", "136"),
    (10, "136", "145", "110", "115"),
    (11, "115", "115", "115", "115"),
    (12, "115", "125", "115", "125"),
    (13, "125", "126", "110", "111"),
    (14, "111", "111", "111", "111"),
    (15, "111", "120", "111", "120"),
    (16, "120", "124", "116", "122"),
    (17, "122", "126", "119", "125"),
)

# Digests of main's outputs for this fixture, taken before the trade list
# existed (engine_version normalized so a version bump does not move them).
PINNED_RECEIPT_SHA256 = "ef1203019a2f59a743a1badce41c2a92c647f5d685ed36820172d36c203dfd66"
PINNED_FILLS_SHA256 = "cdee314c55bf3f03968614f9a07a633d8c272ccd279c56a41508456268e5590e"
PINNED_COSTS_SHA256 = "697c394f86aeeae51c471f556d97f92951e4c853fce46d1de4e1538d70e666c3"
PINNED_DETAIL_SHA256 = "a9e97b092532ae21f8fe9130b474f49ae9af0c5dc9eff5961e42f99dba52bdad"
PINNED_RECORDS_SHA256 = "25b66f3953daefa8138a151ff2d6e73c95bdaeb663115a5fb04af0084f5059ac"

RECEIPT_KEYS = {
    "engine_version",
    "pack_sha256",
    "data_manifest_sha256",
    "venue",
    "pair",
    "tf",
    "from",
    "to",
    "fee_bps",
    "slippage_bps",
    "slippage_mult",
    "metrics",
    "equity_curve",
}
METRIC_KEYS = {
    "total_return_pct",
    "cagr_pct",
    "max_drawdown_pct",
    "return_to_dd",
    "per_year",
    "trade_count",
    "exposure_pct",
    "buy_and_hold",
}
DETAIL_KEYS = {"schema_version", "venue", "pair", "tf", "bar_count", "trade_count", "trace", "data_source"}


def _pack() -> dict:
    return {
        "schema_version": 1,
        "id": "synthetic-trade-excursions",
        "version": "1.0.0",
        "label": "Synthetic trade excursions",
        "author": "krellbot tests",
        "origin": "Synthetic regression data for the backtest trade list; not market data.",
        "timeframe": "1h",
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "entry": ["close", "crosses_above", "sma2"],
        "exit": ["close", "crosses_below", "sma2"],
        "risk": {"max_account_pct": 100, "stop": {"type": "pct", "pct": 10}},
        "markets": [{"venue": "kraken", "pair": "SUIUSD"}],
    }


def _candles(bars=BARS) -> list[Candle]:
    return [
        Candle(
            ts_ms=i * H,
            open=Decimal(o),
            high=Decimal(h),
            low=Decimal(low),
            close=Decimal(c),
            volume=Decimal(VOLUME),
        )
        for i, o, h, low, c in bars
    ]


def _backtest(starting_cash: Decimal = CASH0):
    bt = Backtester(_pack(), _candles(), starting_cash=starting_cash, fee_bps=10, slippage_bps=20)
    records = bt.run()
    trades = round_trips(
        records,
        stop_prices=[target.stop_price for target in bt.targets],
        starting_cash=starting_cash,
        fee_bps=10,
        slippage_bps=20,
        slippage_mult=1.0,
    )
    return bt, records, trades


def _write_inputs(directory: Path) -> tuple[Path, Path]:
    pack_path = directory / "synthetic-trade-pack.json"
    pack_path.write_text(json.dumps(_pack()), encoding="utf-8")
    csv_path = directory / "synthetic-trade-candles.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["ts_ms", "open", "high", "low", "close", "volume"])
        for i, o, h, low, c in BARS:
            writer.writerow([i * H, o, h, low, c, VOLUME])
    return pack_path, csv_path


def _request(directory: Path) -> ResearchRequest:
    pack_path, csv_path = _write_inputs(directory)
    return ResearchRequest(
        pack_path=pack_path,
        dataset_csv=csv_path,
        venue="kraken",
        starting_cash=CASH0,
        fee_bps=10,
        slippage_bps=20,
    )


def _digest(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


# ---------------------------------------------------------------------------
# Hand-worked ledger for the fixture (10 bps fee, 20 bps slippage)
# ---------------------------------------------------------------------------

# Trade A, a signal exit. 11033.022 / (110.22 * 1.001) = 11033.022 / 110.33022 = 100 exactly.
A_QTY = Decimal(100)
A_ENTRY = Decimal(110) * BUY  # 110.22
A_ENTRY_FEE = A_QTY * A_ENTRY * FEE  # 11022 * 0.001 = 11.022
A_EXIT = Decimal(112) * SELL  # 111.776
A_EXIT_FEE = A_QTY * A_EXIT * FEE  # 11177.6 * 0.001 = 11.1776
A_NET = A_QTY * A_EXIT - A_EXIT_FEE - A_QTY * A_ENTRY - A_ENTRY_FEE  # 11177.6 - 11.1776 - 11022 - 11.022
CASH_AFTER_A = CASH0 - A_QTY * A_ENTRY - A_ENTRY_FEE + A_QTY * A_EXIT - A_EXIT_FEE

# Trade B, a stop exit two bars after the entry bar.
B_ENTRY = Decimal(130) * BUY  # 130.26
B_QTY = (CASH_AFTER_A / (B_ENTRY * (1 + FEE))).quantize(QTY, rounding=ROUND_DOWN)
B_ENTRY_FEE = B_QTY * B_ENTRY * FEE
B_STOP = Decimal(130) * Decimal("0.9")  # 117
B_EXIT = min(B_STOP, Decimal(136)) * SELL  # 117 * 0.998 = 116.766
B_EXIT_FEE = B_QTY * B_EXIT * FEE
B_NET = B_QTY * B_EXIT - B_EXIT_FEE - B_QTY * B_ENTRY - B_ENTRY_FEE
CASH_AFTER_B = CASH_AFTER_A - B_QTY * B_ENTRY - B_ENTRY_FEE + B_QTY * B_EXIT - B_EXIT_FEE

# Trade C, stopped on its own entry candle.
C_ENTRY = Decimal(125) * BUY  # 125.25
C_QTY = (CASH_AFTER_B / (C_ENTRY * (1 + FEE))).quantize(QTY, rounding=ROUND_DOWN)
C_ENTRY_FEE = C_QTY * C_ENTRY * FEE
C_STOP = Decimal(125) * Decimal("0.9")  # 112.5
C_EXIT = min(C_STOP, Decimal(125)) * SELL  # 112.5 * 0.998 = 112.275
C_EXIT_FEE = C_QTY * C_EXIT * FEE
C_NET = C_QTY * C_EXIT - C_EXIT_FEE - C_QTY * C_ENTRY - C_ENTRY_FEE
CASH_AFTER_C = CASH_AFTER_B - C_QTY * C_ENTRY - C_ENTRY_FEE + C_QTY * C_EXIT - C_EXIT_FEE

# The open position at the end of the window.
OPEN_ENTRY = Decimal(120) * BUY  # 120.24
OPEN_QTY = (CASH_AFTER_C / (OPEN_ENTRY * (1 + FEE))).quantize(QTY, rounding=ROUND_DOWN)
OPEN_ENTRY_FEE = OPEN_QTY * OPEN_ENTRY * FEE


def _pct(price: Decimal, entry: Decimal) -> Decimal:
    """Percent change of ``price`` from ``entry``: (price / entry - 1) * 100."""
    return (price / entry - 1) * 100


def test_the_hand_worked_ledger_matches_its_literal_arithmetic() -> None:
    # The derivations above, spelled out once as literals.
    assert A_ENTRY == Decimal("110.22") and A_EXIT == Decimal("111.776")
    assert A_ENTRY_FEE == Decimal("11.022") and A_EXIT_FEE == Decimal("11.1776")
    assert A_NET == Decimal("133.4004")
    assert CASH_AFTER_A == Decimal("11166.4224")
    # 11166.4224 / (130.26 * 1.001) = 11166.4224 / 130.39026 = 85.63847023... (floored to 8 places)
    assert B_QTY == Decimal("85.63847023")
    # 85.63847023 * 130.26 = 11155.2671321598; fee 11.1552671321598
    assert B_ENTRY_FEE == Decimal("11.1552671321598")
    # 85.63847023 * 116.766 = 9999.66161487618; fee 9.99966161487618
    assert B_EXIT_FEE == Decimal("9.99966161487618")
    # 9999.66161487618 - 9.99966161487618 - 11155.2671321598 - 11.1552671321598
    assert B_NET == Decimal("-1176.76044603065598")
    # 9989.66195396934402 / (125.25 * 1.001) = 79.67810196... (floored)
    assert CASH_AFTER_B == Decimal("9989.66195396934402")
    assert C_QTY == Decimal("79.67810196")
    # 79.67810196 * 125.25 = 9979.68227049; 79.67810196 * 112.275 = 8945.858897559
    assert C_ENTRY_FEE == Decimal("9.97968227049")
    assert C_EXIT_FEE == Decimal("8.945858897559")
    assert C_NET == Decimal("-1052.748914099049")
    assert OPEN_QTY == Decimal("74.25137271")
    assert OPEN_ENTRY_FEE == Decimal("8.9279850546504")


# ---------------------------------------------------------------------------
# Round trips
# ---------------------------------------------------------------------------


def test_round_trips_name_entry_exit_bars_prices_fees_and_how_they_left() -> None:
    bt, _records, trades = _backtest()
    assert trades is not None
    rows = [
        (
            t.entry_ts_ms,
            t.exit_ts_ms,
            t.bars_held,
            t.qty,
            t.entry_price,
            t.exit_price,
            t.entry_fee,
            t.exit_fee,
            t.exit_kind,
        )
        for t in trades.trips
    ]
    assert rows == [
        # Entered at bar 3's open, left at bar 5's open: held through the closes of bars 3 and 4.
        (3 * H, 5 * H, 2, A_QTY, A_ENTRY, A_EXIT, A_ENTRY_FEE, A_EXIT_FEE, "signal"),
        # Entered at bar 8's open, stopped inside bar 10: held through the closes of bars 8 and 9.
        (8 * H, 10 * H, 2, B_QTY, B_ENTRY, B_EXIT, B_ENTRY_FEE, B_EXIT_FEE, "stop"),
        # Entered and stopped inside bar 13: held through no close.
        (13 * H, 13 * H, 0, C_QTY, C_ENTRY, C_EXIT, C_ENTRY_FEE, C_EXIT_FEE, "stop"),
    ]
    a, b, c = trades.trips
    assert [t.fees for t in trades.trips] == [
        A_ENTRY_FEE + A_EXIT_FEE,  # 22.1996
        B_ENTRY_FEE + B_EXIT_FEE,
        C_ENTRY_FEE + C_EXIT_FEE,
    ]
    assert a.fees == Decimal("22.1996")
    assert [t.net_pnl for t in trades.trips] == [A_NET, B_NET, C_NET]
    # Return on what the entry spent, fee included: net / (qty * entry + entry fee) * 100.
    assert a.return_pct == A_NET / (A_QTY * A_ENTRY + A_ENTRY_FEE) * 100
    assert a.return_pct == Decimal("133.4004") / Decimal("11033.022") * 100
    assert b.return_pct == B_NET / (B_QTY * B_ENTRY + B_ENTRY_FEE) * 100
    assert c.return_pct == C_NET / (C_QTY * C_ENTRY + C_ENTRY_FEE) * 100
    # The trade list agrees with the engine's own round-trip count.
    assert len(trades.trips) == bt.trade_count == 3


def test_planned_stop_is_the_entry_signal_target_stop_beside_the_realized_stop_fill() -> None:
    _bt, _records, trades = _backtest()
    a, b, c = trades.trips
    # The entry signal fires on the bar before the entry bar; its target names the stop.
    assert (a.planned_stop, b.planned_stop, c.planned_stop) == (Decimal(99), B_STOP, C_STOP)
    assert trades.open_trade is not None
    assert trades.open_trade.planned_stop == Decimal(120) * Decimal("0.9")  # 108
    # The same stops the decision trace shows on each signal bar.
    trace = shared_decision_trace(_pack(), _candles())
    signal_bars = [2, 7, 12, 15]
    assert [trace[i]["target"]["reason"] for i in signal_bars] == ["entry"] * 4
    assert [trace[i]["target"]["stop_price"] for i in signal_bars] == [99.0, 117.0, 112.5, 108.0]
    # A stop exit fills at min(stop, open) less slippage on the bar that triggers it.
    assert a.stop_fill is None
    assert b.stop_fill == B_EXIT == Decimal("116.766")
    assert c.stop_fill == C_EXIT == Decimal("112.275")


def test_entry_candle_stop_rebuilds_the_entry_leg_from_the_open_the_stop_qty_and_the_fee() -> None:
    _bt, records, trades = _backtest()
    # The bar's single fill slot keeps only the terminal stop.
    slot = records[13].fill
    assert slot is not None and slot["side"] == "sell" and slot["is_stop"] is True
    assert slot["qty"] == C_QTY
    # The trip rebuilds the entry leg: open 125 * 1.002, the stop's qty, fee on that cost.
    c = trades.trips[2]
    assert c.entry_ts_ms == c.exit_ts_ms == 13 * H
    assert c.entry_price == Decimal("125.25")
    assert c.qty == slot["qty"]
    assert c.entry_fee == C_QTY * Decimal("125.25") * Decimal(10) / Decimal(10000)


def test_excursions_use_held_bar_ranges_and_only_pre_exit_prices_on_the_exit_bar() -> None:
    """Inclusion rule: every bar from the entry bar to the bar before the exit
    bar contributes its high and low (the entry fills at the entry bar's open,
    so that whole bar follows it). The exit bar contributes only prices known
    to come before the exit: its open, and for a stop the stop's base price
    min(stop, open). An open trade's bars all count, through the last bar.
    """
    _bt, _records, trades = _backtest()
    a, b, c = trades.trips
    # A: bars 3 (h 120, l 105) and 4 (h 118, l 104), then bar 5's open 112.
    #    Bar 5's high 125 and low 100 came after the exit at its open.
    assert (a.mae_price, a.mfe_price) == (Decimal(104), Decimal(120))
    # B: bars 8 (h 135, l 125) and 9 (h 140, l 128), then bar 10's open 136 and stop base 117.
    #    Bar 10's high 145 and low 110 are not known to come before the stop.
    assert (b.mae_price, b.mfe_price) == (Decimal(117), Decimal(140))
    # C: entered and stopped inside bar 13: its open 125 and stop base 112.5 only (not its high 126).
    assert (c.mae_price, c.mfe_price) == (Decimal("112.5"), Decimal(125))
    # Open: bars 16 (h 124, l 116) and 17 (h 126, l 119).
    open_trade = trades.open_trade
    assert (open_trade.mae_price, open_trade.mfe_price) == (Decimal(116), Decimal(126))

    # Percent from the entry fill price, signed: (price / entry - 1) * 100.
    assert a.mae_pct == _pct(Decimal(104), A_ENTRY)  # (104 / 110.22 - 1) * 100 < 0
    assert a.mfe_pct == _pct(Decimal(120), A_ENTRY)  # (120 / 110.22 - 1) * 100 > 0
    assert b.mae_pct == _pct(Decimal(117), B_ENTRY)
    assert b.mfe_pct == _pct(Decimal(140), B_ENTRY)
    assert c.mae_pct == _pct(Decimal("112.5"), C_ENTRY)
    # C never traded above its entry fill: the open 125 is below 125.25.
    assert c.mfe_pct == _pct(Decimal(125), C_ENTRY) < 0
    assert open_trade.mae_pct == _pct(Decimal(116), OPEN_ENTRY)
    assert open_trade.mfe_pct == _pct(Decimal(126), OPEN_ENTRY)


def test_a_position_still_held_at_the_last_bar_is_an_open_trade_not_a_round_trip() -> None:
    _bt, _records, trades = _backtest()
    open_trade = trades.open_trade
    assert open_trade is not None
    assert open_trade.entry_ts_ms == 16 * H
    # Held through the closes of bars 16 and 17.
    assert open_trade.bars_held == 2
    assert open_trade.qty == OPEN_QTY
    assert open_trade.entry_price == OPEN_ENTRY == Decimal("120.24")
    assert open_trade.entry_fee == OPEN_ENTRY_FEE
    assert all(t.entry_ts_ms != 16 * H for t in trades.trips)
    assert trades.missed_entries == ()


def test_quantity_zero_buys_are_missed_entries_not_trades() -> None:
    # 0.0000001 cannot buy 0.00000001 of anything priced above 10, so every
    # entry the signals ask for (bars 3, 8, 13 and 16) buys nothing.
    cash = Decimal("0.0000001")
    _bt, records, trades = _backtest(starting_cash=cash)
    assert [r.t for r in records if r.fill is not None and r.fill["qty"] == 0] == [3, 8, 13, 16]
    assert trades is not None
    assert trades.trips == ()
    assert trades.open_trade is None
    # Each names the bar it would have filled on and the price it would have paid.
    assert [(m.ts_ms, m.price) for m in trades.missed_entries] == [
        (3 * H, Decimal(110) * BUY),
        (8 * H, Decimal(130) * BUY),
        (13 * H, Decimal(125) * BUY),
        (16 * H, Decimal(120) * BUY),
    ]


def test_round_trips_refuse_stop_prices_that_do_not_belong_to_the_records() -> None:
    bt = Backtester(_pack(), _candles(), starting_cash=CASH0, fee_bps=10, slippage_bps=20)
    records = bt.run()
    stops = [target.stop_price for target in bt.targets]
    kwargs = {"starting_cash": CASH0, "fee_bps": 10, "slippage_bps": 20, "slippage_mult": 1.0}
    # One stop per bar, or nothing is derived.
    with pytest.raises(ValueError):
        round_trips(records, stop_prices=stops[:-1], **kwargs)
    # A stop fill that its planned stop cannot explain is never reported.
    wrong = list(stops)
    wrong[7] = Decimal(118)
    assert round_trips(records, stop_prices=wrong, **kwargs) is None
    # Costs other than the run's do not reconcile with its ledger either.
    assert round_trips(records, stop_prices=stops, **{**kwargs, "fee_bps": 11}) is None


def test_backtester_exposes_the_targets_it_ran_without_changing_its_records() -> None:
    bt = Backtester(_pack(), _candles(), starting_cash=CASH0, fee_bps=10, slippage_bps=20)
    assert bt.targets == ()
    records = bt.run()
    assert bt.targets == tuple(run_series(_pack(), _candles()))
    assert isinstance(bt.targets, tuple)
    rows = [
        {k: (str(v) if isinstance(v, Decimal) else v) for k, v in asdict(r).items() if k != "fill"} for r in records
    ]
    for row, record in zip(rows, records, strict=True):
        row["fill"] = None if record.fill is None else {k: str(v) for k, v in record.fill.items()}
    assert _digest(rows) == PINNED_RECORDS_SHA256


# ---------------------------------------------------------------------------
# Research analytics: determinism and shapes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("with_analytics", [False, True])
def test_trade_list_leaves_receipt_fills_costs_and_detail_byte_identical(tmp_path: Path, with_analytics: bool) -> None:
    result = ResearchService(home=tmp_path).run(_request(tmp_path), with_analytics=with_analytics)
    assert result.ok is True, result.refusal
    receipt = dict(result.legacy_receipt)
    receipt["engine_version"] = "pinned"
    assert hashlib.sha256(canonical_receipt_bytes(receipt)).hexdigest() == PINNED_RECEIPT_SHA256
    assert _digest(fills_to_json(result.fills)) == PINNED_FILLS_SHA256
    assert _digest(result.costs) == PINNED_COSTS_SHA256
    assert _digest(result.detail) == PINNED_DETAIL_SHA256
    assert set(result.legacy_receipt) == RECEIPT_KEYS
    assert set(result.legacy_receipt["metrics"]) == METRIC_KEYS
    assert set(result.detail) == DETAIL_KEYS
    # The analytics stand beside the receipt, never inside it or the detail,
    # and only a caller that asks for them gets them.
    assert isinstance(result.analytics, dict) is with_analytics
    for key in ("trades", "risk", "analytics", "sharpe", "sortino", "win_rate_pct"):
        assert key not in result.legacy_receipt
        assert key not in result.legacy_receipt["metrics"]
        assert key not in result.detail


def _count_analytics(monkeypatch) -> list[int]:
    built: list[int] = []
    real = research_module.research_analytics

    def counting(records, **kwargs):
        built.append(kwargs["fee_bps"])
        return real(records, **kwargs)

    monkeypatch.setattr(research_module, "research_analytics", counting)
    return built


def test_only_the_job_paths_nominal_run_builds_analytics(tmp_path: Path, monkeypatch) -> None:
    built = _count_analytics(monkeypatch)
    request = _request(tmp_path)
    # A service as the CLI and the agent tools build it builds none, with or
    # without the cost reruns.
    plain_service = ResearchService(home=tmp_path)
    assert plain_service.run(request).analytics is None
    assert plain_service.run_with_cost_reruns(request).analytics is None
    assert built == []

    nominal = plain_service.run(request, with_analytics=True)
    assert built == [10]

    built.clear()
    # The job runner's service: the zero-cost and 2x reruns need only their
    # return, so only the nominal run builds the trade list.
    full = ResearchService(home=tmp_path, analytics=True).run_with_cost_reruns(request)
    assert built == [10]
    assert full.analytics == nominal.analytics
    assert Decimal(full.analytics["trades"][0]["net_pnl"]) == A_NET


def test_cli_and_agent_backtests_build_no_analytics(home: Path, monkeypatch, capsys) -> None:
    from krellbot import cli
    from tests.test_agent_research_tools import CURSOR, _core

    built = _count_analytics(monkeypatch)
    pack_path, csv_path = _write_inputs(home)
    argv = ["krellbot", "backtest", str(pack_path), "--venue", "kraken", "--data", str(csv_path), "--json"]
    assert cli.main(argv) == 0
    assert json.loads(capsys.readouterr().out)["metrics"]["trade_count"] == 3
    # The agent tools read packs and datasets from inside the home only.
    (home / "packs").mkdir(exist_ok=True)
    (home / "cache").mkdir(exist_ok=True)
    agent_pack = pack_path.replace(home / "packs" / pack_path.name)
    agent_csv = csv_path.replace(home / "cache" / "kraken__SUIUSD__1h.csv")
    tool = _core(home).call(CURSOR, "backtest", {"pack_path": str(agent_pack), "dataset_csv": str(agent_csv)})
    assert tool["ok"] is True, tool
    assert built == []


def test_a_stand_in_backtester_without_targets_gets_no_analytics_and_its_run_stands(
    tmp_path: Path, monkeypatch
) -> None:
    # The shape of the holdout tests' recording spies
    # (tests/test_int04_research_holdout.py, tests/test_int05_job_holdout.py):
    # not the engine's class, only ``run`` and ``trade_count``, no ``targets``.
    class _Spy:
        def __init__(self, pack, candles, *, starting_cash, fee_bps, slippage_bps, slippage_mult):
            self._inner = Backtester(
                pack,
                candles,
                starting_cash=starting_cash,
                fee_bps=fee_bps,
                slippage_bps=slippage_bps,
                slippage_mult=slippage_mult,
            )
            self.trade_count = 0

        def run(self):
            records = self._inner.run()
            self.trade_count = self._inner.trade_count
            return records

    monkeypatch.setattr(research_module, "Backtester", _Spy)
    result = ResearchService(home=tmp_path, analytics=True).run_with_cost_reruns(_request(tmp_path))
    assert result.ok is True, result.refusal
    # No planned stops to name: no trade list, never a guessed one.
    assert result.analytics is None
    receipt = dict(result.legacy_receipt)
    receipt["engine_version"] = "pinned"
    assert hashlib.sha256(canonical_receipt_bytes(receipt)).hexdigest() == PINNED_RECEIPT_SHA256


def test_an_engine_backtester_whose_targets_do_not_match_its_records_fails_loudly(tmp_path: Path, monkeypatch) -> None:
    # A real engine bug (targets missing or short) must not read as
    # "Trades and risk unavailable": it raises, and a job running it fails.
    class _ShortTargets(Backtester):
        @property
        def targets(self):
            return super().targets[:-1]

    monkeypatch.setattr(research_module, "Backtester", _ShortTargets)
    with pytest.raises(ValueError, match="stop_prices"):
        ResearchService(home=tmp_path, analytics=True).run_with_cost_reruns(_request(tmp_path))
    # A caller that asks for no analytics never reads the targets.
    assert ResearchService(home=tmp_path).run_with_cost_reruns(_request(tmp_path)).ok is True


# Two round trips where the first one's sell and the second one's buy fill on
# two bars that carry the same timestamp (5H). The CSV parser and the gap
# check keep repeated timestamps.
#   bar 2 entry signal (stop 99); bar 3 buys at 110 * 1.002 = 110.22
#   bar 4 exit signal; bar 5 sells at 112 * 0.998 = 111.776, and its close
#         110 > 108 after a fall is a new entry signal (stop 99)
#   bar 6 (also stamped 5H) buys at 110 * 1.002 = 110.22
#   bar 7 exit signal; bar 8 sells at 106 * 0.998 = 105.788
REPEATED_TS_BARS = (
    (0, "100", "100", "100", "100"),
    (1, "100", "100", "100", "100"),
    (2, "100", "110", "100", "110"),
    (3, "110", "120", "105", "115"),
    (4, "115", "118", "104", "108"),
    (5, "112", "125", "100", "110"),
    (5, "110", "115", "105", "112"),
    (6, "112", "113", "104", "105"),
    (7, "106", "106", "106", "106"),
)


def test_costs_and_the_trade_list_count_the_same_fills_when_a_bar_timestamp_repeats(tmp_path: Path) -> None:
    pack_path = tmp_path / "pack.json"
    pack_path.write_text(json.dumps(_pack()), encoding="utf-8")
    csv_path = tmp_path / "repeated-ts.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["ts_ms", "open", "high", "low", "close", "volume"])
        for hour, o, h, low, c in REPEATED_TS_BARS:
            writer.writerow([hour * H, o, h, low, c, VOLUME])
    request = ResearchRequest(
        pack_path=pack_path,
        dataset_csv=csv_path,
        venue="kraken",
        starting_cash=CASH0,
        fee_bps=10,
        slippage_bps=20,
    )
    result = ResearchService(home=tmp_path, analytics=True).run_with_cost_reruns(request)
    assert result.ok is True, result.refusal
    trips = result.analytics["trades"]
    assert [(t["entry_ts_ms"], t["exit_ts_ms"], t["exit_kind"]) for t in trips] == [
        (3 * H, 5 * H, "signal"),
        (5 * H, 7 * H, "signal"),
    ]
    assert result.analytics["open_trade"] is None
    # Four fills, read per bar, in both places: the Costs panel's fee total
    # is the trade table's fees summed.
    assert result.costs["fill_count"] == 4
    assert Decimal(result.costs["total_fees"]) == sum((Decimal(t["fees"]) for t in trips), Decimal(0))
    # By hand: 100 @ 110.22 in, @ 111.776 out (fees 11.022 + 11.1776), then
    # q2 = floor(11166.4224 / (110.22 * 1.001), 8) @ 110.22 in, @ 105.788 out.
    q2 = (Decimal("11166.4224") / (Decimal("110.22") * (1 + FEE))).quantize(QTY, rounding=ROUND_DOWN)
    fees = Decimal("11.022") + Decimal("11.1776") + q2 * Decimal("110.22") * FEE + q2 * Decimal("105.788") * FEE
    assert Decimal(result.costs["total_fees"]) == fees


def test_research_analytics_serialize_the_trade_list_as_exact_decimal_text(tmp_path: Path) -> None:
    result = ResearchService(home=tmp_path).run(_request(tmp_path), with_analytics=True)
    analytics = result.analytics
    assert analytics["schema_version"] == "1"
    assert analytics["basis"] == "backtest"
    assert analytics["tf"] == "1h"
    assert analytics["bar_count"] == len(BARS)
    trips = analytics["trades"]
    assert [t["exit_kind"] for t in trips] == ["signal", "stop", "stop"]
    first = trips[0]
    assert set(first) == {
        "entry_ts_ms",
        "exit_ts_ms",
        "bars_held",
        "qty",
        "entry_price",
        "exit_price",
        "entry_fee",
        "exit_fee",
        "fees",
        "exit_kind",
        "planned_stop",
        "stop_fill",
        "net_pnl",
        "return_pct",
        "mae_price",
        "mae_pct",
        "mfe_price",
        "mfe_pct",
    }
    assert (first["entry_ts_ms"], first["exit_ts_ms"], first["bars_held"]) == (3 * H, 5 * H, 2)
    assert Decimal(first["entry_price"]) == A_ENTRY
    assert Decimal(first["exit_price"]) == A_EXIT
    assert Decimal(first["fees"]) == Decimal("22.1996")
    assert Decimal(first["net_pnl"]) == A_NET
    assert Decimal(first["planned_stop"]) == Decimal(99)
    assert first["stop_fill"] is None
    assert Decimal(trips[1]["stop_fill"]) == B_EXIT
    assert Decimal(trips[1]["net_pnl"]) == B_NET
    assert Decimal(trips[2]["net_pnl"]) == C_NET
    open_trade = analytics["open_trade"]
    assert open_trade["entry_ts_ms"] == 16 * H
    assert open_trade["bars_held"] == 2
    assert Decimal(open_trade["qty"]) == OPEN_QTY
    assert analytics["missed_entries"] == []
    # The Costs panel's total is the round trips' fees plus the open entry fee:
    # the same seven fills.
    assert result.costs["fill_count"] == 2 * len(trips) + 1
    assert Decimal(result.costs["total_fees"]) == sum(
        (Decimal(t["fees"]) for t in trips), Decimal(open_trade["entry_fee"])
    )
    # Plain decimal text, never exponent notation the browser cannot read.
    for trip in trips:
        for key, value in trip.items():
            if isinstance(value, str) and key != "exit_kind":
                assert "E" not in value and "e" not in value, (key, value)


def test_trade_statistics_derive_from_the_trade_list_itself(tmp_path: Path) -> None:
    result = ResearchService(home=tmp_path).run(_request(tmp_path), with_analytics=True)
    risk = result.analytics["risk"]
    # One winner (A) and two losers (B, C); the open position is not a trade.
    assert risk["trade_count"] == 3
    assert (risk["wins"], risk["losses"]) == (1, 2)
    # Win rate: winners / round trips * 100 = 1 / 3 * 100.
    assert Decimal(risk["win_rate_pct"]) == Decimal(1) / Decimal(3) * 100
    # Profit factor: gross profit / gross loss = 133.4004 / (1176.76044603065598 + 1052.748914099049).
    assert Decimal(risk["profit_factor"]) == A_NET / (-B_NET - C_NET)
    assert Decimal(risk["profit_factor"]).quantize(Decimal("0.000000000001")) == Decimal("0.059833971718")
    # Expectancy: mean net profit per round trip, after fees.
    assert Decimal(risk["expectancy"]) == (A_NET + B_NET + C_NET) / 3
    assert Decimal(risk["expectancy"]) == Decimal("-698.70298670990166")
    # The same numbers from the served trade list.
    nets = [Decimal(t["net_pnl"]) for t in result.analytics["trades"]]
    assert Decimal(risk["expectancy"]) == sum(nets, Decimal(0)) / len(nets)


def test_return_risk_on_a_backtest_matches_an_independent_float_computation(tmp_path: Path) -> None:
    result = ResearchService(home=tmp_path).run(_request(tmp_path), with_analytics=True)
    risk = result.analytics["risk"]
    bt = Backtester(_pack(), _candles(), starting_cash=CASH0, fee_bps=10, slippage_bps=20)
    equity = [float(r.equity) for r in bt.run()]
    returns = [equity[i] / equity[i - 1] - 1 for i in range(1, len(equity))]
    per_year = 365.25 * 24  # 1h bars, around the clock
    mean = statistics.fmean(returns)
    stdev = statistics.stdev(returns)
    downside = (sum(min(r, 0.0) ** 2 for r in returns) / len(returns)) ** 0.5
    assert risk["return_count"] == len(BARS) - 1
    assert Decimal(risk["bars_per_year"]) == Decimal(8766)
    assert float(risk["volatility_pct"]) == pytest.approx(stdev * per_year**0.5 * 100, rel=1e-9)
    assert float(risk["sharpe"]) == pytest.approx(mean / stdev * per_year**0.5, rel=1e-9)
    assert float(risk["sortino"]) == pytest.approx(mean / downside * per_year**0.5, rel=1e-9)


# ---------------------------------------------------------------------------
# Side-car and route
# ---------------------------------------------------------------------------


def _read_headers(csrf: str, session: str) -> list[tuple[str, str]]:
    return [
        ("Host", f"127.0.0.1:{TEST_PORT}"),
        ("Origin", f"http://127.0.0.1:{TEST_PORT}"),
        ("X-Krellbot-CSRF", csrf),
        ("Cookie", f"krellbot_session={session}"),
    ]


def _get(app, path: str, headers: list[tuple[str, str]]):
    status, _hdrs, body, _cookies = asgi_call(app, method="GET", path=path, headers=headers)
    return status, (json.loads(body) if body else None)


def _wait_terminal(app, csrf, session, job_id, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    snap: dict | None = None
    while time.monotonic() < deadline:
        _s, snap = _get_job(app, csrf, session, job_id)
        if snap["state"] in {"succeeded", "failed", "cancelled"}:
            return snap
        time.sleep(0.01)
    raise AssertionError(f"job {job_id} never finished: {snap}")


def test_analytics_route_serves_the_side_car_naming_the_run_id_and_keeps_the_stored_result(home: Path) -> None:
    pack_path, csv_path = _write_inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    status, job = _submit_job(
        app,
        csrf,
        session,
        {
            "kind": "research.backtest",
            "correlation_id": "analytics",
            "pack_path": str(pack_path),
            "dataset_csv": str(csv_path),
            "venue": "kraken",
            "starting_cash": "11033.022",
            "fee_bps": 10,
            "slippage_bps": 20,
        },
    )
    assert status == 200, job
    job_id = job["id"]
    final = _wait_terminal(app, csrf, session, job_id)
    assert final["state"] == "succeeded", final
    headers = _read_headers(csrf, session)

    status, body = _get(app, f"/api/v1/jobs/{job_id}/analytics", headers)
    assert status == 200, body
    assert body["job_id"] == job_id
    assert body["basis"] == "backtest"
    assert [t["exit_kind"] for t in body["trades"]] == ["signal", "stop", "stop"]
    assert Decimal(body["trades"][0]["net_pnl"]) == A_NET
    assert body["risk"]["trade_count"] == 3

    # The side-car names the M29.1 run id and the receipt it describes.
    status, run = _get(app, f"/api/v1/jobs/{job_id}/run", headers)
    assert status == 200, run
    assert isinstance(body["run_id"], str) and len(body["run_id"]) == 64
    assert body["run_id"] == run["run"]["run_id"]
    status, stored = _get(app, f"/api/v1/jobs/{job_id}/result", headers)
    assert status == 200
    assert (
        body["receipt_canonical_sha256"]
        == hashlib.sha256(canonical_receipt_bytes(stored["legacy_receipt"])).hexdigest()
    )

    # The stored result keeps its pinned shape and bytes.
    assert set(stored) == {"legacy_receipt", "trace"}
    assert set(stored["legacy_receipt"]) == RECEIPT_KEYS
    assert set(stored["legacy_receipt"]["metrics"]) == METRIC_KEYS
    receipt = dict(stored["legacy_receipt"])
    receipt["engine_version"] = "pinned"
    assert hashlib.sha256(canonical_receipt_bytes(receipt)).hexdigest() == PINNED_RECEIPT_SHA256

    # The side-car lives outside research-jobs/; only the job record is JSON there.
    assert (home / "research-analytics" / f"{job_id}.json").is_file()
    assert sorted(p.name for p in (home / "research-jobs").rglob("*.json")) == [f"{job_id}.json"]
    job_record = json.loads((home / "research-jobs" / f"{job_id}.json").read_text(encoding="utf-8"))
    assert set(job_record) == {"job", "result", "run", "coverage"}
    assert set(job_record["result"]) == {"legacy_receipt", "trace"}

    # A restarted workstation restores the job and still serves its analytics.
    restarted = _build_app(home)
    csrf2, session2 = _bootstrap_session(restarted)
    status, again = _get(restarted, f"/api/v1/jobs/{job_id}/analytics", _read_headers(csrf2, session2))
    assert status == 200
    assert again == body


def test_analytics_route_keeps_the_session_and_origin_gate(home: Path) -> None:
    app = _build_app(home, runner=lambda _request: {"ok": True, "result_ref": "r", "legacy_receipt": {}, "trace": []})
    csrf, session = _bootstrap_session(app)
    _s, job = _submit_job(app, csrf, session, {"correlation_id": "gate"})
    job_id = job["id"]
    _wait_terminal(app, csrf, session, job_id)
    path = f"/api/v1/jobs/{job_id}/analytics"

    no_session = [("Host", f"127.0.0.1:{TEST_PORT}"), ("Origin", f"http://127.0.0.1:{TEST_PORT}")]
    status, body = _get(app, path, no_session)
    assert status == 403, body

    invented = no_session + [("Cookie", "krellbot_session=invented")]
    status, body = _get(app, path, invented)
    assert status == 403, body

    foreign_origin = [
        ("Host", f"127.0.0.1:{TEST_PORT}"),
        ("Origin", "http://evil.example"),
        ("Cookie", f"krellbot_session={session}"),
    ]
    status, body = _get(app, path, foreign_origin)
    assert status == 403, body

    foreign_host = [
        ("Host", "evil.example"),
        ("Cookie", f"krellbot_session={session}"),
    ]
    status, body = _get(app, path, foreign_host)
    assert status == 403, body


def test_analytics_route_is_unavailable_without_a_side_car(home: Path) -> None:
    # An injected runner (or a job from before analytics were recorded) has no side-car.
    app = _build_app(home, runner=lambda _request: {"ok": True, "result_ref": "r", "legacy_receipt": {}, "trace": []})
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)

    status, body = _get(app, "/api/v1/jobs/no-such-job/analytics", headers)
    assert status == 404
    assert body["code"] == "not_found"

    _s, job = _submit_job(app, csrf, session, {"correlation_id": "no-analytics"})
    job_id = job["id"]
    _wait_terminal(app, csrf, session, job_id)
    status, body = _get(app, f"/api/v1/jobs/{job_id}/analytics", headers)
    assert status == 404
    assert body["code"] == "analytics_unavailable"
    assert not (home / "research-analytics").exists()


def test_a_failed_research_job_writes_no_analytics(home: Path) -> None:
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    headers = _read_headers(csrf, session)
    _s, job = _submit_job(
        app,
        csrf,
        session,
        {
            "kind": "research.backtest",
            "correlation_id": "missing",
            "pack_path": str(home / "missing-pack.json"),
            "dataset_csv": str(home / "missing.csv"),
            "venue": "kraken",
            "fee_bps": 10,
        },
    )
    final = _wait_terminal(app, csrf, session, job["id"])
    assert final["state"] == "failed", final
    status, body = _get(app, f"/api/v1/jobs/{job['id']}/analytics", headers)
    assert status == 404
    assert body["code"] == "analytics_unavailable"
    assert not (home / "research-analytics").exists()
