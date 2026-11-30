"""Risk metrics pinned against values worked out by hand.

``krellbot.backtest.metrics`` adds, outside ``compute_metrics``: volatility,
Sharpe and Sortino from per-bar returns (annualized by timeframe, risk-free
rate 0), the longest drawdown duration, and profit factor, expectancy and
win rate from the trade list. None of them enters ``receipt.metrics``.

Each expected value below is derived in this file from a small worked
example, with the arithmetic in the comments; the code under test is never
used to produce one. Square roots are irrational, so where one appears the
expected value is the comment's closed form evaluated with Decimal here,
and also a 12-place literal worked out from that closed form. Every series
is synthetic, never market data.
"""

from __future__ import annotations

import dataclasses
import inspect
from decimal import Decimal

import pytest

from krellbot.backtest import metrics as metrics_module
from krellbot.backtest.metrics import (
    DrawdownSpell,
    Metrics,
    bars_per_year,
    compute_metrics,
    longest_drawdown,
    return_risk,
    trade_stats,
)
from krellbot.backtest.trades import RoundTrip

DAY_MS = 86_400_000
HOUR_MS = 3_600_000
TWELVE = Decimal("0.000000000001")
# Two Decimal evaluations of one closed form may differ in the 28th digit.
CLOSE = Decimal("1E-20")


def _curve(values: list[str], step: int = DAY_MS) -> list[tuple[int, Decimal]]:
    return [(i * step, Decimal(v)) for i, v in enumerate(values)]


def _near(actual: Decimal | None, expected: Decimal) -> bool:
    assert actual is not None
    return abs(actual - expected) < CLOSE


# ---------------------------------------------------------------------------
# Per-bar return metrics
# ---------------------------------------------------------------------------

# Equity 100 -> 110 -> 104.5 -> 114.95 -> 109.2025 on daily bars.
# Per-bar returns r_t = equity_t / equity_(t-1) - 1:
#   110 / 100 - 1      = +0.10
#   104.5 / 110 - 1    = -0.05
#   114.95 / 104.5 - 1 = +0.10
#   109.2025 / 114.95 - 1 = -0.05
ALTERNATING = ["100", "110", "104.5", "114.95", "109.2025"]


def test_bars_per_year_annualize_around_the_clock_over_a_365_25_day_year() -> None:
    # 365.25 days * 86,400,000 ms / bar length.
    assert bars_per_year(DAY_MS) == Decimal("365.25")
    assert bars_per_year(4 * HOUR_MS) == Decimal("2191.5")  # 365.25 * 6
    assert bars_per_year(HOUR_MS) == Decimal(8766)  # 365.25 * 24
    assert bars_per_year(None) is None
    assert bars_per_year(0) is None


def test_volatility_sharpe_and_sortino_match_the_hand_worked_daily_example() -> None:
    risk = return_risk(_curve(ALTERNATING), DAY_MS)
    assert risk.return_count == 4
    assert risk.bars_per_year == Decimal("365.25")

    # mean = (0.10 - 0.05 + 0.10 - 0.05) / 4 = 0.025
    # deviations from the mean: +0.075, -0.075, +0.075, -0.075
    # sample variance = 4 * 0.075^2 / (4 - 1) = 0.0225 / 3 = 0.0075
    # sample standard deviation = sqrt(0.0075)
    mean = Decimal("0.025")
    variance = Decimal("0.0225") / 3
    assert variance == Decimal("0.0075")
    stdev = variance.sqrt()

    # volatility = stdev * sqrt(365.25) * 100 = sqrt(0.0075 * 365.25) * 100 = sqrt(2.739375) * 100
    assert _near(risk.volatility_pct, Decimal("2.739375").sqrt() * 100)
    assert _near(risk.volatility_pct, stdev * Decimal("365.25").sqrt() * 100)
    assert risk.volatility_pct.quantize(TWELVE) == Decimal("165.510573680354")

    # Sharpe = mean / stdev * sqrt(365.25) = 0.025 * sqrt(365.25 / 0.0075) = 0.025 * sqrt(48700)
    assert Decimal("365.25") / variance == Decimal(48700)
    assert _near(risk.sharpe, mean * Decimal(48700).sqrt())
    assert risk.sharpe.quantize(TWELVE) == Decimal("5.517019122678")

    # Downside deviation (target 0, over all 4 returns):
    #   sqrt((0^2 + 0.05^2 + 0^2 + 0.05^2) / 4) = sqrt(0.005 / 4) = sqrt(0.00125)
    # Sortino = mean / downside * sqrt(365.25) = 0.025 * sqrt(365.25 / 0.00125) = 0.025 * sqrt(292200)
    assert Decimal("365.25") / Decimal("0.00125") == Decimal(292200)
    assert _near(risk.sortino, mean * Decimal(292200).sqrt())
    assert risk.sortino.quantize(TWELVE) == Decimal("13.513881751740")


def test_hourly_bars_annualize_by_sqrt_8766() -> None:
    # Same returns on 1h bars: every annualized figure scales by sqrt(8766 / 365.25) = sqrt(24).
    daily = return_risk(_curve(ALTERNATING), DAY_MS)
    hourly = return_risk(_curve(ALTERNATING, HOUR_MS), HOUR_MS)
    assert hourly.bars_per_year == Decimal(8766)
    # Sharpe = 0.025 * sqrt(8766 / 0.0075) = 0.025 * sqrt(1168800)
    assert Decimal(8766) / Decimal("0.0075") == Decimal(1168800)
    assert _near(hourly.sharpe, Decimal("0.025") * Decimal(1168800).sqrt())
    assert hourly.sharpe.quantize(TWELVE) == Decimal("27.027763503479")
    ratio = hourly.sharpe / daily.sharpe
    assert abs(ratio - Decimal(24).sqrt()) < Decimal("1E-18")


def test_flat_and_short_series_leave_undefined_ratios_null_never_zero() -> None:
    # No returns at all: nothing to measure.
    single = return_risk(_curve(["100"]), DAY_MS)
    assert (single.return_count, single.volatility_pct, single.sharpe, single.sortino) == (0, None, None, None)
    # One return: a sample standard deviation needs two.
    one = return_risk(_curve(["100", "101"]), DAY_MS)
    assert (one.return_count, one.volatility_pct, one.sharpe, one.sortino) == (1, None, None, None)
    # Flat equity: volatility is a true 0; Sharpe divides by it and Sortino
    # has no downside, so both are undefined.
    flat = return_risk(_curve(["100", "100", "100"]), DAY_MS)
    assert flat.volatility_pct == Decimal(0)
    assert flat.sharpe is None
    assert flat.sortino is None
    # Only gains: returns 0.1 and 0.1 -> stdev 0; no downside either.
    rising = return_risk(_curve(["100", "110", "121"]), DAY_MS)
    assert rising.volatility_pct == Decimal(0)
    assert rising.sharpe is None and rising.sortino is None
    # Gains of 0.1 and 0.2: mean 0.15, sample variance (0.05^2 * 2) / 1 = 0.005,
    # Sharpe = 0.15 / sqrt(0.005) * sqrt(365.25); no losing bar, so no Sortino.
    up = return_risk(_curve(["100", "110", "132"]), DAY_MS)
    assert _near(up.sharpe, Decimal("0.15") / Decimal("0.005").sqrt() * Decimal("365.25").sqrt())
    assert up.sortino is None
    # An unknown bar length cannot be annualized.
    unknown = return_risk(_curve(ALTERNATING), None)
    assert unknown.return_count == 4
    assert (unknown.bars_per_year, unknown.volatility_pct, unknown.sharpe, unknown.sortino) == (
        None,
        None,
        None,
        None,
    )


# ---------------------------------------------------------------------------
# Longest drawdown duration
# ---------------------------------------------------------------------------


def test_longest_drawdown_runs_from_the_last_peak_bar_to_the_bar_back_at_that_peak() -> None:
    # index:   0    1    2    3    4    5    6    7    8    9
    # equity: 100  105  103  104  106  106  101  100  102  105
    # Peak 105 at bar 1; bars 2-3 under it; bar 4 (106) is back above: 4 - 1 = 3 bars.
    # Bar 5 equals the 106 peak, so the peak bar becomes 5; bars 6-9 stay under 106
    # to the end: still under water, 9 - 5 = 4 bars. The longest is the open one.
    spell = longest_drawdown(_curve(["100", "105", "103", "104", "106", "106", "101", "100", "102", "105"]))
    assert spell == DrawdownSpell(bars=4, start_ts_ms=5 * DAY_MS, end_ts_ms=9 * DAY_MS, recovered=False)


def test_longest_drawdown_keeps_the_earliest_of_equal_spells_and_reports_recovery() -> None:
    # index:   0    1    2    3    4   5   6
    # equity: 100   90   95  100  99  98  100
    # Bar 0 -> back at 100 on bar 3: 3 bars. Bar 3 -> back at 100 on bar 6: 3 bars.
    # A tie keeps the earlier spell.
    spell = longest_drawdown(_curve(["100", "90", "95", "100", "99", "98", "100"]))
    assert spell == DrawdownSpell(bars=3, start_ts_ms=0, end_ts_ms=3 * DAY_MS, recovered=True)


def test_a_curve_that_never_falls_below_its_peak_has_no_drawdown() -> None:
    spell = longest_drawdown(_curve(["100", "100", "101", "105"]))
    assert spell == DrawdownSpell(bars=0, start_ts_ms=None, end_ts_ms=None, recovered=None)
    assert longest_drawdown([]) == DrawdownSpell(bars=0, start_ts_ms=None, end_ts_ms=None, recovered=None)


# ---------------------------------------------------------------------------
# Trade statistics from the trade list
# ---------------------------------------------------------------------------


def _trip(net: str) -> RoundTrip:
    """A round trip whose only figure that matters here is its net profit."""
    one = Decimal(1)
    return RoundTrip(
        entry_ts_ms=0,
        exit_ts_ms=DAY_MS,
        bars_held=1,
        qty=one,
        entry_price=one,
        exit_price=one,
        entry_fee=Decimal(0),
        exit_fee=Decimal(0),
        fees=Decimal(0),
        exit_kind="signal",
        planned_stop=None,
        stop_fill=None,
        net_pnl=Decimal(net),
        return_pct=Decimal(0),
        mae_price=one,
        mae_pct=Decimal(0),
        mfe_price=one,
        mfe_pct=Decimal(0),
    )


def test_win_rate_profit_factor_and_expectancy_match_the_hand_worked_trade_list() -> None:
    # Net profits after fees: +30, -10, +20, -15, 0 (a breakeven is neither a win nor a loss).
    stats = trade_stats([_trip(v) for v in ("30", "-10", "20", "-15", "0")])
    assert (stats.trade_count, stats.wins, stats.losses) == (5, 2, 2)
    # Win rate = 2 winners / 5 round trips * 100 = 40
    assert stats.win_rate_pct == Decimal(40)
    # Profit factor = (30 + 20) / (10 + 15) = 50 / 25 = 2
    assert stats.profit_factor == Decimal(2)
    # Expectancy = (30 - 10 + 20 - 15 + 0) / 5 = 25 / 5 = 5
    assert stats.expectancy == Decimal(5)


def test_trade_statistics_are_null_when_they_would_divide_by_zero() -> None:
    # Only winners: 12 / 2 = 6 expectancy, 100% win rate, but no loss to divide by.
    winners = trade_stats([_trip("5"), _trip("7")])
    assert winners.win_rate_pct == Decimal(100)
    assert winners.expectancy == Decimal(6)
    assert winners.profit_factor is None
    # Only losers: profit factor 0 / 9 = 0 is a real zero.
    losers = trade_stats([_trip("-4"), _trip("-5")])
    assert losers.win_rate_pct == Decimal(0)
    assert losers.profit_factor == Decimal(0)
    assert losers.expectancy == Decimal("-4.5")
    # No round trips: nothing to rate.
    none = trade_stats([])
    assert (none.trade_count, none.wins, none.losses) == (0, 0, 0)
    assert (none.win_rate_pct, none.profit_factor, none.expectancy) == (None, None, None)


def test_profit_factor_keeps_every_decimal_digit() -> None:
    # 10 / 3 to 28 significant digits: 3.333333333333333333333333333
    stats = trade_stats([_trip("10"), _trip("-3")])
    assert stats.profit_factor == Decimal(10) / Decimal(3)
    assert str(stats.profit_factor) == "3.333333333333333333333333333"


# ---------------------------------------------------------------------------
# The receipt's metrics stay as they are
# ---------------------------------------------------------------------------


def test_risk_metrics_stay_outside_compute_metrics_and_the_receipt_metrics() -> None:
    assert [f.name for f in dataclasses.fields(Metrics)] == [
        "total_return_pct",
        "cagr_pct",
        "max_drawdown_pct",
        "return_to_dd",
        "per_year",
        "trade_count",
        "exposure_pct",
    ]
    assert list(inspect.signature(compute_metrics).parameters) == [
        "curve",
        "trade_count",
        "bars_in_market",
        "bar_count",
        "starting_cash",
    ]
    result = compute_metrics(_curve(ALTERNATING), 0, 0, 5, Decimal(100))
    assert set(dataclasses.asdict(result)) == {f.name for f in dataclasses.fields(Metrics)}
    source = inspect.getsource(metrics_module.compute_metrics)
    for name in ("return_risk", "longest_drawdown", "trade_stats", "sharpe", "sortino"):
        assert name not in source


@pytest.mark.parametrize("values", [["100", "0", "50"], ["0", "10", "20"]])
def test_a_zero_equity_bar_leaves_per_bar_returns_undefined(values: list[str]) -> None:
    # A return from a zero equity divides by zero: nothing is guessed.
    risk = return_risk(_curve(values), DAY_MS)
    assert (risk.volatility_pct, risk.sharpe, risk.sortino) == (None, None, None)
