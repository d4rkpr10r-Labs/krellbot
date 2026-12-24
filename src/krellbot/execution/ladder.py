"""Scaled buys and profit exits for closed-bar paper schedules. Decimal quantities only."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import ROUND_DOWN, Decimal

from krellbot.pack.model import Target


@dataclass
class Ladder:
    level: int
    count: int
    average: Decimal
    completed: int
    peak: Decimal
    trailing_price: Decimal | None = None
    # The stop for what stays owned after this bar's profit sale.
    stop: Decimal | None = None
    sell: Decimal = Decimal(0)
    minimum: Decimal = Decimal(0)
    targets: list[int] = field(default_factory=list)
    filled: list[int] = field(default_factory=list)
    bought_at_level: int | None = None

    def receipt(self) -> dict:
        return {
            "next_level": self.level,
            "entry_filled": self.bought_at_level,
            "average": format(self.average, "f"),
            "peak": format(self.peak, "f"),
            "completed": self.completed,
            "targets_filled": self.filled,
        }

    def buy(self, *, owned: Decimal, qty: Decimal, price: Decimal) -> None:
        self.average = (self.average * owned + price * qty) / (owned + qty)
        self.bought_at_level = self.level + 1
        self.level = (self.level + 1) % self.count

    def complete(self) -> None:
        self.completed += len(self.targets)
        self.filled = self.targets

    def evaluate(self, order, plan, latest, target: Target, rules, exit_price: Decimal | None) -> Target:
        """Signal exits precede profit targets. Continuing protection precedes new buys."""
        if target.reason == "exit" or order.reason == "already_processed":
            return target

        def hold(reason: str) -> None:
            # Says why a due installment buys nothing. Any other bar keeps its reason.
            if order.ready:
                order.reason = reason

        owned = order.owned
        if owned and self.average <= 0 and plan.get("take_profits"):
            # A re-arm with an existing position may lack its original basis.
            hold("basis_unknown")
            return target
        rows = plan.get("take_profits", [])
        remaining = rows[self.completed :]
        if owned and self.completed and remaining:
            hold("scaling_out")
        trailing = plan.get("trailing_stop_bps")
        if trailing:
            self.peak = max(self.peak, Decimal(str(latest.high if owned else latest.close)))
            stop = self.peak * (10000 - trailing) / 10000
            self.trailing_price = max(target.stop_price or Decimal(0), stop)
            if target.long:
                target = Target(True, self.trailing_price, "entry")
        # The signal's own stop, or the trail where it is higher.
        self.stop = self.trailing_price if trailing else target.stop_price
        if target.long and target.stop_price >= Decimal(str(latest.close)):
            # Units bought now would rest under a stop the next bar can reach at once.
            hold("stop_at_or_above_close")
        if not owned or not remaining or rules is None:
            return target
        crossed = []
        for row in remaining:
            threshold = self.average * (10000 + row["gain_bps"]) / 10000
            if Decimal(str(latest.close)) < threshold:
                break
            if exit_price is None or exit_price < threshold:
                hold("profit_price_not_met")
                break
            crossed.append(row)
            self.minimum = threshold
        if not crossed:
            return target
        # All crossed levels share one sale. The last level sweeps rounding dust.
        quantity = owned
        if len(crossed) < len(remaining):
            fraction = Decimal(sum(row["weight_bps"] for row in crossed)) / sum(row["weight_bps"] for row in remaining)
            quantity = (owned * fraction).quantize(Decimal(1).scaleb(-rules.lot_decimals), rounding=ROUND_DOWN)
        rest = owned - quantity
        if (
            quantity <= 0
            or quantity < rules.ordermin
            or quantity * self.minimum < rules.costmin
            or (rest and (rest < rules.ordermin or rest * self.minimum < rules.costmin))
        ):
            hold("profit_below_minimum")
            return target
        self.sell = quantity
        self.targets = list(range(self.completed + 1, self.completed + len(crossed) + 1))
        order.reason = "profit_pending"
        return Target(False, None, "exit")


def progress(plan: dict, prior: dict, owned: Decimal) -> Ladder | None:
    entries = plan["entries"]
    if len(entries) == 1 and not plan.get("take_profits") and not plan.get("trailing_stop_bps"):
        return None
    previous = prior.get("ladder", {}) if owned else {}
    return Ladder(
        int(previous.get("next_level", 0)),
        len(entries),
        Decimal(previous.get("average", "0")),
        int(previous.get("completed", 0)),
        Decimal(previous.get("peak", "0")),
    )
