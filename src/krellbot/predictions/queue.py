"""Opt-in replay assumptions: contracts ahead in the queue and a delayed arrival.

The default replay matches each decision against its first post-intent book.
With the assumptions, the ledger still checks that book: its market, time,
fees and price grid. The assumptions only remove depth from it, so a decision
never meets more contracts or better prices than in the default replay.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

from krellbot.application.prediction_runs import PredictionRuns
from krellbot.domain.event_prices import BUY_NO, BUY_YES, exact, parse_fixed_point
from krellbot.execution.event_contracts import OutcomeBooks, estimate_buy_reserve

MODEL = "prediction-paper-queue-v1"
_INVALID = "Invalid execution scenario."


def validate(execution):
    try:
        if not isinstance(execution, dict) or set(execution) != {"queue_ahead", "latency_ms"}:
            raise ValueError(_INVALID)
        latency = execution["latency_ms"]
        ahead = parse_fixed_point("queue_ahead", execution["queue_ahead"], max_places=2)
    except (TypeError, ValueError):
        raise ValueError(_INVALID) from None
    if type(latency) is not int or not 0 <= latency <= 60000 or ahead.is_signed() or ahead > 1_000_000:
        raise ValueError(_INVALID)
    return {"queue_ahead": format(ahead, "f"), "latency_ms": latency}


def _side(book, intent):
    """The native book and side a buy takes. A Kalshi NO buy takes the YES bids, highest first."""
    if isinstance(book, OutcomeBooks):
        return (book.yes if intent == BUY_YES else book.no), "asks"
    return book, "asks" if intent == BUY_YES else "bids"


def _with(book, intent, levels):
    """The same book with these levels on the side a buy takes."""
    native, side = _side(book, intent)
    native = replace(native, **{side: levels})
    if isinstance(book, OutcomeBooks):
        return replace(book, **{"yes" if intent == BUY_YES else "no": native})
    return native


@exact
def _remaining(levels, arrival, ahead, reach, grid):
    """The first book's depth that the arrival book still shows at a price, less `ahead` from the best prices.

    The default match can reach the first `reach` levels. An off-grid one keeps all its depth. The ledger never
    fills there: its match refuses the order at that level, and it reaches the level whenever the default match does.
    """
    shown = {level.price: level.qty for level in arrival}
    kept = []
    for index, level in enumerate(levels):
        qty = min(level.qty, shown.get(level.price, Decimal(0)))
        used = min(ahead, qty)
        ahead -= used
        if index < reach and not grid.check(level.price).ok:
            kept.append(level)
        elif used < qty:
            kept.append(replace(level, qty=qty - used))
    return tuple(kept)


def _affordable(fees, limit, quantity, reach, available):
    """Whether the cash reserve of the default match, over the first book's `reach` levels, is available."""
    try:
        return estimate_buy_reserve(fees, limit, quantity, reach) <= available
    except (ArithmeticError, TypeError, ValueError):
        # The ledger's own estimate fails the same way, so it refuses that book unchanged.
        return False


class QueueReplay(PredictionRuns):
    """Apply the assumptions inside one isolated replay. Workstation runs never construct this class."""

    def __init__(self, *args, execution, **kwargs):
        super().__init__(*args, **kwargs)
        self.ahead = Decimal(execution["queue_ahead"])
        self.latency = execution["latency_ms"]
        self.first = {}

    def _arrived(self, signal, market, book, when, fees):
        # The first post-intent book that reaches this check is the one the default replay matches.
        self.first.setdefault(signal["decision_id"], (market, book, when, self.now(), fees))
        return when - signal["created_ms"] >= self.latency

    @exact
    def _matched(self, signal, market, book, when, now, fees, available):
        # The ledger checks the first later book's market, time and fees, as in the default replay.
        checked, first, observed, at, charges = self.first.pop(signal["decision_id"])
        choice = signal["choice"]
        intent = choice["intent"]
        if intent not in (BUY_YES, BUY_NO):
            raise ValueError("unsupported_scenario_intent")
        limit, quantity = Decimal(choice["limit_price"]), Decimal(choice["quantity"])
        reach = sum(level.price <= limit for level in first.executable(intent))
        (earlier, side), (arrival, _) = _side(first, intent), _side(book, intent)
        # The default replay refuses a crossed first book, and an order whose cash reserve for it is unavailable.
        # The ledger then checks that book unchanged, so its own checks refuse first, for the same reason.
        # The reserve grows with each level the order can reach, so removing a level never relaxes this check.
        if earlier.crossed or not _affordable(charges, limit, quantity, reach, available):
            return checked, first, observed, at, charges
        # A crossed arrival book stays invalid. Removing one of its levels must never make it tradable.
        if arrival.crossed:
            return checked, book, observed, at, charges
        # Removing depth never changes what the ledger checks before matching, so those checks refuse first.
        levels = _remaining(getattr(earlier, side), getattr(arrival, side), self.ahead, reach, checked.price_grid)
        return checked, _with(first, intent, levels), observed, at, charges
