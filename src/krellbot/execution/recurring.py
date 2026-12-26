"""A scheduled buy uses a closed bar's original slot. Never backfill missed exposure."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from krellbot.data.candles import TF_MS
from krellbot.execution.ladder import PROFIT_PENDING, Ladder, progress
from krellbot.execution.timing import HOLDING_AGE_UNKNOWN, LIMIT_WAITING, Timing, timing

# A due installment held while the arm holds a position its own installments did not buy.
HOLDING = "holding"
# The reason of a due installment while the arm's saved progress does not fit
# its plan, and of every bar once its first bar is off the plan's bars: the
# plan file changed under the run (``Installment.changed``).
PLAN_CHANGED = "plan_changed"
# The receipt of a take-profit sale the paper wallet filled (``execution.ladder``).
TAKE_PROFIT = "take_profit"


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
    ladder: Ladder | None = None
    stop_coid: str = ""
    coid: str = ""
    debit: Decimal = Decimal(0)
    # Saved progress names an entry or a completed profit target the plan no
    # longer has, or the arm's first bar is off the plan's bars. The arm buys
    # nothing and sells at no profit target. Its stop, trail and exit go on.
    changed: bool = False
    # A plan's limit model or holding time (``execution.timing``). None for every other plan.
    clock: Timing | None = None

    @property
    def ready(self) -> bool:
        return self.reason == "due"

    @property
    def holdable(self) -> bool:
        """This bar's buy is due, a limit is placed or waiting (``execution.timing``), or only its age holds it."""
        return self.reason in ("due", LIMIT_WAITING, HOLDING_AGE_UNKNOWN)

    def hold(self, reason: str) -> None:
        """Names a hold of new buys found after this bar's buy was decided. Any other bar keeps its reason.

        It cancels a limit placed or waiting on this bar as it holds a due buy,
        and it names the hold in place of a position's unknown age.
        """
        if self.holdable:
            self.reason = reason

    def refuse_sale(self, reason: str) -> None:
        """Names why a sale that took a due buy's place did not happen. Any other bar keeps its reason."""
        if self.reason == PROFIT_PENDING:
            self.reason = reason

    def protected_by(self, stops: list[tuple[str, str, Decimal]]) -> bool:
        """Only the arm's exact resting sell may cover its inventory."""
        if not self.owned:
            return not stops
        return bool(self.stop_coid) and stops == [(self.stop_coid, "sell", self.owned)]

    def finish(self, refusal: str | None) -> dict:
        if self.ready:
            self.reason = refusal or "not_filled"
        outcome = {"filled": "filled", "not_due": "waiting", LIMIT_WAITING: "waiting"}.get(self.reason, "skipped")
        receipt = {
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
        if self.reason in ("filled", TAKE_PROFIT):
            # The order the wallet filled: a buy, or a take-profit sale. The tick
            # journals it from the receipt when the record that should name it
            # was never written.
            receipt["coid"] = self.coid
        return receipt


def _journaled_peak(ladder: object) -> str | None:
    """A journaled trail peak, or None for a damaged record: the wallet's own peak then stands."""
    peak = ladder.get("peak") if isinstance(ladder, dict) else None
    if not isinstance(peak, str):
        return None
    try:
        value = Decimal(peak)
    except InvalidOperation:
        return None
    return peak if value.is_finite() and value >= 0 else None


def previous_installment(wallet: dict, records: list[dict], armed) -> dict:
    """The wallet owns committed spending. The journal advances the clock on skipped slots."""
    previous = dict(wallet.get(armed.arm_id, {}))
    committed = previous.get("bar_ms", -1)
    # The newest bar a later record of this market decided without this arm's
    # plan: a plan it could not run, a pack without one, a close, or the
    # settlement of a buy whose own record was never written.
    undecided = -1
    for tick in reversed(records):
        detail = tick.get("detail")
        if tick.get("kind") != "tick" or not isinstance(detail, dict) or detail.get("mode") != "paper":
            continue
        if tick.get("venue") != armed.venue or tick.get("pack") != armed.pack_id or detail.get("pair") != armed.pair:
            continue
        slot = detail.get("installment")
        if not isinstance(slot, dict) or slot.get("arm_id") != armed.arm_id:
            bar = tick.get("bar_ts")
            if type(bar) is int and bar > undecided:
                undecided = bar
            continue
        if slot["bar_ms"] <= committed:
            break
        if slot["bar_ms"] > previous.get("bar_ms", -1):
            previous.setdefault("anchor_ms", slot["anchor_ms"])
            previous["bar_ms"] = slot["bar_ms"]
            peak = _journaled_peak(slot.get("ladder"))
            ladder = previous.get("ladder", {})
            if isinstance(ladder, dict) and peak is not None:
                # Also for an arm with no receipt of its own: one holding what an earlier arm bought.
                previous["ladder"] = {**ladder, "peak": peak}
            if "limit" in slot and undecided <= slot["bar_ms"]:
                # The limit instruction as the last bar left it (``execution.timing``).
                # A later bar the plan did not decide never kept it waiting.
                previous["limit"] = slot["limit"]
            else:
                previous.pop("limit", None)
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
    execution = pack["execution"]
    schedule = execution["budget_schedule"]
    bar_length = TF_MS[pack["timeframe"]]
    period = schedule["every_bars"] * bar_length
    anchor = prior.get("anchor_ms", bar_ts)
    last = prior.get("bar_ms", anchor - period)
    missed = max(0, (bar_ts - 1 - anchor) // period - (last - anchor) // period)
    cap = min(Decimal(schedule["cap_quote"]), Decimal(armed.starting_cash or 0) * armed.cap / 100)
    allocated = Decimal(prior.get("allocated", "0"))
    ladder = progress(execution, prior, owned)
    # A plan file changed under the run: a new timeframe can put the first bar
    # off the plan's bars, so that no bar ever comes due, and fewer entries or
    # targets can leave saved progress pointing past them.
    off_bars = (bar_ts - anchor) % bar_length != 0
    changed = off_bars or (ladder is not None and not ladder.fits(execution))
    amount = Decimal(schedule["installment_quote"])
    if ladder and not changed:
        amount = amount * execution["entries"][ladder.level]["weight_bps"] / 10000
    budget = min(amount, max(Decimal(0), cap - allocated))
    if bar_ts <= last:
        reason = "already_processed"
    elif off_bars:
        reason = PLAN_CHANGED
    elif (bar_ts - anchor) % period:
        reason = "not_due"
    elif blocked:
        reason = blocked
    elif changed:
        reason = PLAN_CHANGED
    elif inherits_position(owned, allocated):
        reason = HOLDING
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
        changed=changed,
        clock=timing(pack, prior, bar_ts, bar_length, owned, blocked),
    )
