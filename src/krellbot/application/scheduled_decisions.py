"""Read a paper-only receipt window for an execution plan the single-buy replay cannot model."""

import hashlib
import json
import re
from decimal import Decimal

from krellbot.application.comparison_refusals import PAPER_RULE_HOLDS, RULES, paper_rule_hold
from krellbot.data import TF_MS
from krellbot.execution.recurring import previous_installment

_DESCRIPTIONS = {
    **RULES,
    "filled": "A scheduled buy filled. Its allocation counts toward this arm's cap.",
    "not_due": "This bar was between scheduled installments.",
    "flat": "The entry signal did not fire.",
    "warmup": "The signal needed more candle history.",
    "exit": "The exit rule took priority over a new buy.",
    "take_profit": "The scheduled profit target sold units.",
    "time_exit": "The maximum holding time triggered an exit decision.",
    "frozen": "The entry freeze held the scheduled buy. Check the recorded freeze and this installment’s due time.",
    "freeze_changed": "The freeze state changed after this limit was placed. Check the freeze history since limit placement.",
    "pause_changed": "The entry hold changed after this limit was placed. Check the pause history since limit placement.",
    "paused": "New buys were paused or the run was stopped. Check the run status and last pause or stop command.",
    "license": "The license gate held this buy. Check the license status for this run.",
    "reconciliation": "Outstanding orders or uncertain ownership prevented this buy. Check open orders and holdings attribution.",
    "protection": "An existing stop or a protection repair prevented a new buy. Check the resting stop and any repair receipts.",
    "protection_mismatch": "The resting stop could not be matched to the owned quantity. Check the stop size against attributed holdings.",
    "schedule_unknown": "Prior spending could not be verified. Check the wallet and journal receipts for the held position.",
    "cap_reached": "No allocation remained under the schedule or arm cap. Check cumulative allocation against both caps.",
    "budget_exceeded": "The price and fees would exceed the installment budget. Check the installment amount against price and fees.",
    "already_processed": "This installment was already processed. Check the prior receipt for this slot.",
    "not_filled": "The due order has no confirmed fill. The cause is unknown.",
    "holding_age_unknown": "The time of the first buy could not be established. Check whether the first entry has a dated fill.",
    "limit_waiting": "The limit remains open. No fill was recorded on this bar.",
    "limit_cancelled": "The limit was cancelled without a fill. Check the time in force and cancellation bar.",
    "limit_expired": "The limit reached its deadline without a fill. Check the limit deadline against observed bars.",
    "limit_price_exceeded": "The execution quote exceeded the buy limit. Check the modeled purchase price against the limit.",
    "basis_unknown": "The cost basis for the profit target was unavailable. Check the original buys and their costs.",
    "scaling_out": "A partial sale held additions until the position is flat. Check the remaining quantity and exit rules.",
    "profit_price_not_met": "The execution price did not meet the profit target. Check the modeled sale price against the target.",
    "profit_below_minimum": "The scaled sale or remaining quantity fell below the venue minimum. Check both portions against the instrument minimum.",
    "profit_pending": "The profit exit is awaiting a confirmed fill. Check the outstanding sale receipt.",
}
_ORDINARY = {"flat", "warmup", "exit", "time_exit", "take_profit", "filled", "limit_waiting", "not_due", "not_filled"}


def _number(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,64}(?:\.[0-9]{1,64})?(?:[Ee][+-]?[0-9]{1,2})?", value):
        raise ValueError
    return Decimal(value)


def _carried_budget(history, wallet, armed):
    """Replay the handoff check exactly once, before the first receipt of this arm."""
    if not isinstance(wallet, dict):
        return None
    for i, record in enumerate(history):
        detail = record.get("detail")
        slot = detail.get("installment") if isinstance(detail, dict) else None
        if not isinstance(slot, dict) or slot.get("arm_id") != armed.arm_id:
            continue
        if (
            record.get("kind") != "tick"
            or record.get("venue") != armed.venue
            or record.get("pack") != armed.pack_id
            or detail.get("pair") != armed.pair
            or detail.get("mode") != "paper"
        ):
            continue
        try:
            # A later buy on this arm may already have its own wallet slot.
            # That slot did not exist when the position was transferred.
            held = _number(detail["owned_qty_after"]) + _number(detail["exit_qty"]) - _number(detail["entry_qty"])
            if held <= 0 or _number(detail["stop_qty"]):
                return None
            earlier = {key: value for key, value in wallet.items() if key != armed.arm_id}
            prior = previous_installment(earlier, history[:i], armed, owned=held)
            return _number(prior["cap"]), _number(prior["allocated"])
        except (KeyError, ValueError, TypeError, ArithmeticError, AttributeError, RecursionError):
            return None
    return None


def _receipt(tick, stamp, armed, plan, exit_gate, carried):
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
    configured = min(Decimal(schedule["cap_quote"]), (armed.starting_cash or Decimal(0)) * armed.cap / 100)
    transfer = {}
    # An earlier gate (e.g. freeze) can win over "schedule_unknown".
    # Zero charged on this arm cannot prove zero spent on an open lot.
    unknown = not allocated and bool(sale or _number(detail["owned_qty_after"]))
    if carried and reason != "schedule_unknown":
        prior_cap, prior_spent = carried
        if (
            cap != min(configured, prior_cap)
            or allocated < prior_spent + (budget if entry else 0)
            or (allocated > cap and (allocated != prior_spent or entry or budget))
        ):
            raise ValueError
        if prior_cap != configured or allocated > cap:
            transfer = {"carried_cap": str(prior_cap), "carried_allocated": str(prior_spent)}
    elif cap != configured or allocated > cap:
        raise ValueError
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
        or reason in PAPER_RULE_HOLDS
        or reason not in _DESCRIPTIONS
        or reason in ("entry_not_funded", "stop_bar", "unknown")
        or slot["outcome"] != outcome
        or (reason == "schedule_unknown" and (allocated or sale or not _number(detail["owned_qty_after"])))
        or (reason == "filled" and not 0 < debit <= budget <= allocated)
        or (reason != "filled" and debit != 0)
        or (reason == "limit_expired" and (deadline is None or deadline > stamp))
        or (reason == "filled") != (entry > 0)
        or (reason == "take_profit" and not sale)
    ):
        raise ValueError
    if reason == "paused":
        reason = paper_rule_hold(detail) or reason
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
        "allocated": None if unknown else str(allocated),
        **({"allocation_unknown": True} if unknown else {}),
        **transfer,
        "missed_slots": missed,
        "deadline_ms": deadline,
    }


def project(ticks, armed, plan, page, *, exit_gate, history, wallet):
    carried = _carried_budget(history, wallet, armed)
    rows = []
    committed = False
    for stamp, records in sorted(ticks.items()):
        try:
            (tick,) = records
            row = _receipt(tick, stamp, armed, plan, exit_gate, carried)
            if carried:
                # Only a new buy or a partial sale commits the inherited
                # budget to this arm. Otherwise it ends with the old lot.
                committed = committed or row["reason"] in ("filled", "take_profit")
                if not committed and not _number(tick["detail"]["owned_qty_after"]):
                    carried = None
            rows.append(row)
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
