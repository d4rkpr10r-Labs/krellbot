"""Backtest metrics: total return, CAGR, drawdown, per-year, exposure.

All math is Decimal where it touches money, float only for the year-fraction
inside the CAGR exponent (which has no monetary meaning). The buy-and-hold
metrics are computed by reusing the same building blocks on a synthetic
equity curve, so the per-year / CAGR / drawdown semantics match.

The risk metrics at the end of this module (volatility, Sharpe, Sortino,
longest drawdown duration, win rate, profit factor and expectancy from the
trade list, and the uncertainty of the per-round-trip return) stay outside
``compute_metrics``: they never enter ``receipt.metrics``. Definitions are
in ``docs/metrics.md``.
"""

from __future__ import annotations

import datetime as _dt
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_DOWN, ROUND_HALF_EVEN, Context, Decimal, localcontext
from itertools import pairwise
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .trades import RoundTrip

ZERO = Decimal(0)
ONE = Decimal(1)
HUNDRED = Decimal(100)
TEN_THOUSAND = Decimal(10000)
MS_PER_DAY = 86_400_000
DAYS_PER_YEAR = 365.25

CurvePoint = tuple[int, Decimal]  # (ts_ms, equity)


@dataclass
class Metrics:
    total_return_pct: float
    cagr_pct: float | None
    max_drawdown_pct: float
    return_to_dd: float | None
    per_year: dict[str, float]
    trade_count: int
    exposure_pct: float


def compute_metrics(
    curve: list[CurvePoint],
    trade_count: int,
    bars_in_market: int,
    bar_count: int,
    starting_cash: Decimal = Decimal(10000),
) -> Metrics:
    """Return the locked metric set for one equity curve.

    `curve` is the per-bar (ts_ms, equity) series. `bars_in_market` is the
    number of bars where `qty > 0` (used for exposure). `bar_count` is the
    total bar count.
    """
    if not curve:
        return Metrics(0.0, None, 0.0, None, {}, trade_count, 0.0)
    final_equity = curve[-1][1]
    total_return = float((final_equity / starting_cash - ONE) * HUNDRED)
    cagr = _cagr(curve, starting_cash)
    max_dd = _max_drawdown(curve)
    rdd: float | None
    if max_dd == 0 or cagr is None:
        rdd = None
    else:
        rdd = cagr / max_dd
    per_year = _per_year(curve)
    exposure = (bars_in_market / bar_count * 100.0) if bar_count else 0.0
    return Metrics(
        total_return_pct=total_return,
        cagr_pct=cagr,
        max_drawdown_pct=max_dd,
        return_to_dd=rdd,
        per_year=per_year,
        trade_count=trade_count,
        exposure_pct=exposure,
    )


def buy_and_hold_curve(
    bars: list,
    starting_cash: Decimal,
    fee_bps: int,
    slippage_bps: int,
    slippage_mult: float,
) -> list[CurvePoint]:
    """Compute the buy-and-hold equity curve over `bars`.

    Enter at the open of bar 1 (the first fill opportunity), hold to the
    last close. Apply entry fee and entry slippage; no exit fee. Trade
    count is 0 and exposure is 100% (always long after entry).
    """
    if len(bars) < 2:
        return [(bars[0].ts_ms, starting_cash)] if bars else []
    enter_open = bars[1].open
    slip = (Decimal(slippage_bps) / TEN_THOUSAND) * Decimal(str(slippage_mult))
    fill = enter_open * (ONE + slip)
    fee_mult = ONE + Decimal(fee_bps) / TEN_THOUSAND
    qty = (starting_cash / (fill * fee_mult)).quantize(Decimal("0.00000001"), rounding=ROUND_DOWN)
    cost = qty * fill
    fee = cost * Decimal(fee_bps) / TEN_THOUSAND
    cash_after = starting_cash - cost - fee
    out: list[CurvePoint] = [(bars[0].ts_ms, starting_cash)]
    for i, b in enumerate(bars):
        if i == 0:
            continue
        equity = cash_after + qty * b.close
        out.append((b.ts_ms, equity))
    return out


def _cagr(curve: list[CurvePoint], starting_cash: Decimal) -> float | None:
    """Annualized return using a 365.25-day year. None when span < 1 day."""
    if len(curve) < 2:
        return None
    first_ts, first_eq = curve[0]
    last_ts, last_eq = curve[-1]
    span_ms = last_ts - first_ts
    if span_ms < MS_PER_DAY:
        return None
    if first_eq <= ZERO or last_eq <= ZERO:
        return None
    years = span_ms / (MS_PER_DAY * DAYS_PER_YEAR)
    if years <= 0:
        return None
    ratio = float(last_eq / first_eq)
    cagr = (ratio ** (1.0 / years) - 1.0) * 100.0
    return cagr


def _max_drawdown(curve: list[CurvePoint]) -> float:
    """Positive magnitude: the deepest peak-to-trough drop, in percent."""
    peak = curve[0][1]
    max_dd = ZERO
    for _ts, eq in curve:
        peak = max(peak, eq)
        if peak <= ZERO:
            continue
        dd = (peak - eq) / peak * HUNDRED
        max_dd = max(max_dd, dd)
    return float(max_dd)


def _per_year(curve: list[CurvePoint]) -> dict[str, float]:
    """Per calendar year, in UTC: (this_year_end_eq / prev_year_end_eq - 1) * 100.

    The first year uses the first bar's equity as the starting point.
    """
    if not curve:
        return {}
    out: dict[str, float] = {}
    year_open_eq: Decimal | None = None
    current_year: int | None = None
    previous_eq = curve[0][1]
    for ts_ms, eq in curve:
        year = _dt.datetime.fromtimestamp(ts_ms / 1000, tz=_dt.timezone.utc).year
        if current_year is None:
            current_year = year
            year_open_eq = curve[0][1]
        if year != current_year:
            assert year_open_eq is not None
            if year_open_eq > ZERO:
                ret = float((previous_eq / year_open_eq - ONE) * HUNDRED)
            else:
                ret = 0.0
            out[str(current_year)] = ret
            current_year = year
            year_open_eq = previous_eq
        previous_eq = eq
    if current_year is not None and year_open_eq is not None:
        last_eq = curve[-1][1]
        if year_open_eq > ZERO:
            ret = float((last_eq / year_open_eq - ONE) * HUNDRED)
        else:
            ret = 0.0
        out[str(current_year)] = ret
    return out


# ---------------------------------------------------------------------------
# Risk metrics, outside compute_metrics and the receipt (docs/metrics.md)
# ---------------------------------------------------------------------------

# Every figure below is Decimal under one fixed 28-digit context, so the
# same curve gives the same digits whatever context the caller runs in.
RISK_CONTEXT = Context(prec=28, rounding=ROUND_HALF_EVEN)
# Crypto trades around the clock: 365.25 days * 86,400,000 ms, as for CAGR.
MS_PER_YEAR = Decimal(31_557_600_000)


@dataclass(frozen=True)
class ReturnRisk:
    """Per-bar return metrics; ``None`` where a figure is undefined, never 0."""

    return_count: int
    bars_per_year: Decimal | None
    volatility_pct: Decimal | None
    sharpe: Decimal | None
    sortino: Decimal | None


@dataclass(frozen=True)
class DrawdownSpell:
    """The longest stretch under a running equity peak, in bars.

    ``start_ts_ms`` is the last bar at the peak; ``end_ts_ms`` is the first
    bar back at or above it (``recovered``), or the last bar when the curve
    ends still under it. ``bars`` is their distance; 0 with every other field
    ``None`` when the curve never falls below its peak.
    """

    bars: int
    start_ts_ms: int | None
    end_ts_ms: int | None
    recovered: bool | None


@dataclass(frozen=True)
class TradeStats:
    """Statistics of the closed round trips; ``None`` where they would divide by zero."""

    trade_count: int
    wins: int
    losses: int
    win_rate_pct: Decimal | None
    profit_factor: Decimal | None
    expectancy: Decimal | None


def bars_per_year(bar_ms: int | None) -> Decimal | None:
    """Bars in a 365.25-day year of ``bar_ms`` bars; ``None`` for an unknown length."""
    if bar_ms is None or bar_ms <= 0:
        return None
    with localcontext(RISK_CONTEXT):
        return MS_PER_YEAR / Decimal(int(bar_ms))


def per_bar_returns(curve: list[CurvePoint]) -> list[Decimal] | None:
    """``equity_t / equity_(t-1) - 1`` for every bar after the first.

    ``None`` when an earlier equity is not positive: that return divides by
    zero and is never guessed.
    """
    out: list[Decimal] = []
    with localcontext(RISK_CONTEXT):
        for (_prev_ts, prev), (_ts, eq) in pairwise(curve):
            if prev <= ZERO:
                return None
            out.append(eq / prev - ONE)
    return out


def return_risk(curve: list[CurvePoint], bar_ms: int | None) -> ReturnRisk:
    """Annualized volatility, Sharpe and Sortino of the per-bar returns.

    Risk-free rate 0. With ``n`` returns of mean ``m``: volatility is the
    sample standard deviation ``s`` (``n - 1`` denominator) times
    ``sqrt(bars per year)``, in percent; Sharpe is ``m / s * sqrt(bars per
    year)``; Sortino is ``m / d * sqrt(bars per year)`` with the downside
    deviation ``d = sqrt(sum(min(r, 0)^2) / n)``. Fewer than two returns, an
    unknown bar length or a non-positive equity leave all three ``None``; a
    zero ``s`` or ``d`` leaves its ratio ``None``.
    """
    count = max(len(curve) - 1, 0)
    per_year = bars_per_year(bar_ms)
    returns = per_bar_returns(curve)
    if returns is None or len(returns) < 2 or per_year is None:
        return ReturnRisk(count, per_year, None, None, None)
    with localcontext(RISK_CONTEXT):
        n = Decimal(len(returns))
        mean = sum(returns, ZERO) / n
        stdev = (sum(((r - mean) ** 2 for r in returns), ZERO) / (n - ONE)).sqrt()
        downside = (sum((min(r, ZERO) ** 2 for r in returns), ZERO) / n).sqrt()
        annual = per_year.sqrt()
        volatility = stdev * annual * HUNDRED
        sharpe = mean / stdev * annual if stdev > ZERO else None
        sortino = mean / downside * annual if downside > ZERO else None
    return ReturnRisk(count, per_year, volatility, sharpe, sortino)


def longest_drawdown(curve: list[CurvePoint]) -> DrawdownSpell:
    """The longest drawdown duration: from the last bar at a peak to the bar back at it.

    A bar equal to the running peak is back at it, and becomes the new peak
    bar. A drawdown still open at the end runs to the last bar. Of two equal
    spells the earlier is kept.
    """
    best = DrawdownSpell(bars=0, start_ts_ms=None, end_ts_ms=None, recovered=None)
    if not curve:
        return best
    peak_eq = curve[0][1]
    peak_i = 0
    under = False
    for i, (ts, eq) in enumerate(curve):
        if eq >= peak_eq:
            if under and i - peak_i > best.bars:
                best = DrawdownSpell(bars=i - peak_i, start_ts_ms=curve[peak_i][0], end_ts_ms=ts, recovered=True)
            under = False
            peak_eq = eq
            peak_i = i
        else:
            under = True
    last = len(curve) - 1
    if under and last - peak_i > best.bars:
        best = DrawdownSpell(
            bars=last - peak_i, start_ts_ms=curve[peak_i][0], end_ts_ms=curve[last][0], recovered=False
        )
    return best


def trade_stats(trips: Sequence[RoundTrip]) -> TradeStats:
    """Win rate, profit factor and expectancy from the trade list's net profits.

    Net profit is after both fees. A win is a net profit above 0, a loss
    below 0; a breakeven trip is neither. Win rate is ``wins / trips * 100``;
    profit factor is gross profit over gross loss (``None`` with no loss);
    expectancy is the mean net profit per trip, in the quote currency. With
    no round trips all three are ``None``.
    """
    with localcontext(RISK_CONTEXT):
        nets = [trip.net_pnl for trip in trips]
        wins = [net for net in nets if net > ZERO]
        losses = [net for net in nets if net < ZERO]
        if not nets:
            return TradeStats(0, 0, 0, None, None, None)
        count = Decimal(len(nets))
        gross_profit = sum(wins, ZERO)
        gross_loss = -sum(losses, ZERO)
        return TradeStats(
            trade_count=len(nets),
            wins=len(wins),
            losses=len(losses),
            win_rate_pct=Decimal(len(wins)) / count * HUNDRED,
            profit_factor=gross_profit / gross_loss if gross_loss > ZERO else None,
            expectancy=sum(nets, ZERO) / count,
        )


# ---------------------------------------------------------------------------
# Uncertainty of the per-round-trip return (docs/metrics.md)
# ---------------------------------------------------------------------------

# A 95% interval for the mean needs at least this many closed round trips:
# below it the normal approximation is not trusted, and no interval is given.
INTERVAL_MIN_ROUND_TRIPS = 30
INTERVAL_CONFIDENCE_PCT = 95
# The two-sided 95% quantile of the standard normal, 1.959963985..., to two places.
INTERVAL_Z = Decimal("1.96")


def too_few_round_trips_note(count: int) -> str:
    """What stands in place of the interval when ``count`` is under ``INTERVAL_MIN_ROUND_TRIPS``."""
    return f"too few round trips for an interval ({count})"


@dataclass(frozen=True)
class ReturnUncertainty:
    """Mean, spread and a 95% interval of the closed round trips' ``return_pct``.

    ``None`` where a figure is undefined, never 0: the mean needs one round
    trip, the standard deviation and error two, and the interval
    ``INTERVAL_MIN_ROUND_TRIPS``. Without an interval, ``interval_note``
    says why in fixed words.
    """

    round_trips: int
    mean_return_pct: Decimal | None
    stdev_return_pct: Decimal | None
    stderr_return_pct: Decimal | None
    interval_low_pct: Decimal | None
    interval_high_pct: Decimal | None
    interval_note: str | None


def round_trip_return_uncertainty(trips: Sequence[RoundTrip]) -> ReturnUncertainty:
    """Uncertainty of the mean per-round-trip return, from the trade list.

    With the ``n`` closed round trips' returns ``r`` (``RoundTrip.return_pct``,
    in percent): ``mean = sum(r) / n``; the sample standard deviation
    ``s = sqrt(sum((r - mean)^2) / (n - 1))``; the standard error
    ``se = s / sqrt(n)``; and, from ``INTERVAL_MIN_ROUND_TRIPS`` round trips
    on, the normal-approximation 95% interval ``mean -/+ 1.96 * se``. An
    open position and a missed entry are not round trips and are never
    counted.

    Every step, square roots included, runs under ``RISK_CONTEXT``: 28
    significant digits, half to even (``Decimal.sqrt`` is correctly rounded
    to the context's precision), so the same trips give the same digits
    whatever context the caller runs in.
    """
    with localcontext(RISK_CONTEXT):
        returns = [trip.return_pct for trip in trips]
        count = len(returns)
        note = None if count >= INTERVAL_MIN_ROUND_TRIPS else too_few_round_trips_note(count)
        if count == 0:
            return ReturnUncertainty(0, None, None, None, None, None, note)
        n = Decimal(count)
        mean = sum(returns, ZERO) / n
        if count < 2:
            return ReturnUncertainty(count, mean, None, None, None, None, note)
        stdev = (sum(((r - mean) ** 2 for r in returns), ZERO) / (n - ONE)).sqrt()
        stderr = stdev / n.sqrt()
        if note is not None:
            return ReturnUncertainty(count, mean, stdev, stderr, None, None, note)
        half = INTERVAL_Z * stderr
        return ReturnUncertainty(count, mean, stdev, stderr, mean - half, mean + half, None)
