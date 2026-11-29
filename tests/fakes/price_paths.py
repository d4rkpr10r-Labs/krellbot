"""Seeded random OHLCV price paths for paper engine stress tests.

``price_path(rng, ...)`` draws one path of hourly bars from a
``random.Random`` the caller seeded, so the same seed gives the same bars on
every platform: every draw is an integer (``randint``, ``choice``,
``shuffle``), and every price is computed in ``Decimal`` and rounded down to
the pair's price step. No float reaches a price.

A path is a run of regimes:

* ``trend_up`` / ``trend_down``: 4-10 bars drifting 0.3-1.5% a bar, with up
  to 1.8% of noise;
* ``flat``: 3-7 bars at an unchanged price for every field, or moving a step
  or two;
* ``gap_up`` / ``gap_down``: one bar that opens 10-30% away from the last close;
* ``flash_crash``: a bar that trades 40% below the last close, as a gap at
  the open or as a wick inside the bar, then 2-5 bars of recovery.

Every path starts with all six regimes once, in a seeded order, which takes
at most 35 bars, and then draws more at random. Prices stay positive: a path that wanders far from its
start is pulled back by its next trend, and no price goes below a floor of
1/20 of the start. These bars are test fixtures, never market data.
"""

from __future__ import annotations

import random
from collections.abc import Iterator
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal

from krellbot.pack.model import Candle

HOUR_MS = 3_600_000
REGIMES = ("trend_up", "trend_down", "flat", "gap_up", "gap_down", "flash_crash")
# Random draws after the first six, weighted by repeating a regime in the list.
_DRAWS = (
    ("trend_up",) * 5 + ("trend_down",) * 5 + ("flat",) * 3 + ("gap_up", "gap_down", "gap_down") + ("flash_crash",) * 2
)
_BPS = Decimal(10_000)

Bar = tuple[Decimal, Decimal, Decimal, Decimal]  # open, high, low, close


@dataclass(frozen=True)
class PricePath:
    """One path's candles and the regime each candle was drawn in."""

    candles: tuple[Candle, ...]
    regimes: tuple[str, ...]


def price_path(
    rng: random.Random,
    *,
    bars: int,
    start: Decimal,
    price_decimals: int,
    start_ts_ms: int,
    step_ms: int = HOUR_MS,
) -> PricePath:
    """``bars`` candles drawn from ``rng``, the first opening at ``start``."""
    if bars < 1 or start <= 0:
        raise ValueError("a path needs at least one bar and a positive start")
    step = Decimal(1).scaleb(-price_decimals)
    floor = max(step * 100, _down(start / 20, step))
    first = list(REGIMES)
    rng.shuffle(first)
    candles: list[Candle] = []
    regimes: list[str] = []
    close = _down(start, step)
    while len(candles) < bars:
        regime = first.pop(0) if first else _draw(rng, close, start)
        for open_, high, low, close_ in _regime(rng, regime, close, step, floor):
            if len(candles) == bars:
                break
            candles.append(
                Candle(
                    ts_ms=start_ts_ms + len(candles) * step_ms,
                    open=open_,
                    high=high,
                    low=low,
                    close=close_,
                    volume=Decimal(rng.randint(40, 320)),
                )
            )
            regimes.append(regime)
            close = close_
    return PricePath(candles=tuple(candles), regimes=tuple(regimes))


def _draw(rng: random.Random, close: Decimal, start: Decimal) -> str:
    if close < start / 4:
        return "trend_up"
    if close > start * 4:
        return "trend_down"
    return rng.choice(_DRAWS)


def _regime(rng: random.Random, regime: str, last: Decimal, step: Decimal, floor: Decimal) -> Iterator[Bar]:
    """The bars of one regime, starting from the close ``last``."""
    if regime in ("trend_up", "trend_down"):
        sign = 1 if regime == "trend_up" else -1
        drift = rng.randint(30, 150)  # bps a bar
        for _ in range(rng.randint(4, 10)):
            close = _move(last, sign * drift + rng.randint(-180, 180), step, floor)
            yield _bar(rng, last, close, step, floor)
            last = close
    elif regime == "flat":
        exact = rng.randint(0, 1) == 0
        for _ in range(rng.randint(3, 7)):
            if exact:
                yield last, last, last, last
                continue
            close = max(floor, last + step * rng.randint(-2, 2))
            yield last, max(last, close) + step, max(floor, min(last, close) - step), close
            last = close
    elif regime in ("gap_up", "gap_down"):
        sign = 1 if regime == "gap_up" else -1
        open_ = _move(last, sign * rng.randint(1_000, 3_000), step, floor)
        yield _bar(rng, open_, _move(open_, rng.randint(-150, 150), step, floor), step, floor)
    else:  # flash_crash
        bottom = _move(last, -4_000, step, floor)
        if rng.randint(0, 1) == 0:
            # The bar opens 40% down.
            close = _move(bottom, rng.randint(0, 400), step, floor)
            yield bottom, max(bottom, close) + step, bottom, close
        else:
            # A wick: the bar opens near the last close and trades down 40% inside it.
            open_ = _move(last, rng.randint(-50, 50), step, floor)
            close = _move(last, -rng.randint(500, 2_500), step, floor)
            yield open_, max(open_, close) + step, bottom, close
        for _ in range(rng.randint(2, 5)):
            recovered = _move(close, rng.randint(300, 1_200), step, floor)
            yield _bar(rng, close, recovered, step, floor)
            close = recovered


def _bar(rng: random.Random, open_: Decimal, close: Decimal, step: Decimal, floor: Decimal) -> Bar:
    top, bottom = max(open_, close), min(open_, close)
    high = max(top, _move(top, rng.randint(0, 80), step, floor))
    low = min(bottom, _move(bottom, -rng.randint(0, 80), step, floor))
    return open_, high, low, close


def _move(price: Decimal, bps: int, step: Decimal, floor: Decimal) -> Decimal:
    return max(floor, _down(price * (_BPS + bps) / _BPS, step))


def _down(value: Decimal, step: Decimal) -> Decimal:
    return value.quantize(step, rounding=ROUND_DOWN)
