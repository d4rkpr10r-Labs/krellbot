"""Closed-bar paper limits and holding time for a scheduled plan (ADR 1004). No price path is inferred between ticks."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from decimal import ROUND_DOWN, Decimal, InvalidOperation, localcontext

from krellbot.domain.replay_arithmetic import replay_context
from krellbot.pack.model import Target

# The installment reasons this module records. Only ``LIMIT_WAITING`` keeps an
# instruction for the next bar: a fill ends it as filled, ``LIMIT_EXPIRED`` as
# expired, and any other reason on a bar that checked it cancels it.
LIMIT_WAITING = "limit_waiting"
LIMIT_EXPIRED = "limit_expired"
LIMIT_CANCELLED = "limit_cancelled"
# An entry freeze was engaged or released, or a pause or close was released
# (``ArmedPack.hold_generation``), after the instruction was placed.
FREEZE_CHANGED = "freeze_changed"
PAUSE_CHANGED = "pause_changed"
# The plan's bytes changed under the run after the instruction was placed (``recurring.PLAN_CHANGED``).
PLAN_CHANGED = "plan_changed"
# The journaled instruction is not the one its plan entry places: another price, duration or deadline.
LIMIT_MISMATCH = "limit_mismatch"
TIME_EXIT = "time_exit"
# A due buy held because the arm's own receipts do not date the position it holds.
HOLDING_AGE_UNKNOWN = "holding_age_unknown"
_DURATIONS = ("ioc", "fok", "gtc", "gtd")


def modeled_buy_price(close: Decimal, *, price_decimals: int, slippage_bps: int) -> Decimal:
    """The paper wallet's buy price at ``close``: its buy slippage, rounded down to the price step.

    The same formula as ``venues.paper.PaperVenue.place_entry_with_stop``, worked in a fixed
    context so the caller's Decimal context never changes it.
    """
    with localcontext(replay_context()):
        return (close * (10000 + slippage_bps) / 10000).quantize(
            Decimal(1).scaleb(-price_decimals), rounding=ROUND_DOWN
        )


@dataclass
class Timing:
    bar_ms: int
    step: int
    # The bar of the first buy of the position the arm holds; None while flat or unknown.
    opened: int | None
    holding_bars: int | None
    # The pack's own decision on this bar, whatever the plan did instead.
    signal: str
    # The waiting instruction the last bar left, or the one this bar places.
    limit: dict | None
    blocked: str | None
    # The digest of the plan as read on this bar.
    revision: str = ""

    def receipt(self, outcome: str) -> dict:
        details = {"signal": self.signal}
        if self.holding_bars is not None:
            first = self.opened
            if first is None and outcome == "filled":
                first = self.bar_ms
            details["first_buy_ms"] = first
            details["time_exit_ms"] = first + self.holding_bars * self.step if first is not None else None
        if self.limit:
            state = {LIMIT_WAITING: "waiting", LIMIT_EXPIRED: "expired", "filled": "filled"}.get(outcome, "cancelled")
            details["limit"] = {**self.limit, "state": state}
        return details

    def evaluate(
        self,
        order,
        row: dict | None,
        target: Target,
        *,
        close: Decimal,
        price_decimals: int | None,
        slippage_bps: int,
        stop: Decimal | None,
        held: str | None,
        freeze_generation: int | None,
        hold_generation: int,
    ) -> Target:
        """The holding time comes first, then the waiting limit. Either replaces the signal's decision.

        ``row`` is the entry the next buy uses, or None while the plan no longer
        fits the arm's progress. ``held`` names an entry hold that the
        installment's reason leaves out on a flat bar: a loss limit, a
        protection or the market's rules. A pack exit, a stop, any hold, a
        freeze or a released pause since placement, or a changed plan cancels
        a waiting instruction, as does one that is not what ``row`` places.
        The tick's later holds cancel it too (``Installment.hold``). Nothing
        here holds an exit.
        """
        self.signal = target.reason
        if target.reason == "exit" or order.reason == "already_processed":
            return target
        if self.holding_bars is not None and order.owned:
            if self.opened is None:
                # Never timed out. A buy now would date the position from this
                # bar, so a due one is held. Any other reason is the stronger one.
                if order.ready:
                    order.reason = HOLDING_AGE_UNKNOWN
                return target
            if self.bar_ms >= self.opened + self.step * self.holding_bars:
                order.reason = TIME_EXIT
                return Target(False, None, "exit")
        if self.limit is None:
            if row is None or row["order_type"] != "limit" or not order.ready:
                return target
            self.limit = {
                "placed_ms": self.bar_ms,
                "price": row["limit_price"],
                "duration": row["time_in_force"],
                # The last bar that may fill it, counted once from the bar that placed it.
                "expires_ms": self.bar_ms + self.step * int(row["timeout_bars"])
                if row["time_in_force"] == "gtd"
                else None,
                "revision": self.revision,
                "freeze_generation": freeze_generation,
                "hold_generation": hold_generation,
            }
        limit = self.limit
        deadline = limit.get("expires_ms")
        ceiling = Decimal(limit["price"])
        hold = self.blocked if self.blocked and self.blocked != "flat" else held
        if hold:
            order.reason = hold
        elif limit.get("freeze_generation") != freeze_generation:
            order.reason = FREEZE_CHANGED
        elif limit.get("hold_generation") != hold_generation:
            order.reason = PAUSE_CHANGED
        elif row is None or row["order_type"] != "limit" or limit.get("revision") != self.revision:
            order.reason = PLAN_CHANGED
        elif not self._placed_by(limit, row):
            order.reason = LIMIT_MISMATCH
        elif order.budget <= 0:
            order.reason = "cap_reached"
        elif deadline is not None and self.bar_ms > deadline:
            order.reason = LIMIT_EXPIRED
        elif (
            stop is not None
            and price_decimals is not None
            and close <= ceiling
            and modeled_buy_price(close, price_decimals=price_decimals, slippage_bps=slippage_bps) <= ceiling
        ):
            # The closed price and the wallet's modeled buy price are both at or under the limit.
            order.reason = "due"
            return Target(True, stop, "entry")
        elif limit["duration"] in ("ioc", "fok"):
            order.reason = LIMIT_CANCELLED
        elif self.bar_ms == deadline:
            order.reason = LIMIT_EXPIRED
        else:
            order.reason = LIMIT_WAITING
        return target

    def _placed_by(self, limit: dict, row: dict) -> bool:
        """``limit`` is what ``row`` places: its price, its duration, and a deadline counted from its own bar.

        The plan's digest ties a journaled instruction to the plan, never to
        what the journal says it holds.
        """
        placed = limit["placed_ms"]
        deadline = placed + self.step * int(row["timeout_bars"]) if row["time_in_force"] == "gtd" else None
        return (
            limit["price"] == row["limit_price"]
            and limit["duration"] == row["time_in_force"]
            and placed <= self.bar_ms
            and limit.get("expires_ms") == deadline
        )


def _waiting(limit: object) -> dict | None:
    """A waiting instruction as this module records it, or None. A damaged record never fills."""
    if not isinstance(limit, dict) or limit.get("state") != "waiting":
        return None
    placed, price, expires = limit.get("placed_ms"), limit.get("price"), limit.get("expires_ms")
    if (
        type(placed) is not int
        or not isinstance(price, str)
        or limit.get("duration") not in _DURATIONS
        or (expires is not None and type(expires) is not int)
        or (expires is None) == (limit.get("duration") == "gtd")
    ):
        return None
    try:
        ceiling = Decimal(price)
    except InvalidOperation:
        return None
    if not ceiling.is_finite() or ceiling <= 0:
        return None
    return {key: value for key, value in limit.items() if key != "state"}


def timing(pack: dict, prior: dict, bar_ts: int, step: int, owned, blocked: str | None) -> Timing | None:
    """The clock of a plan with a limit model or a holding time. None for every other plan."""
    plan = pack["execution"]
    if "limit_model" not in plan and "time_exit_bars" not in plan:
        return None
    first = prior.get("first_buy_ms") if owned else None
    return Timing(
        bar_ts,
        step,
        first if type(first) is int else None,
        int(plan["time_exit_bars"]) if "time_exit_bars" in plan else None,
        "",
        _waiting(prior.get("limit")),
        blocked,
        hashlib.sha256(json.dumps(pack, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest(),
    )
