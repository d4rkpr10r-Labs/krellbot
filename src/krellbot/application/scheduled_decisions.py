"""Read a paper-only receipt window for an execution plan the single-buy replay cannot model."""

import hashlib
import json
import re
from decimal import Decimal

from krellbot.application.comparison_refusals import RULES
from krellbot.data import TF_MS

_DESCRIPTIONS = {
    **RULES,
    "filled": "A scheduled buy filled. Its allocation counts toward this arm's cap.",
    "not_due": "This bar was between scheduled installments.",
    "flat": "The entry signal did not fire.",
    "warmup": "The signal needed more candle history.",
    "exit": "The exit rule took priority over a new buy.",
    "take_profit": "The scheduled profit target sold units.",
    "time_exit": "The maximum holding time triggered an exit decision.",
    "frozen": "The entry freeze held the scheduled buy.",
    "freeze_changed": "The freeze state changed after this limit was placed.",
    "pause_changed": "The entry hold changed after this limit was placed.",
    "paused": "New buys were paused or the run was stopped.",
    "license": "The license gate held this buy.",
    "reconciliation": "Outstanding orders or uncertain ownership prevented this buy.",
    "protection": "An existing stop or a protection repair prevented a new buy.",
    "protection_mismatch": "The resting stop could not be matched to the owned quantity.",
    "cap_reached": "No allocation remained under the schedule or arm cap.",
    "budget_exceeded": "The price and fees would exceed the installment budget.",
    "already_processed": "This installment was already processed.",
    "not_filled": "The due order has no confirmed fill. The cause is unknown.",
    "holding_age_unknown": "The time of the first buy could not be established.",
    "limit_waiting": "The limit remains open. No fill was recorded on this bar.",
    "limit_cancelled": "The limit was cancelled without a fill.",
    "limit_expired": "The limit reached its deadline without a fill.",
    "limit_price_exceeded": "The execution quote exceeded the buy limit.",
    "basis_unknown": "The cost basis for the profit target was unavailable.",
    "scaling_out": "The remaining position is reserved for later profit exits.",
    "profit_price_not_met": "The execution price did not meet the profit target.",
    "profit_below_minimum": "The scaled sale or remaining quantity fell below the venue minimum.",
    "profit_pending": "The profit exit is awaiting a confirmed fill.",
}
_ORDINARY = {"flat", "warmup", "exit", "time_exit", "take_profit", "filled", "limit_waiting", "not_due", "not_filled"}


def _number(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,64}(?:\.[0-9]{1,64})?(?:[Ee][+-]?[0-9]{1,2})?", value):
        raise ValueError
    return Decimal(value)


def _receipt(tick, stamp, armed, plan, exit_gate):
    detail = tick["detail"]
    slot = detail["installment"]
    reason = slot["reason"]
    outcome = {"filled": "filled", "not_due": "waiting", "limit_waiting": "waiting"}.get(reason, "skipped")
    signal = slot.get("signal", detail["reason"])
    missed = slot["missed_slots"]
    deadline = slot.get("limit", {}).get("expires_ms")
    cap, allocated = _number(slot["cap"]), _number(slot["allocated"])
    debit, budget = _number(slot["debit"]), _number(slot["budget"])
    entry, sale, stop = (_number(detail[k]) for k in ("entry_qty", "exit_qty", "stop_qty"))
    schedule = plan["execution"]["budget_schedule"]
    if (
        not armed.arm_id
        or slot["arm_id"] != armed.arm_id
        or detail["mode"] != "paper"
        or type(slot["version"]) is not int
        or slot["version"] != 1
        or type(slot["bar_ms"]) is not int
        or slot["bar_ms"] != stamp
        or stamp > 8_640_000_000_000_000
        or slot["period_ms"] != schedule["every_bars"] * TF_MS[plan["timeframe"]]
        or type(missed) is not int
        or not 0 <= missed <= 2**53 - 1
        or (deadline is not None and (type(deadline) is not int or not 0 < deadline <= 8_640_000_000_000_000))
        or signal not in ("warmup", "flat", "entry", "exit")
        or reason not in _DESCRIPTIONS
        or reason in ("entry_not_funded", "stop_bar", "unknown")
        or slot["outcome"] != outcome
        or cap != min(Decimal(schedule["cap_quote"]), (armed.starting_cash or Decimal(0)) * armed.cap / 100)
        or allocated > cap
        or (reason == "filled" and not 0 < debit <= budget <= allocated)
        or (reason != "filled" and debit != 0)
        or (reason == "limit_expired" and (deadline is None or deadline > stamp))
        or (reason == "filled") != (entry > 0)
        or (reason == "take_profit" and not sale)
    ):
        raise ValueError
    # A held sale can occur between buy slots. An explicit exit blocker
    # takes priority over an incidental "not_due" installment status.
    if (
        detail["reason"] == "exit"
        and not sale
        and _number(detail["owned_qty_after"]) > 0
        and (gate := exit_gate(detail))
    ):
        reason = gate[1]
        if reason not in RULES or reason in ("entry_not_funded", "stop_bar", "unknown"):
            raise ValueError
    return {
        "bar_ts": stamp,
        "signal": signal,
        "reason": reason,
        "blocked": reason not in _ORDINARY,
        "entry_qty": str(entry),
        "exit_qty": str(sale),
        "stop_qty": str(stop),
        "cap": str(cap),
        "allocated": str(allocated),
        "missed_slots": missed,
        "deadline_ms": deadline,
    }


def project(ticks, armed, plan, page, *, exit_gate):
    rows = []
    for stamp, records in sorted(ticks.items()):
        try:
            (tick,) = records
            rows.append(_receipt(tick, stamp, armed, plan, exit_gate))
        except (TypeError, KeyError, AttributeError, ArithmeticError, ValueError):
            continue
    unknown = len(ticks) - len(rows)
    identity = json.dumps([armed.arm_id, armed.pack_sha256, rows, unknown], sort_keys=True, separators=(",", ":"))
    start = page.start
    if start is None:
        focus = next((i for i, r in enumerate(rows) if r["blocked"]), max(0, len(rows) - 1))
        start = max(0, focus - page.limit // 2)
    rules = {r["reason"]: _DESCRIPTIONS[r["reason"]] for r in rows}
    return {
        "version": "1",
        "identity": hashlib.sha256(identity.encode()).hexdigest(),
        "start": start,
        "rows": rows[start : start + page.limit],
        "unknown": unknown,
        "rules": rules,
        "index": [{k: r[k] for k in ("bar_ts", "reason", "blocked")} for r in rows],
    }
