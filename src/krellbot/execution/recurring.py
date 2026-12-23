"""A scheduled buy uses a closed bar's original slot. Never backfill missed exposure."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from krellbot.data.candles import TF_MS

# A due installment held while the arm holds a position its own installments did not buy.
HOLDING = "holding"


def inherits_position(owned: Decimal, allocated: Decimal) -> bool:
    """True when the arm holds a position that none of its own installments bought.

    The budget belongs to the arm number (``Installment.arm_id``). An applied
    revision, a stop and a start while holding, or a plan armed over a v1
    run's position makes a new arm that owns what the strategy holds, with
    nothing allocated yet. Like a v1 entry, its first installment waits until
    the strategy is flat. Once it has bought, later installments add to the
    position its own installments built.
    """
    return owned > 0 and allocated <= 0


@dataclass
class Installment:
    arm_id: str
    pair: str
    owned: Decimal
    anchor: int
    bar_ts: int
    step_ms: int
    missed: int
    cap: Decimal
    allocated: Decimal
    budget: Decimal
    reason: str
    coid: str = ""
    debit: Decimal = Decimal(0)

    @property
    def ready(self) -> bool:
        return self.reason == "due"

    def finish(self, refusal: str | None) -> dict:
        if self.ready:
            self.reason = refusal or "not_filled"
        outcome = {"filled": "filled", "not_due": "waiting"}.get(self.reason, "skipped")
        receipt = {
            "version": 1,
            "arm_id": self.arm_id,
            "anchor_ms": self.anchor,
            "bar_ms": self.bar_ts,
            "period_ms": self.step_ms,
            "missed_slots": self.missed,
            "outcome": outcome,
            "reason": self.reason,
            "budget": format(self.budget, "f"),
            "cap": format(self.cap, "f"),
            "allocated": format(self.allocated, "f"),
            "debit": format(self.debit, "f"),
        }
        if self.reason == "filled":
            # The order the wallet filled. The tick journals it from the receipt
            # when the record that should name it was never written.
            receipt["coid"] = self.coid
        return receipt


def previous_installment(wallet: dict, records: list[dict], arm_id: str) -> dict:
    """The wallet owns committed spending. The journal advances the clock on skipped slots."""
    previous = dict(wallet.get(arm_id, {}))
    for tick in reversed(records):
        detail = tick.get("detail")
        if tick.get("kind") != "tick" or not isinstance(detail, dict) or detail.get("mode") != "paper":
            continue
        slot = detail.get("installment")
        if not isinstance(slot, dict) or slot.get("arm_id") != arm_id:
            continue
        if slot["bar_ms"] > previous.get("bar_ms", -1):
            previous.setdefault("anchor_ms", slot["anchor_ms"])
            previous["bar_ms"] = slot["bar_ms"]
        break
    return previous


def installment(armed, pack: dict, prior: dict, *, bar_ts: int, owned: Decimal, blocked: str | None) -> Installment:
    schedule = pack["execution"]["budget_schedule"]
    period = schedule["every_bars"] * TF_MS[pack["timeframe"]]
    anchor = prior.get("anchor_ms", bar_ts)
    last = prior.get("bar_ms", anchor - period)
    missed = max(0, (bar_ts - 1 - anchor) // period - (last - anchor) // period)
    cap = min(Decimal(schedule["cap_quote"]), Decimal(armed.starting_cash or 0) * armed.cap / 100)
    allocated = Decimal(prior.get("allocated", "0"))
    budget = min(Decimal(schedule["installment_quote"]), max(Decimal(0), cap - allocated))
    if bar_ts <= last:
        reason = "already_processed"
    elif (bar_ts - anchor) % period:
        reason = "not_due"
    elif blocked:
        reason = blocked
    elif inherits_position(owned, allocated):
        reason = HOLDING
    elif budget == 0:
        reason = "cap_reached"
    else:
        reason = "due"
    return Installment(armed.arm_id, armed.pair, owned, anchor, bar_ts, period, missed, cap, allocated, budget, reason)
