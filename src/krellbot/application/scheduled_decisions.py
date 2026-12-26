"""What a recurring-buy paper plan did on each bar, read from its own schedule receipts (V-10). Read-only.

The replay cannot model a schedule (``paper_replay_compare.CODE_SCHEDULED``), so a paged comparison of one lists
the arm's paper ticks instead, one row per bar the run evaluated since it was armed, from the schedule receipt
each tick journaled (``detail.installment``, written by ``execution.recurring.Installment.finish``). Each row reads
as one of:

  * ``bought``: the scheduled buy filled.
  * ``sold``: the run sold on this bar: at a profit target, when the plan's holding time ran out, on the
    strategy's exit, or by its protective stop. The code still says why no buy was made.
  * ``waited``: no buy was due, the strategy's signal did not call for one, or a limit buy is still waiting.
  * ``blocked``: a rule or gate the receipt names held the buy, or the tick named what held a sale the record
    shows was due: the strategy's exit, the plan's holding time, or a profit target on a bar a buy was due. A
    profit sale decided and then held on a bar no buy was due leaves no trace in the receipt: that bar reads
    ``waited``, not due.
  * ``unknown``: the record cannot tell. More than one tick on the bar, no receipt, another arm's receipt, a
    receipt that cannot be read or does not add up, or a reason this build does not know; and a buy or sale that
    was due but that the record shows neither made nor held. A row is ``unknown`` exactly when its code is.

A tick that finds its bar already decided (``already_processed``) shows that an earlier check of the bar bought or
sold and the record of it was lost. The run journals that fill later from the paper wallet's receipt (a
``reconciled`` record, ``run._journal_unrecorded_installment``). When exactly one such receipt of this arm checks
out, the bar reads from it and says it was recorded late; otherwise it is unknown. A bar that has only such a
record, because the next tick was of a later bar, reads from it too.

Every code has one sentence: the comparison's own (``CODE_TEXT``) where it means the same for a scheduled buy,
else this module's (``SCHEDULE_TEXT``). A code this build does not know reads ``unknown`` and is never echoed. A
protection hold adds the armed settings behind it only when its tick recorded that it checked exactly them, as on
the comparison. Amounts are the tick's own Decimal strings, written out in full.

The answer stays bounded however long the run has been armed: counts by outcome and by code (one per code this
build knows, and ``unknown``), and one page of at most ``page.limit`` rows of those that ``code`` selects.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from decimal import Decimal

from krellbot.application.comparison_refusals import UNKNOWN, VERSION
from krellbot.application.paper_replay_compare import (
    _DECISIONS,
    _GATE_FIELDS,
    _PROTECTION_EVIDENCE,
    _PROTECTION_RULES,
    CODE_TEXT,
    FIELD_CODES,
    GATE_TEXT,
    REASON_TEXT,
    SETTINGS_UNKNOWN,
    UNKNOWN_CODE_TEXT,
    ComparisonPage,
    _exact,
    _exit_gate,
    _run_tick,
    _settings,
)
from krellbot.data import TF_MS

# Read-only imports from risk paths: the reasons a schedule receipt records, and the digest a tick records for the
# protection rules it checked.
from krellbot.execution.ladder import PROFIT_PENDING
from krellbot.execution.recurring import HOLDING, PLAN_CHANGED, TAKE_PROFIT
from krellbot.execution.timing import (
    FREEZE_CHANGED,
    HOLDING_AGE_UNKNOWN,
    LIMIT_CANCELLED,
    LIMIT_EXPIRED,
    LIMIT_MISMATCH,
    LIMIT_WAITING,
    PAUSE_CHANGED,
    TIME_EXIT,
)
from krellbot.run import RECONCILED_REASON
from krellbot.run.protections import protection_ref

BOUGHT = "bought"
SOLD = "sold"
WAITED = "waited"
BLOCKED = "blocked"
OUTCOMES = (BOUGHT, SOLD, WAITED, BLOCKED, UNKNOWN)
LABEL = "This run's own paper records, simulated on this machine: not live results and not market performance."

# The sentence of each reason only a schedule receipt records, or that means something else for a scheduled buy.
# tests/test_scheduled_decisions.py reads every reason the engine can record from its source and pins one each.
SCHEDULE_TEXT: dict[str, str] = {
    # What the plan did, or why no buy was due.
    "filled": "The scheduled buy filled, and its budget counts toward the plan's cap.",
    TAKE_PROFIT: "A profit target was reached, so the plan sold part or all of what the run held.",
    TIME_EXIT: "The plan's holding time ran out on this bar, so what the run held was due to be sold.",
    "not_due": "This bar fell between the plan's scheduled buys.",
    "already_processed": (
        "An earlier check of this bar bought or sold, and its record was lost, so what the plan did on this bar is "
        "unknown."
    ),
    "flat": "The strategy's entry signal did not call for a buy on this bar, so the plan did not buy.",
    "warmup": "The strategy's indicators needed more candles before they could decide, so the plan did not buy.",
    "exit": "The strategy signalled an exit on this bar, so the plan did not buy.",
    LIMIT_WAITING: "The plan's limit buy is waiting for a price at or under its limit.",
    "not_filled": (
        "The scheduled buy was due and no rule recorded a hold, but no fill was recorded, so why it did not buy "
        "is unknown."
    ),
    PROFIT_PENDING: "A profit target was reached, so its sale took the place of this bar's buy.",
    # The plan's own rules.
    HOLDING: (
        "The run holds a position its own scheduled buys did not make, so the plan's first buy waits until the run "
        "is flat."
    ),
    "cap_reached": (
        "Nothing was left of the plan's budget, the lesser of its total cap and the run's starting cash times its "
        "risk cap, so no buy was made."
    ),
    PLAN_CHANGED: (
        "The plan read on this bar did not match this run's saved progress or its waiting limit buy, so the plan "
        "bought nothing and sold at no profit target."
    ),
    LIMIT_EXPIRED: "The plan's limit buy reached its last bar without a fill, so it ended.",
    LIMIT_CANCELLED: "The plan's immediate limit buy did not fill at its price on this bar, so it was cancelled.",
    LIMIT_MISMATCH: "The waiting limit buy on record is not the one the plan places, so it was cancelled.",
    FREEZE_CHANGED: "The entry freeze changed after the plan's limit buy was placed, so it was cancelled.",
    PAUSE_CHANGED: "A pause or a close changed after the plan's limit buy was placed, so it was cancelled.",
    HOLDING_AGE_UNKNOWN: (
        "The records do not date the first buy of what the run holds, so the plan held its buy rather than date the "
        "position from this bar."
    ),
    "basis_unknown": (
        "The average price of what the run holds is not known, so the plan held its buy and sold at no profit target."
    ),
    "scaling_out": "The plan has begun selling at its profit targets, so it buys nothing more until those sales end.",
    "stop_at_or_above_close": "The stop for a new buy was at or above the bar's close, so the plan did not buy.",
    "profit_price_not_met": (
        "The price the paper wallet would sell at was below the plan's profit target, so nothing was sold at it and "
        "the plan bought nothing."
    ),
    "profit_below_minimum": (
        "The profit sale, or what it would leave held, was below the market's minimum size or value, so nothing was "
        "sold at the target and the plan bought nothing."
    ),
    "limit_price_exceeded": "The paper wallet's buy price was above the plan's limit, so nothing was bought.",
    "budget_exceeded": "The price and fee came to more than this buy's budget, so nothing was bought.",
    # The run's gates, as a scheduled buy records them.
    "frozen": "New buys were frozen (the kill switch, or a loss limit that engages it), so the plan bought nothing.",
    "paused": (
        "New buys were paused (Pause new buys, or the hold after Close position), or a pause changed while this bar "
        "was decided, so the plan bought nothing."
    ),
    "stopped": "The run was stopped or replaced while this bar was decided, so the plan bought nothing.",
    "license": GATE_TEXT["license"],
    "reconciliation": (
        "An unresolved order, holdings that could not be attributed, or a sale not linked to an order held new buys."
    ),
    "protection": (
        "The run's protective stop filled on this bar, or the stop had to be placed or repaired, so the plan bought "
        "nothing."
    ),
    # A code the comparison reads too, in what it means for a scheduled buy.
    "insufficient_cash": "The paper wallet's cash was below this buy's budget, so nothing was bought.",
}
# Every reason a receipt can record in this build: its own, and the tick's holds and refusals it carries.
KNOWN = frozenset(SCHEDULE_TEXT).union(*FIELD_CODES.values())
# The reasons that are not a hold. Any other known reason is ``blocked``. A sale the record shows was due reads
# ``sold`` when it was made, else the hold its tick recorded, else unknown.
_OUTCOME = {
    "filled": BOUGHT,
    TAKE_PROFIT: SOLD,
    "not_due": WAITED,
    "flat": WAITED,
    "warmup": WAITED,
    "exit": WAITED,
    LIMIT_WAITING: WAITED,
    TIME_EXIT: UNKNOWN,
    "not_filled": UNKNOWN,
    PROFIT_PENDING: UNKNOWN,
    "already_processed": UNKNOWN,
}
# The receipt's own ``outcome`` for its reason, as ``Installment.finish`` records it.
_RECORDED = {"filled": "filled", "not_due": "waiting", LIMIT_WAITING: "waiting"}
_LIMITS = frozenset({LIMIT_WAITING, LIMIT_EXPIRED, LIMIT_CANCELLED})
# Why a row is unknown when its record cannot be read as this arm's receipt.
UNKNOWN_TEXT = {
    "already_processed": SCHEDULE_TEXT["already_processed"],
    "duplicate_ticks": REASON_TEXT["duplicate_ticks"],
    "no_receipt": "This tick recorded no schedule receipt, so what the plan did on this bar is unknown.",
    "other_arm": "This bar's schedule receipt names another arm of this strategy, so it does not show what this run did.",
    "unreadable": (
        "This bar's schedule receipt cannot be read, or its numbers do not add up, so what the plan did on this bar "
        "is unknown."
    ),
    "unknown_code": (
        "This version of Krellbot does not know the reason this receipt records, so whether the plan bought, waited "
        "or was held is unknown."
    ),
}
SALE_UNKNOWN = (
    "A sale was due, but neither a sale nor anything holding it was recorded, so why nothing sold is unknown."
)
RECORDED_LATE = (
    "The tick's own record of it was lost, so this is read from the record the run wrote later from the paper "
    "wallet's receipt."
)
# An amount as a tick writes one (``str`` or ``format(value, "f")`` of a Decimal): never negative, and bounded (no
# exponent above 9), so writing it out in full stays short.
_AMOUNT = re.compile(r"[0-9]{1,40}(?:\.[0-9]{1,40})?(?:[Ee](?:-[0-9]{1,2}|\+?[0-9]))?")
# The latest time a browser's Date can hold.
_LAST_MS = 8_640_000_000_000_000
_AMOUNTS = ("bought", "sold", "stop_sold", "spent", "allocated", "cap")


@dataclass(frozen=True)
class _Terms:
    """What the armed pack and record set for every receipt of this arm."""

    arm_id: str | None
    period_ms: int
    cap: Decimal
    rules: dict | None
    ref: str | None


def _amount(value: object) -> Decimal:
    if not isinstance(value, str) or not _AMOUNT.fullmatch(value):
        raise ValueError("amount")
    return Decimal(value)


def _whole(value: object, low: int, high: int) -> int:
    if type(value) is not int or not low <= value <= high:
        raise ValueError("whole number")
    return value


def _row(stamp: int, outcome: str, code: str, text: str, amounts, missed: int | None, expires: int | None) -> dict:
    return {
        "bar_ts": stamp,
        "outcome": outcome,
        "code": code,
        "text": text,
        **dict(zip(_AMOUNTS, amounts)),
        "missed_slots": missed,
        "limit_expires_ms": expires,
    }


def _unknown(stamp: int, why: str) -> dict:
    return _row(stamp, UNKNOWN, UNKNOWN, UNKNOWN_TEXT[why], [None] * len(_AMOUNTS), None, None)


def _slot(slot: dict, stamp: int, terms: _Terms) -> tuple:
    """What every receipt of this arm records, checked against its bar and the armed plan."""
    cap, allocated, budget, spent = (_amount(slot[key]) for key in ("cap", "allocated", "budget", "debit"))
    missed = _whole(slot["missed_slots"], 0, 2**53 - 1)
    limit = slot.get("limit")
    expires = limit.get("expires_ms") if limit is not None else None
    if expires is not None:
        _whole(expires, 1, _LAST_MS)
    if (
        slot["version"] != 1
        or slot["bar_ms"] != stamp
        or slot["period_ms"] != terms.period_ms
        or cap != terms.cap
        or allocated > cap
        or budget > cap
    ):
        raise ValueError("receipt")
    return cap, allocated, budget, spent, missed, limit, expires


def _receipt(detail: dict, slot: dict, stamp: int, terms: _Terms) -> dict | None:
    """One bar from its tick and that tick's receipt of this arm; ``None`` when an earlier check decided the bar.

    ``ValueError`` and the like when it cannot be read.
    """
    reason = slot["reason"]
    bought, sold, stop_sold, owned = (
        _amount(detail[key]) for key in ("entry_qty", "exit_qty", "stop_qty", "owned_qty_after")
    )
    cap, allocated, budget, spent, missed, limit, expires = _slot(slot, stamp, terms)
    # A plan with a limit model or holding time records the pack's own decision; the tick's ``reason`` otherwise.
    if slot.get("signal", detail["reason"]) not in _DECISIONS:
        raise ValueError("signal")
    if reason not in KNOWN:
        # Checked only against what every receipt of this version records: what a reason this build does not know
        # implies, it cannot say.
        return _unknown(stamp, "unknown_code")
    if reason == "already_processed":
        return None
    if (
        slot["outcome"] != _RECORDED.get(reason, "skipped")
        or (reason == "filled") != (bought > 0)
        or (reason == "filled" and not 0 < spent <= budget <= allocated)
        or (reason != "filled" and spent != 0)
        or (reason == TAKE_PROFIT and not sold > 0)
        # A profit sale that filled reads ``take_profit`` (``venues.paper``).
        or (reason == PROFIT_PENDING and sold > 0)
        or (reason in _LIMITS and limit is None)
        or (reason == LIMIT_EXPIRED and (expires is None or expires > stamp))
        or (reason == LIMIT_WAITING and expires is not None and expires <= stamp)
    ):
        raise ValueError("receipt")
    code, outcome = reason, _OUTCOME.get(reason, BLOCKED)
    text = SCHEDULE_TEXT.get(code) or CODE_TEXT[code]
    if (sold > 0 or stop_sold > 0) and outcome != BOUGHT:
        outcome = SOLD
    # A sale was due (the pack's exit, the plan's holding time or a profit target) and none was made of what the run
    # still holds: the hold the tick recorded on it, read as the comparison reads an exit's hold, or unknown.
    elif (detail["reason"] == "exit" or reason in (TIME_EXIT, PROFIT_PENDING)) and owned > 0:
        gate = _exit_gate(detail)
        if gate is None:
            outcome, text = UNKNOWN, f"{text} {SALE_UNKNOWN}"
        else:
            name, held = gate
            field = _GATE_FIELDS.get(name)
            known = field is None or held in FIELD_CODES[field]
            code, outcome = (held, BLOCKED) if known else (UNKNOWN, UNKNOWN)
            text = CODE_TEXT[held] if known else UNKNOWN_CODE_TEXT
    if outcome == UNKNOWN:
        code = UNKNOWN
    if terms.rules is not None and code in (*_PROTECTION_RULES, *_PROTECTION_EVIDENCE):
        checked = terms.ref is not None and detail.get("protection_ref") == terms.ref
        text += " " + ((_settings(terms.rules, code) if checked else None) or SETTINGS_UNKNOWN)
    amounts = map(_exact, (bought, sold, stop_sold, spent, allocated, cap))
    return _row(stamp, outcome, code, text, amounts, missed, expires)


def _late(detail: dict, stamp: int, terms: _Terms) -> dict:
    """A bar from the record the run journaled later from the wallet's receipt of its buy or profit sale."""
    slot = detail["installment"]
    reason = slot["reason"]
    bought, sold, stop_sold = (_amount(detail[key]) for key in ("entry_qty", "exit_qty", "stop_qty"))
    cap, allocated, budget, spent, missed, _limit, expires = _slot(slot, stamp, terms)
    sale = reason == TAKE_PROFIT
    if (
        reason not in ("filled", TAKE_PROFIT)
        or not (sold if sale else bought) > 0
        or (bought if sale else sold) != 0
        or (spent != 0 if sale else not 0 < spent <= budget <= allocated)
    ):
        raise ValueError("receipt")
    amounts = map(_exact, (bought, sold, stop_sold, spent, allocated, cap))
    return _row(stamp, _OUTCOME[reason], reason, f"{SCHEDULE_TEXT[reason]} {RECORDED_LATE}", amounts, missed, expires)


_UNREADABLE = (TypeError, KeyError, AttributeError, ArithmeticError, ValueError)


def _bar(records: list[dict], late: list[dict], stamp: int, terms: _Terms) -> dict:
    if len(records) > 1:
        return _unknown(stamp, "duplicate_ticks")
    if records:
        detail = records[0]["detail"]
        slot = detail.get("installment")
        if not isinstance(slot, dict):
            return _unknown(stamp, "no_receipt")
        if not terms.arm_id or slot.get("arm_id") != terms.arm_id:
            return _unknown(stamp, "other_arm")
        try:
            row = _receipt(detail, slot, stamp, terms)
        except _UNREADABLE:
            return _unknown(stamp, "unreadable")
        if row is not None:
            return row
    # An earlier check of this bar bought or sold and its record was lost: the one receipt the run journaled later.
    try:
        (detail,) = late
        return _late(detail, stamp, terms)
    except _UNREADABLE:
        return _unknown(stamp, "already_processed")


def _recorded_late(records, armed) -> dict[int, list[dict]]:
    """This arm's receipts the run journaled later because the record of the fill was lost, by bar.

    A record counts when it is a tick of this run since the arm, as an evaluation is (``_run_tick``), and names
    this arm. The number alone is not enough: a home that lost its arm count numbers arms from 1 again
    (``config._last_arm_id``), so an older arm of another market or pack can carry the same one.
    """
    late: dict[int, list[dict]] = {}
    for record in records:
        if not _run_tick(record, armed):
            continue
        detail = record["detail"]
        slot = detail.get("installment")
        if isinstance(slot, dict) and detail.get("reason") == RECONCILED_REASON and slot.get("arm_id") == armed.arm_id:
            late.setdefault(record["bar_ts"], []).append(detail)
    return late


def project(
    ticks: dict[int, list[dict]],
    armed,
    pack: dict,
    page: ComparisonPage,
    code: str | None,
    journal: dict[str, int],
    records: list[dict] = (),
) -> dict:
    """The arm's schedule, bar by bar: ``ticks`` by bar, of the armed ``pack`` (a recurring plan that passed the plan
    check), one page from ``page`` of the rows whose code is ``code`` (every row when ``None``).

    ``records`` is the whole journal read, for the receipts the run journaled late. ``page.start`` counts the
    selected rows; without one the page is centred on the first blocked row among them, or shows the latest.
    ``journal`` is what the journal read had to skip. ``evidence`` is a digest of the arm and every row, so a later
    page can be checked against the same records.
    """
    schedule = pack["execution"]["budget_schedule"]
    rules = pack.get("risk", {}).get("protections") or None
    terms = _Terms(
        armed.arm_id,
        schedule["every_bars"] * TF_MS[pack["timeframe"]],
        # The installment's own cap (``execution.recurring.installment``).
        min(Decimal(schedule["cap_quote"]), Decimal(armed.starting_cash or 0) * armed.cap / 100),
        rules,
        # As the tick records it for the rules it checked (``run.tick``).
        protection_ref(armed, rules) if rules is not None else None,
    )
    late = _recorded_late(records, armed) if armed.arm_id else {}
    rows = [
        {"index": index, **_bar(ticks.get(stamp, []), late.get(stamp, []), stamp, terms)}
        for index, stamp in enumerate(sorted({*ticks, *late}))
    ]
    counts = dict.fromkeys(OUTCOMES, 0)
    codes: dict[str, int] = {}
    for row in rows:
        counts[row["outcome"]] += 1
        codes[row["code"]] = codes.get(row["code"], 0) + 1
    evidence = json.dumps([armed.arm_id, armed.pack_sha256, rows], sort_keys=True, separators=(",", ":"))
    matching = [row for row in rows if code in (None, row["code"])]
    focus = next((n for n, row in enumerate(matching) if row["outcome"] == BLOCKED), None)
    first = matching[focus] if focus is not None else None
    total, limit = len(matching), page.limit
    if page.start is not None:
        start = min(total, page.start)
    elif focus is not None:
        start = min(max(0, total - limit), max(0, focus - limit // 2))
    else:
        start = max(0, total - limit)
    return {
        "version": VERSION,
        "label": LABEL,
        "evidence": hashlib.sha256(evidence.encode("utf-8")).hexdigest(),
        "bar_count": len(rows),
        "counts": counts,
        "codes": dict(sorted(codes.items())),
        "filter": {"code": code},
        "matching": total,
        "first_blocked": {key: first[key] for key in ("index", "bar_ts", "code")} if first is not None else None,
        "page": {
            "start": start,
            "limit": limit,
            "previous": max(0, start - limit) if start else None,
            "next": start + limit if start + limit < total else None,
        },
        "bars": matching[start : start + limit],
        "journal": journal,
    }
