"""Deterministic sensitivity to lost visible liquidity and delayed order arrival."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

from krellbot.application.prediction_runs import PredictionRuns
from krellbot.domain.event_prices import BUY_NO, BUY_YES, exact, parse_fixed_point
from krellbot.execution.event_contracts import OutcomeBooks

MODEL = "prediction-paper-queue-v1"


def validate(execution):
    if not isinstance(execution, dict) or set(execution) != {"queue_ahead", "latency_ms"}:
        raise ValueError("Invalid execution scenario.")
    latency = execution["latency_ms"]
    ahead = parse_fixed_point("queue_ahead", execution["queue_ahead"], max_places=2)
    if type(latency) is not int or not 0 <= latency <= 60000 or ahead.is_signed() or ahead > 1_000_000:
        raise ValueError("Invalid execution scenario.")
    return {"queue_ahead": format(ahead, "f"), "latency_ms": latency}


@exact
def _remaining(leg, side, ahead, grid):
    # Never make an invalid crossed book tradable by discarding its best level.
    if leg.crossed:
        return leg
    remaining = []
    for level in getattr(leg, side):
        if ahead and not grid.check(level.price).ok:
            raise ValueError("off_grid_depth")
        used = min(ahead, level.qty)
        ahead -= used
        if used < level.qty:
            remaining.append(replace(level, qty=level.qty - used))
    return replace(leg, **{side: tuple(remaining)})


class QueueReplay(PredictionRuns):
    """Apply assumptions only to the post-intent match in an isolated replay."""

    def __init__(self, *args, execution, **kwargs):
        super().__init__(*args, **kwargs)
        self.ahead = Decimal(execution["queue_ahead"])
        self.latency = execution["latency_ms"]

    def _execution_book(self, book, intent, elapsed_ms, grid):
        if elapsed_ms < self.latency:
            return None
        if intent not in (BUY_YES, BUY_NO):
            raise ValueError("unsupported_scenario_intent")
        if isinstance(book, OutcomeBooks):
            side = "yes" if intent == BUY_YES else "no"
            return replace(book, **{side: _remaining(getattr(book, side), "asks", self.ahead, grid)})
        # Kalshi NO purchases consume the highest YES bid first.
        return _remaining(book, "asks" if intent == BUY_YES else "bids", self.ahead, grid)
