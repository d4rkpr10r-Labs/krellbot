"""A bounded paper limit checks closed prices. No price path is inferred between ticks."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from krellbot.pack.model import Target


@dataclass
class Timing:
    bar_ms: int
    step: int
    opened: int | None
    holding_bars: int | None
    signal: str
    limit: dict | None
    blocked: str | None

    def receipt(self, outcome: str) -> dict:
        details = {"signal": self.signal}
        if self.holding_bars is not None:
            first = self.opened
            if first is None and outcome == "filled":
                first = self.bar_ms
            details["first_buy_ms"] = first
            details["time_exit_ms"] = first + self.holding_bars * self.step if first is not None else None
        if self.limit:
            state = {
                "limit_waiting": "waiting",
                "limit_expired": "expired",
                "filled": "filled",
            }.get(outcome, "cancelled")
            details["limit"] = {**self.limit, "state": state}
        return details

    def evaluate(
        self,
        order,
        row,
        target: Target,
        modeled: Decimal | None,
        stop: Decimal | None,
        *,
        freeze_generation: int,
        hold_generation: int,
    ) -> Target:
        """A time exit preempts all new exposure. An exit or safety hold cancels an open bid."""
        self.signal = target.reason
        if target.reason == "exit" or order.reason == "already_processed":
            return target
        if self.holding_bars is not None and order.owned:
            if self.opened is None:
                order.reason = "holding_age_unknown"
                return target
            if self.bar_ms >= self.opened + self.step * self.holding_bars:
                order.reason = "time_exit"
                return Target(False, None, "exit")
        if row["order_type"] != "limit" or not (self.limit or order.ready):
            return target
        if not self.limit:
            self.limit = {
                "placed_ms": self.bar_ms,
                "price": row["limit_price"],
                "duration": row["time_in_force"],
                "freeze_generation": freeze_generation,
                "hold_generation": hold_generation,
            }
        placed = self.limit["placed_ms"]
        tif = row["time_in_force"]
        deadline = placed + self.step * int(row.get("timeout_bars", 0)) if tif == "gtd" else None
        self.limit["expires_ms"] = deadline
        if self.blocked and self.blocked != "flat":
            order.reason = self.blocked
        elif self.limit.get("freeze_generation") != freeze_generation:
            order.reason = "freeze_changed"
        elif self.limit.get("hold_generation") != hold_generation:
            order.reason = "pause_changed"
        elif order.budget <= 0:
            order.reason = "cap_reached"
        elif self.limit["price"] != row["limit_price"] or placed > self.bar_ms:
            order.reason = "limit_cancelled"
        elif deadline is not None and self.bar_ms > deadline:
            order.reason = "limit_expired"
        elif modeled is not None and modeled <= Decimal(row["limit_price"]) and stop is not None:
            order.reason = "due"
            return Target(True, stop, "entry")
        elif tif in ("ioc", "fok"):
            order.reason = "limit_cancelled"
        elif self.bar_ms == deadline:
            order.reason = "limit_expired"
        else:
            order.reason = "limit_waiting"
        return target


def timing(plan, prior, bar_ts, step, owned, blocked):
    if "limit_model" not in plan and "time_exit_bars" not in plan:
        return None
    limit = prior.get("limit")
    return Timing(
        bar_ts,
        step,
        prior.get("first_buy_ms") if owned else None,
        int(plan["time_exit_bars"]) if "time_exit_bars" in plan else None,
        "",
        dict(limit) if limit and limit.get("state") == "waiting" else None,
        blocked,
    )
