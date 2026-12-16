"""A scheduled buy uses a closed bar's original slot. Never backfill missed exposure."""

from __future__ import annotations

import json
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from krellbot.data.candles import TF_MS
from krellbot.execution.ladder import Ladder, progress
from krellbot.execution.timing import Timing, timing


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
    ladder: Ladder | None = None
    stop_coid: str = ""
    clock: Timing | None = None
    coid: str = ""
    debit: Decimal = Decimal(0)

    @property
    def ready(self) -> bool:
        return self.reason == "due"

    def protected_by(self, stops: list[tuple[str, str, Decimal]]) -> bool:
        """Only the arm's exact resting sell may cover its inventory."""
        if not self.owned:
            return not stops
        return bool(self.stop_coid) and stops == [(self.stop_coid, "sell", self.owned)]

    def finish(self, refusal: str | None) -> dict:
        if self.ready:
            self.reason = refusal or "not_filled"
        outcome = {"filled": "filled", "not_due": "waiting", "limit_waiting": "waiting"}.get(self.reason, "skipped")
        return {
            **({"ladder": self.ladder.receipt()} if self.ladder else {}),
            **(self.clock.receipt(self.reason) if self.clock else {}),
            "version": 1,
            "arm_id": self.arm_id,
            "stop_coid": self.stop_coid,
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


def _receipt(value: dict | None) -> str:
    # Dict equality would treat a boolean or a float as an integer.
    return json.dumps(value, sort_keys=True, allow_nan=False)


def _handoff(wallet: dict, records: list[dict], armed, owned: Decimal) -> dict | None:
    """Recover only facts about the open lot. Never inherit a prior arm's buy instructions."""
    for tick in reversed(records):
        detail = tick.get("detail")
        if (
            tick.get("kind") != "tick"
            or tick.get("venue") != armed.venue
            or tick.get("pack") != armed.pack_id
            or not isinstance(detail, dict)
            or detail.get("mode") != "paper"
            or detail.get("pair") != armed.pair
        ):
            continue
        if (
            detail.get("reason") == "no_candles"
            and tick.get("bar_ts") == 0
            and not detail.keys() & {"installment", "entry_qty", "exit_qty", "stop_qty", "owned_qty_after"}
        ):
            continue
        try:
            # Do not cross a change in quantity or ignore a more recent trade
            # just because an older receipt happens to agree with this wallet.
            if Decimal(detail["owned_qty_after"]) != owned or Decimal(detail["stop_qty"]):
                return None
            bought, sold = Decimal(detail["entry_qty"]), Decimal(detail["exit_qty"])
            if not bought and not sold:
                continue
            slot = detail["installment"]
            owner = slot["arm_id"]
            if (
                not isinstance(owner, str)
                or not owner.isdecimal()
                or not 0 < int(owner) < int(armed.arm_id)
                or _receipt(wallet.get(owner)) != _receipt(slot)
                or type(slot["version"]) is not int
                or slot["version"] != 1
                or type(slot["bar_ms"]) is not int
                or slot["bar_ms"] != tick["bar_ts"]
                or type(slot["anchor_ms"]) is not int
                or not 0 <= slot["anchor_ms"] <= slot["bar_ms"]
                or not slot["stop_coid"]
                or not (
                    (
                        bought > 0
                        and not sold
                        and slot["reason"] == "filled"
                        and detail["entry_coid"] == slot["stop_coid"]
                    )
                    or (sold > 0 and not bought and slot["reason"] == "take_profit")
                )
            ):
                return None
            allocated, cap = Decimal(slot["allocated"]), Decimal(slot["cap"])
            if not allocated.is_finite() or not cap.is_finite() or allocated <= 0 or cap < 0:
                return None
            prior = {key: slot[key] for key in ("allocated", "cap", "anchor_ms", "bar_ms")}
            if "first_buy_ms" in slot:
                opened = slot["first_buy_ms"]
                if type(opened) is not int or not 0 <= opened <= slot["bar_ms"]:
                    return None
                prior["first_buy_ms"] = opened
            if "ladder" in slot:
                ladder = slot["ladder"]
                if any(type(ladder[key]) is not int or ladder[key] < 0 for key in ("completed", "next_level")):
                    return None
                average, peak = Decimal(ladder["average"]), Decimal(ladder["peak"])
                if not average.is_finite() or not peak.is_finite() or average <= 0 or peak < 0:
                    return None
                prior["ladder"] = dict(ladder)
            return prior
        except (KeyError, ValueError, InvalidOperation, TypeError):
            return None
    return None


def previous_installment(wallet: dict, records: list[dict], armed, *, owned: Decimal) -> dict:
    """The wallet owns committed spending. The journal advances the clock on skipped slots."""
    previous = dict(wallet.get(armed.arm_id, {}))
    if owned > 0 and not previous:
        previous = _handoff(wallet, records, armed, owned) or {"schedule_unknown": True}
    committed = previous.get("bar_ms", -1)
    for tick in reversed(records):
        detail = tick.get("detail")
        if tick.get("kind") != "tick" or not isinstance(detail, dict) or detail.get("mode") != "paper":
            continue
        slot = detail.get("installment")
        if (
            not isinstance(slot, dict)
            or slot.get("arm_id") != armed.arm_id
            or tick.get("venue") != armed.venue
            or tick.get("pack") != armed.pack_id
            or detail.get("pair") != armed.pair
        ):
            continue
        if slot["bar_ms"] <= committed:
            break
        if slot["bar_ms"] > previous.get("bar_ms", -1):
            previous.setdefault("anchor_ms", slot["anchor_ms"])
            previous["bar_ms"] = slot["bar_ms"]
            previous["limit"] = slot.get("limit")
            if "ladder" in previous and "ladder" in slot:
                previous["ladder"] = {**previous["ladder"], "peak": slot["ladder"]["peak"]}
        # A protective repair can occur between buys. Trust its journaled
        # identity only when the repair and its own receipt agree.
        if (
            detail.get("no_double_order") is True
            and detail.get("entry_coid")
            and detail["entry_coid"] == slot.get("stop_coid")
        ):
            previous["stop_coid"] = detail["entry_coid"]
            break
        if slot.get("stop_coid") == previous.get("stop_coid"):
            break
    return previous


def installment(armed, pack: dict, prior: dict, *, bar_ts: int, owned: Decimal, blocked: str | None) -> Installment:
    schedule = pack["execution"]["budget_schedule"]
    period = int(schedule["every_bars"]) * TF_MS[pack["timeframe"]]
    anchor = prior.get("anchor_ms", bar_ts)
    last = prior.get("bar_ms", anchor - period)
    missed = max(0, (bar_ts - 1 - anchor) // period - (last - anchor) // period)
    cap = min(Decimal(schedule["cap_quote"]), Decimal(armed.starting_cash or 0) * armed.cap / 100)
    if "cap" in prior:
        cap = min(cap, Decimal(prior["cap"]))
    allocated = Decimal(prior.get("allocated", "0"))
    if prior.get("schedule_unknown"):
        blocked = blocked or "schedule_unknown"
    if owned and prior.get("ladder", {}).get("completed"):
        # A revision may shorten or remove the target list. The partial
        # sale still holds additions to this position until it is flat.
        blocked = blocked or "scaling_out"
    ladder = progress(pack["execution"], prior, owned)
    amount = Decimal(schedule["installment_quote"])
    if ladder:
        # A newly confirmed revision can have fewer entry levels.
        if ladder.level >= ladder.count:
            ladder.level = 0
        amount = amount * int(pack["execution"]["entries"][ladder.level]["weight_bps"]) / 10000
    budget = min(amount, max(Decimal(0), cap - allocated))
    if bar_ts <= last:
        reason = "already_processed"
    elif (bar_ts - anchor) % period:
        reason = "not_due"
    elif blocked:
        reason = blocked
    elif budget == 0:
        reason = "cap_reached"
    else:
        reason = "due"
    return Installment(
        armed.arm_id,
        armed.pair,
        owned,
        anchor,
        bar_ts,
        period,
        missed,
        cap,
        allocated,
        budget,
        reason,
        ladder,
        prior.get("stop_coid", "") if owned else "",
        timing(pack["execution"], prior, bar_ts, TF_MS[pack["timeframe"]], owned, blocked),
    )
