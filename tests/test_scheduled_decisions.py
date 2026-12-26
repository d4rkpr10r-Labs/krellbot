"""A recurring-buy paper plan is never replayed: the comparison lists what its own receipts say it did on each bar."""

import ast
import inspect
import json
import re
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest

from krellbot import config, journal, run
from krellbot.application import live_gate, scheduled_decisions
from krellbot.application.comparison_refusals import RefusalQuery
from krellbot.application.paper import PaperService
from krellbot.application.paper_replay_compare import (
    CODE_TEXT,
    FIELD_CODES,
    SETTINGS_UNKNOWN,
    UNAVAILABLE_MESSAGES,
    UNKNOWN_CODE_TEXT,
    ComparisonPage,
    project_replay_compare,
)
from krellbot.application.scheduled_decisions import KNOWN, SALE_UNKNOWN, SCHEDULE_TEXT, UNKNOWN_TEXT
from krellbot.execution import ladder, recurring, timing
from krellbot.venues import paper as paper_venue
from tests import test_recurring_spot_orders as paper
from tests.test_limit_schedule import scheduled
from tests.test_paper_vs_replay_attribution import (
    ETH_BREAKOUT,
    HEADER,
    J10_ROWS,
    _arm_eth,
    _get,
    _seed_rules,
    _tick_engine,
    _tree,
)
from tests.test_scaled_spot_orders import ladder as ladder_plan

pytestmark = pytest.mark.usefixtures("fresh_keyring")
HOUR = 3_600_000
# The run's own clock, before a test aligns it with the fixture bars.
REAL_NOW = run._now_seconds
# The J10 ETH breakout as a recurring plan: a buy due every second bar, 50 at a time up to 200.
ETH_SCHEDULE = {
    **ETH_BREAKOUT,
    "schema_version": 1.1,
    "id": "j10-eth-schedule",
    "execution": {
        "entries": [{"order_type": "market", "time_in_force": "ioc", "weight_bps": 10000}],
        "budget_schedule": {"every_bars": 2, "installment_quote": "50", "cap_quote": "200"},
    },
}


@pytest.fixture(autouse=True)
def align_arm(monkeypatch):
    # The arm is recorded before the first fixture bar's tick, as a run armed and then ticked.
    monkeypatch.setattr(run, "_now_seconds", lambda: paper.fixture.NOW_S - 1)


def read(home, start=None, limit=25, code=None):
    """A paged read of the comparison, which writes nothing and replays nothing; its ``scheduled``."""
    before = _tree(home)
    query = RefusalQuery(code=code) if code is not None else None
    body = project_replay_compare(home, **paper.MARKET, page=ComparisonPage(start, limit), refusal_query=query)
    assert _tree(home) == before
    assert (body["status"], body["unavailable"]["code"]) == ("unavailable", "scheduled_plan")
    assert body["replay"] is None and body["bars"] == [] and "comparison" not in body
    return body["scheduled"]


def tamper(monkeypatch, home, change):
    """The journal's tick records as ``change`` leaves a copy of them."""
    records = deepcopy(paper.fixture._tick_records(home))
    change(records)
    monkeypatch.setattr(journal, "read_records_lenient", lambda *_args: records)


def test_a_recurring_plan_says_no_replay_is_compared_and_lists_what_it_did_on_each_bar(home, monkeypatch):
    paper.arm(home, paper.plan(every=1))
    for n in (1, 2):
        paper.step(home, monkeypatch, *(["10"] * n))
    live_gate.engage_kill(home, reason="private operator text", now=paper.fixture.NOW_S)
    paper.step(home, monkeypatch, "10", "10", "10")
    report = read(home)
    assert [(bar["index"], bar["outcome"], bar["code"]) for bar in report["bars"]] == [
        (0, "bought", "filled"),
        (1, "bought", "filled"),
        (2, "blocked", "frozen"),
    ]
    frozen = report["bars"][2]
    assert frozen["text"] == SCHEDULE_TEXT["frozen"]
    assert (frozen["allocated"], frozen["cap"], frozen["bought"], frozen["spent"]) == ("50", "60", "0", "0")
    assert Decimal(report["bars"][1]["bought"]) > 0 and 0 < Decimal(report["bars"][1]["spent"]) <= 25
    assert report["counts"] == {"bought": 2, "sold": 0, "waited": 0, "blocked": 1, "unknown": 0}
    assert report["codes"] == {"filled": 2, "frozen": 1}
    assert report["first_blocked"] == {"index": 2, "bar_ts": frozen["bar_ts"], "code": "frozen"}
    assert "simulated" in report["label"] and len(report["evidence"]) == 64
    assert report["journal"] == {"lines": 0, "files": 0}
    text = json.dumps(report)
    assert "private operator text" not in text and "arm_id" not in text and "coid" not in text
    unpaged = project_replay_compare(home, **paper.MARKET)
    assert unpaged["unavailable"] == {
        "code": "scheduled_plan",
        "message": UNAVAILABLE_MESSAGES["scheduled_plan"],
        "refusal_code": None,
    }
    assert "scheduled" not in unpaged and unpaged["window"]["paper_ticks"] == 3


def _engine_reasons() -> set[str]:
    """Every reason the engine can write into a schedule receipt, read from its source.

    A literal or a constant the receipt's ``reason`` is set to or held with, the late holds of a waiting limit, the
    tick's ``blocked`` codes, and the codes of the fields it passes on (the pack's decisions, loss and protection
    holds, instrument rules, the venue's and Krellbot's refusals, unfunded entries).
    """
    reasons = set(FIELD_CODES["intent_refused"] | FIELD_CODES["metadata_refusal"] | FIELD_CODES["entry_skipped"])
    reasons |= {"flat", "warmup", "exit"}
    setters = re.compile(r"(?:\.reason\s*=|\bhold\(|refuse_sale\(|_RunHeld\(|\breason\s*=)\s*([A-Za-z_]+|\"[a-z_]+\")")
    for module in (recurring, ladder, timing, paper_venue, run):
        source = Path(inspect.getfile(module)).read_text(encoding="utf-8")
        for found in setters.findall(source):
            if found.startswith('"'):
                reasons.add(found.strip('"'))
            elif found.isupper() and isinstance(getattr(module, found, None), str):
                reasons.add(getattr(module, found))
        reasons |= set(re.findall(r'refusal or "([a-z_]+)"', source))
    tree = ast.parse(Path(inspect.getfile(run)).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == "_limit_run_hold":
            reasons |= {
                ret.value.value
                for ret in ast.walk(node)
                if isinstance(ret, ast.Return)
                and ret.value is not None
                and isinstance(ret.value, ast.Constant)
                and isinstance(ret.value.value, str)
            }
        if isinstance(node, ast.Call) and ast.unparse(node.func) == "installment":
            (blocked,) = [word.value for word in node.keywords if word.arg == "blocked"]
            reasons |= {part.value for part in ast.walk(blocked) if isinstance(part, ast.Constant) and part.value}
    return {reason for reason in reasons if isinstance(reason, str)}


def test_every_reason_a_schedule_receipt_can_record_shows_its_rule():
    reasons = _engine_reasons()
    # The source read found the reasons each part of the engine records, not a few of them.
    assert {
        "filled",
        "not_due",
        "already_processed",
        "cap_reached",
        "holding",
        "plan_changed",
        "not_filled",
        "take_profit",
        "frozen",
        "paused",
        "stopped",
        "license",
        "reconciliation",
        "protection",
        "insufficient_cash",
        "minimum_not_met",
        "protection_mismatch",
        "open_orders_unread",
        "basis_unknown",
        "scaling_out",
        "stop_at_or_above_close",
        "profit_price_not_met",
        "profit_below_minimum",
        "profit_pending",
        "limit_waiting",
        "limit_expired",
        "limit_cancelled",
        "limit_mismatch",
        "freeze_changed",
        "pause_changed",
        "time_exit",
        "holding_age_unknown",
        "limit_price_exceeded",
        "budget_exceeded",
    } <= reasons
    reasons -= {"due"}  # Never recorded: a due buy finishes as filled, a hold, or not filled.
    missing = sorted(reason for reason in reasons if reason not in KNOWN)
    assert missing == []
    for reason in reasons:
        assert (SCHEDULE_TEXT.get(reason) or CODE_TEXT[reason]).endswith(".")


ARMED = SimpleNamespace(
    arm_id="arm-1",
    pack_sha256="a" * 64,
    venue="kraken",
    pair="SUIUSD",
    mode="paper",
    pack_id="scheduled-sui",
    pack_version="1.0.0",
    armed_at_ts=1,
    starting_cash=Decimal(1000),
    cap=Decimal(50),
)


def _tick(stamp, reason, *, signal="entry", sold="0", owned="0", **detail):
    """A paper tick of ``paper.plan(every=1)`` with a receipt that adds up for ``reason``."""
    bought = reason == "filled"
    slot = {
        "version": 1,
        "arm_id": ARMED.arm_id,
        "stop_coid": "",
        "anchor_ms": stamp,
        "bar_ms": stamp,
        "period_ms": HOUR,
        "missed_slots": 0,
        "outcome": {"filled": "filled", "not_due": "waiting", "limit_waiting": "waiting"}.get(reason, "skipped"),
        "reason": reason,
        "budget": "25",
        "cap": "60",
        "allocated": "25" if bought else "0",
        "debit": "24.99" if bought else "0",
    }
    if reason in ("limit_waiting", "limit_expired", "limit_cancelled"):
        slot["limit"] = {"placed_ms": stamp, "price": "10", "duration": "gtd", "expires_ms": stamp + HOUR}
        if reason == "limit_expired":
            slot["limit"]["expires_ms"] = stamp
    return {
        "ts": stamp // 1000,
        "kind": "tick",
        "venue": ARMED.venue,
        "pack": ARMED.pack_id,
        "bar_ts": stamp,
        "detail": {
            "pair": ARMED.pair,
            "mode": "paper",
            "reason": signal,
            "entry_qty": "2.49" if bought else "0",
            "exit_qty": sold,
            "stop_qty": "0",
            "owned_qty_after": owned,
            "installment": slot,
            **detail,
        },
    }


def _project(*records, code=None, limit=25, start=None, pack=None, armed=ARMED, late=()):
    """``records`` as the run's evaluation ticks, in a journal that also holds ``late``."""
    ticks = {}
    for record in records:
        ticks.setdefault(record["bar_ts"], []).append(record)
    plan, page, journal = pack or paper.plan(every=1), ComparisonPage(start, limit), {"lines": 0, "files": 0}
    return scheduled_decisions.project(ticks, armed, plan, page, code, journal, [*records, *late])


def _journaled_late(stamp, reason="filled"):
    """The record the run journals from the wallet's receipt of a fill whose own tick record was lost."""
    record = _tick(stamp, reason, sold="1" if reason == "take_profit" else "0")
    del record["detail"]["owned_qty_after"]
    record["detail"].update(reason="reconciled", resolved_coid="coid-1")
    return record


@pytest.mark.parametrize("reason", sorted(_engine_reasons() - {"due"}))
def test_each_reason_reads_as_its_rule_and_outcome_on_its_bar(reason):
    sold = "1" if reason in ("take_profit", "time_exit") else "0"
    (bar,) = _project(_tick(HOUR, reason, sold=sold))["bars"]
    outcome = {
        "filled": "bought",
        "take_profit": "sold",
        "time_exit": "sold",
        **dict.fromkeys(("not_due", "flat", "warmup", "exit", "limit_waiting"), "waited"),
        # A bar an earlier check decided reads unknown without the receipt the run journaled later.
        **dict.fromkeys(("not_filled", "profit_pending", "already_processed"), "unknown"),
    }.get(reason, "blocked")
    # A row is unknown exactly when its code is, so the reason filter's Unknown selects the summary's unknown bars.
    code = "unknown" if outcome == "unknown" else reason
    assert (bar["outcome"], bar["code"], bar["index"], bar["bar_ts"]) == (outcome, code, 0, HOUR)
    assert bar["text"].startswith(SCHEDULE_TEXT.get(reason) or CODE_TEXT[reason])


def test_a_scheduled_buy_short_of_cash_names_its_budget_not_the_market_minimum():
    (bar,) = _project(_tick(HOUR, "insufficient_cash"))["bars"]
    assert bar["text"] == "The paper wallet's cash was below this buy's budget, so nothing was bought."
    assert "smallest order" not in bar["text"]


@pytest.mark.parametrize(
    "issue",
    [
        "other_arm",
        "no_receipt",
        "wrong_bar",
        "duplicate",
        "unknown_reason",
        "huge_amount",
        "allocated_over_cap",
        "debit_over_budget",
        "debit_without_fill",
        "fill_without_units",
        "wrong_outcome",
        "wrong_cap",
        "expired_before_its_deadline",
        "waiting_past_its_deadline",
        "limit_missing",
        "profit_pending_with_a_sale",
        "wrong_period",
        "budget_over_cap",
        "unknown_signal",
        "another_version",
        "take_profit_without_a_sale",
        "missed_below_zero",
        "missed_past_a_safe_integer",
        "expiry_past_a_browser_date",
        "limit_not_a_dict",
        "negative_amount",
        "positive_exponent_over_nine",
    ],
)
def test_a_receipt_that_cannot_be_read_as_this_arms_reads_unknown_and_is_still_listed(issue):
    reason = {
        "debit_without_fill": "not_due",
        "fill_without_units": "filled",
        "expired_before_its_deadline": "limit_expired",
        "waiting_past_its_deadline": "limit_waiting",
        "limit_missing": "limit_cancelled",
        "profit_pending_with_a_sale": "profit_pending",
        "budget_over_cap": "not_due",
        "take_profit_without_a_sale": "take_profit",
        "expiry_past_a_browser_date": "limit_waiting",
        "limit_not_a_dict": "limit_cancelled",
        "negative_amount": "not_due",
        "positive_exponent_over_nine": "not_due",
    }.get(issue, "filled")
    records = [
        _tick(HOUR, "not_due"),
        _tick(2 * HOUR, reason, sold="1" if issue == "profit_pending_with_a_sale" else "0"),
    ]
    detail = records[1]["detail"]
    slot = detail["installment"]
    if issue == "other_arm":
        slot["arm_id"] = "arm-0"
    elif issue == "no_receipt":
        del detail["installment"]
    elif issue == "wrong_bar":
        slot["bar_ms"] += 1
    elif issue == "duplicate":
        records.append(deepcopy(records[1]))
    elif issue == "unknown_reason":
        slot["reason"] = "untrusted explanation"
    elif issue == "huge_amount":
        slot["allocated"] = "1e999999999"
    elif issue == "allocated_over_cap":
        slot["allocated"] = "60.01"
    elif issue == "debit_over_budget":
        slot["debit"] = "25.01"
    elif issue == "debit_without_fill":
        slot["debit"] = "1"
    elif issue == "fill_without_units":
        detail["entry_qty"] = "0E-8"
    elif issue == "wrong_outcome":
        slot["outcome"] = "skipped"
    elif issue == "wrong_cap":
        slot["cap"] = "500"
    elif issue == "expired_before_its_deadline":
        slot["limit"]["expires_ms"] = slot["bar_ms"] + HOUR
    elif issue == "waiting_past_its_deadline":
        slot["limit"]["expires_ms"] = slot["bar_ms"]
    elif issue == "limit_missing":
        del slot["limit"]
    elif issue == "wrong_period":
        slot["period_ms"] = 2 * HOUR
    elif issue == "budget_over_cap":
        slot["budget"] = "60.01"
    elif issue == "unknown_signal":
        slot["signal"] = "maybe"
    elif issue == "another_version":
        slot["version"] = 2
    elif issue in ("missed_below_zero", "missed_past_a_safe_integer"):
        slot["missed_slots"] = -1 if issue == "missed_below_zero" else 2**53
    elif issue == "expiry_past_a_browser_date":
        slot["limit"]["expires_ms"] = 8_640_000_000_000_001
    elif issue == "limit_not_a_dict":
        slot["limit"] = "gtd"
    elif issue in ("negative_amount", "positive_exponent_over_nine"):
        detail["stop_qty"] = "-1" if issue == "negative_amount" else "1E+99"
    report = _project(*records)
    first, second = report["bars"]
    assert (first["index"], first["outcome"]) == (0, "waited")
    assert (second["index"], second["outcome"], second["code"]) == (1, "unknown", "unknown")
    why = {
        "other_arm": "other_arm",
        "no_receipt": "no_receipt",
        "duplicate": "duplicate_ticks",
        "unknown_reason": "unknown_code",
    }.get(issue, "unreadable")
    assert second["text"] == UNKNOWN_TEXT[why]
    assert {second[key] for key in ("bought", "sold", "spent", "allocated", "cap", "missed_slots")} == {None}
    assert report["counts"]["unknown"] == 1 and report["first_blocked"] is None
    assert "untrusted explanation" not in json.dumps(report) and "999999999" not in json.dumps(report)


def test_amounts_are_written_out_in_full_as_the_tick_recorded_them():
    record = _tick(HOUR, "filled")
    record["detail"]["entry_qty"] = "2.5E-7"
    (bar,) = _project(record)["bars"]
    assert (bar["outcome"], bar["bought"], bar["spent"], bar["allocated"]) == ("bought", "0.00000025", "24.99", "25")


def test_a_sale_that_was_due_reads_the_hold_its_tick_recorded_or_unknown():
    held = _tick(HOUR, "not_due", signal="exit", owned="5", exits_pending=["private-id"])
    refused = _tick(2 * HOUR, "not_due", signal="exit", owned="5", intent_refused="a_code_from_a_newer_build")
    silent = _tick(3 * HOUR, "not_due", signal="exit", owned="5")
    timed = _tick(4 * HOUR, "time_exit", owned="5")
    flat = _tick(5 * HOUR, "not_due", signal="exit", owned="0")
    sold = _tick(6 * HOUR, "not_due", signal="exit", sold="5", owned="0")
    profit = _tick(7 * HOUR, "profit_pending", owned="5", exits_pending=["private-id"])
    stopped = _tick(8 * HOUR, "not_due", owned="0", stop_qty="5")
    bars = _project(held, refused, silent, timed, flat, sold, profit, stopped)["bars"]
    assert [(bar["outcome"], bar["code"]) for bar in bars] == [
        ("blocked", "exits_pending"),
        ("unknown", "unknown"),
        ("unknown", "unknown"),
        ("unknown", "unknown"),
        ("waited", "not_due"),
        ("sold", "not_due"),
        ("blocked", "exits_pending"),
        ("sold", "not_due"),
    ]
    assert bars[0]["text"] == CODE_TEXT["exits_pending"]
    assert bars[1]["text"] == UNKNOWN_CODE_TEXT
    assert bars[2]["text"] == f"{SCHEDULE_TEXT['not_due']} {SALE_UNKNOWN}"
    assert bars[3]["text"] == f"{SCHEDULE_TEXT['time_exit']} {SALE_UNKNOWN}"
    assert "private-id" not in json.dumps(bars) and "newer_build" not in json.dumps(bars)


def test_a_long_arm_answers_one_page_and_one_count_per_reason():
    """However long the run has been armed, the answer is one page of bars and the counts: never an index of all."""
    reasons = ("filled", "not_due", "frozen", "paused", "cap_reached")
    records = [_tick((n + 1) * HOUR, reasons[n % len(reasons)]) for n in range(5000)]
    report = _project(*records, limit=25)
    assert report["bar_count"] == 5000 and sum(report["counts"].values()) == 5000
    assert len(report["bars"]) == 25 and len(report["codes"]) == len(reasons)
    assert report["first_blocked"]["index"] == 2 and report["page"]["start"] == 0
    assert len(json.dumps(report)) < 20_000
    # The digest covers what each row says, not only how many rows there are.
    assert _project(_tick(HOUR, "frozen"))["evidence"] != _project(_tick(HOUR, "paused"))["evidence"]
    # Every bar is reachable by paging, and the last page ends on the last bar.
    last = _project(*records, limit=25, start=4975)
    assert [bar["index"] for bar in last["bars"]] == list(range(4975, 5000)) and last["page"]["next"] is None


def test_pages_and_the_reason_filter_count_only_the_bars_they_select(home, monkeypatch):
    # The plan's cap is the run's 10% risk cap of its 1000 starting cash, under the plan's own 600.
    paper.arm(home, paper.plan(every=2, cap="600", risk="10"))
    for n in range(1, 7):
        paper.step(home, monkeypatch, *(["10"] * n))
    everything = read(home, limit=4)
    assert everything["codes"] == {"filled": 3, "not_due": 3}
    assert {bar["cap"] for bar in everything["bars"]} == {"100"}
    # No block: the page shows the latest bars.
    assert [bar["index"] for bar in everything["bars"]] == [2, 3, 4, 5]
    assert everything["page"] == {"start": 2, "limit": 4, "previous": 0, "next": None}
    waits = read(home, start=1, limit=1, code="not_due")
    assert (waits["matching"], waits["filter"], waits["bar_count"]) == (3, {"code": "not_due"}, 6)
    assert [(bar["index"], bar["outcome"]) for bar in waits["bars"]] == [(3, "waited")]
    assert waits["page"] == {"start": 1, "limit": 1, "previous": 0, "next": 2}
    assert waits["evidence"] == everything["evidence"]
    assert read(home, code="frozen")["bars"] == []
    paper.step(home, monkeypatch, *(["10"] * 7))
    assert read(home, limit=4)["evidence"] != everything["evidence"]


def test_a_sale_on_the_strategys_exit_reads_sold_with_why_no_buy_was_made(home, monkeypatch):
    plan = paper.plan(every=2)
    plan.update(entry=["close", ">", 9.9], exit=["sma2", "<", 9.9])
    paper.arm(home, plan)
    # The last close takes the two-bar average under the exit's level, and stays above the 5% stop.
    for closes in (["10"], ["10", "10"], ["10", "10", "10"], ["10", "10", "10", "9.7"]):
        paper.step(home, monkeypatch, *closes)
    sale = read(home)["bars"][3]
    assert (sale["outcome"], sale["code"], sale["text"]) == ("sold", "not_due", SCHEDULE_TEXT["not_due"])
    assert Decimal(sale["sold"]) > 0 and sale["bought"] == "0"


def test_a_limit_buy_reads_waiting_until_its_last_bar_and_then_expired(home, monkeypatch):
    paper.arm(home, scheduled())
    for prices in (("11",), ("11", "10.1"), ("11", "10.1", "10.1")):
        slot = paper.step(home, monkeypatch, *prices)
    report = read(home)
    assert [(bar["outcome"], bar["code"]) for bar in report["bars"]] == [
        ("waited", "limit_waiting"),
        ("waited", "limit_waiting"),
        ("blocked", "limit_expired"),
    ]
    assert report["bars"][2]["limit_expires_ms"] == slot["limit"]["expires_ms"] == report["bars"][2]["bar_ts"]
    assert report["bars"][2]["text"] == SCHEDULE_TEXT["limit_expired"]


def test_a_profit_sale_and_a_stop_sale_are_never_read_as_skipped_buys(home, monkeypatch):
    paper.arm(home, ladder_plan())
    paper.step(home, monkeypatch, "10")
    paper.step(home, monkeypatch, "10", "10.6")
    paper.step(home, monkeypatch, "10", "10.6", "8")
    bought, profit, stopped = read(home)["bars"]
    assert (bought["outcome"], bought["code"]) == ("bought", "filled")
    assert (profit["outcome"], profit["code"]) == ("sold", "take_profit") and Decimal(profit["sold"]) > 0
    assert (stopped["outcome"], stopped["code"]) == ("sold", "protection") and Decimal(stopped["stop_sold"]) > 0
    assert stopped["text"] == SCHEDULE_TEXT["protection"]


def _lose_the_record(monkeypatch, home, closes, reason):
    """Tick ``closes`` with the journal failing to write the record of a receipt that reads ``reason``."""
    append = journal.append

    def lose(entry):
        slot = entry["detail"].get("installment")
        if isinstance(slot, dict) and slot.get("reason") == reason and entry["detail"]["reason"] != "reconciled":
            raise OSError("journal write failed after the wallet filled")
        return append(entry)

    monkeypatch.setattr(journal, "append", lose)
    with pytest.raises(OSError):
        paper.step(home, monkeypatch, *closes)
    monkeypatch.setattr(journal, "append", append)


@pytest.mark.parametrize("again", [True, False], ids=["same_bar_again", "next_bar"])
@pytest.mark.parametrize(
    ("pack", "closes", "lost", "outcome"),
    [
        pytest.param(lambda: paper.plan(every=1), ("10", "10"), "filled", "bought", id="buy"),
        pytest.param(ladder_plan, ("10", "10.6"), "take_profit", "sold", id="profit_sale"),
    ],
)
def test_a_fill_whose_record_was_lost_reads_from_the_receipt_the_run_recorded_later(
    home, monkeypatch, pack, closes, lost, outcome, again
):
    paper.arm(home, pack())
    paper.step(home, monkeypatch, "10")
    _lose_the_record(monkeypatch, home, closes, lost)
    if again:
        paper.step(home, monkeypatch, *closes)
    paper.step(home, monkeypatch, *closes, closes[-1])
    fills = [fill["side"] for fill in paper.fixture._wallet(home, "kraken")["recent_fills"]]
    report = read(home)
    late = report["bars"][1]
    assert (late["index"], late["outcome"], late["code"]) == (1, outcome, lost)
    assert late["text"] == f"{SCHEDULE_TEXT[lost]} {scheduled_decisions.RECORDED_LATE}"
    assert Decimal(late["bought" if lost == "filled" else "sold"]) > 0
    assert report["counts"]["bought"] == fills.count("buy") and report["counts"]["sold"] == (lost == "take_profit")
    assert report["bar_count"] == 3


def test_a_lost_record_with_no_receipt_that_checks_out_reads_unknown(home, monkeypatch):
    paper.arm(home, paper.plan(every=1))
    paper.step(home, monkeypatch, "10")
    _lose_the_record(monkeypatch, home, ("10", "10"), "filled")
    paper.step(home, monkeypatch, "10", "10")

    def damage_the_late_receipt(records):
        (late,) = [record for record in records if record["detail"]["reason"] == "reconciled"]
        late["detail"]["installment"]["debit"] = "1000"

    tamper(monkeypatch, home, damage_the_late_receipt)
    bar = read(home)["bars"][1]
    assert (bar["outcome"], bar["code"], bar["text"]) == ("unknown", "unknown", SCHEDULE_TEXT["already_processed"])
    assert "record was lost" in bar["text"]


@pytest.mark.parametrize(
    "damage",
    [
        *(None, "sale", "not_a_fill", "no_units", "debit_over_budget", "sale_with_a_debit", "another_arm", "twice"),
        *("none", "wrong_bar", "wrong_period", "wrong_cap"),
    ],
)
def test_a_bar_an_earlier_check_decided_reads_the_receipt_journaled_later_only_when_it_checks_out(damage):
    late = _journaled_late(2 * HOUR, "take_profit" if damage in ("sale", "sale_with_a_debit") else "filled")
    slot = late["detail"]["installment"]
    if damage == "not_a_fill":
        slot["reason"] = "not_due"
    elif damage == "no_units":
        late["detail"]["entry_qty"] = "0"
    elif damage in ("debit_over_budget", "sale_with_a_debit"):
        slot["debit"] = "25.01" if damage == "debit_over_budget" else "1"
    elif damage == "another_arm":
        slot["arm_id"] = "arm-0"
    elif damage == "none":
        # A reconciled record of another kind: an order settled, with no receipt.
        del late["detail"]["installment"]
    elif damage in ("wrong_bar", "wrong_period", "wrong_cap"):
        wrong = {"wrong_bar": ("bar_ms", HOUR), "wrong_period": ("period_ms", 2 * HOUR), "wrong_cap": ("cap", "500")}
        slot.update([wrong[damage]])
    # Records of other kinds, and one whose bar cannot be read, are never a bar.
    journal_rest = [{"kind": "note"}, {**late, "bar_ts": "later"}, *([deepcopy(late)] if damage == "twice" else [])]
    report = _project(_tick(HOUR, "filled"), _tick(2 * HOUR, "already_processed"), late=[late, *journal_rest])
    bar = report["bars"][1]
    if damage in (None, "sale"):
        lost = "filled" if damage is None else "take_profit"
        assert (bar["outcome"], bar["code"]) == ("bought" if damage is None else "sold", lost)
        assert bar["text"] == f"{SCHEDULE_TEXT[lost]} {scheduled_decisions.RECORDED_LATE}"
    else:
        assert (bar["outcome"], bar["code"], bar["text"]) == ("unknown", "unknown", SCHEDULE_TEXT["already_processed"])
    assert report["bar_count"] == 2


@pytest.mark.parametrize(
    "other", [None, "venue", "pack", "pair", "mode", "before_the_arm", "same_bar_as_a_normal_record"]
)
def test_a_late_record_lists_a_bar_only_for_this_run_and_only_where_no_tick_was_journaled(other):
    # This arm's number on a record of another market, pack or mode, or from before the arm, is an older arm's:
    # a home that lost its arm count numbers arms from 1 again.
    late = _journaled_late(HOUR if other == "same_bar_as_a_normal_record" else 2 * HOUR)
    if other in ("venue", "pack", "before_the_arm"):
        late.update({"venue": {"venue": "coinbase"}, "pack": {"pack": "another-pack"}}.get(other, {"ts": 0}))
    elif other in ("pair", "mode"):
        late["detail"][other] = "ETHUSD" if other == "pair" else "live"
    report = _project(_tick(HOUR, "filled"), late=[late])
    assert (report["bar_count"], report["counts"]["bought"]) == ((2, 2) if other is None else (1, 1))
    assert report["bars"][0]["text"] == SCHEDULE_TEXT["filled"]


def test_an_arm_with_no_number_cannot_tell_its_receipts_from_another_arms():
    unnumbered = SimpleNamespace(**{**vars(ARMED), "arm_id": None})
    bought, late = _tick(HOUR, "filled"), _journaled_late(2 * HOUR)
    for record in (bought, late):
        record["detail"]["installment"]["arm_id"] = None
    report = _project(bought, armed=unnumbered, late=[late])
    assert [(bar["outcome"], bar["text"]) for bar in report["bars"]] == [("unknown", UNKNOWN_TEXT["other_arm"])]


def test_a_protection_hold_names_the_armed_settings_only_when_its_tick_checked_them(home, monkeypatch):
    plan = paper.plan(every=1)
    plan["risk"]["protections"] = {"version": 1, "cooldown": {"lock_bars": 2}}
    paper.arm(home, plan)
    prices = ("10", "10", "8", "10")
    for i in range(1, 5):
        paper.step(home, monkeypatch, *prices[:i])
    cooldown = read(home)["bars"][3]
    assert (cooldown["outcome"], cooldown["code"]) == ("blocked", "cooldown")
    assert cooldown["text"].startswith(CODE_TEXT["cooldown"] + " As armed, this strategy ")

    def another_check(records):
        records[3]["detail"]["protection_ref"] = "0" * 64

    tamper(monkeypatch, home, another_check)
    assert read(home)["bars"][3]["text"] == CODE_TEXT["cooldown"] + " " + SETTINGS_UNKNOWN


def test_a_journal_record_of_another_arm_is_unknown_on_the_real_journal(home, monkeypatch):
    paper.arm(home, paper.plan(every=1))
    paper.step(home, monkeypatch, "10")

    def earlier_arm(records):
        records[0]["detail"]["installment"]["arm_id"] = "an-earlier-arm"

    tamper(monkeypatch, home, earlier_arm)
    (bar,) = read(home)["bars"]
    assert (bar["outcome"], bar["code"], bar["text"]) == ("unknown", "unknown", UNKNOWN_TEXT["other_arm"])


def _scheduled_eth_run(home: Path, *, paused: tuple[int, ...] = (6,)) -> None:
    """The engine's own paper ticks of the recurring ETH plan over the J10 day, one bar at a time.

    New buys are paused while the tick of a bar in ``paused`` runs. The browser spec seeds its home with this.
    """
    _arm_eth(home, ETH_SCHEDULE)
    service = PaperService(home=home)
    for index in range(len(J10_ROWS)):
        if index in paused:
            assert service.pause_entries(venue="coinbase", pair="ETH-USD").ok
        _tick_engine(home, "coinbase", HEADER, J10_ROWS[: index + 1])
        if index in paused:
            assert service.resume_entries(venue="coinbase", pair="ETH-USD").ok


def test_the_j10_schedule_reads_its_buys_its_pause_and_its_stop_bar_by_bar(home, monkeypatch):
    monkeypatch.setattr(run, "_now_seconds", REAL_NOW)
    _scheduled_eth_run(home)
    body = project_replay_compare(home, venue="coinbase", pair="ETH-USD", page=ComparisonPage(None, 25))
    assert body["unavailable"]["code"] == "scheduled_plan" and body["window"]["paper_ticks"] == 24
    report = body["scheduled"]
    assert report["counts"] == {"bought": 2, "sold": 1, "waited": 20, "blocked": 1, "unknown": 0}
    assert report["codes"] == {
        "exit": 3,
        "filled": 2,
        "flat": 3,
        "not_due": 12,
        "paused": 1,
        "protection": 1,
        "warmup": 2,
    }
    bars = {bar["index"]: bar for bar in report["bars"]}
    assert [(bars[n]["outcome"], bars[n]["code"]) for n in (4, 6, 8, 10)] == [
        ("bought", "filled"),
        ("blocked", "paused"),
        ("bought", "filled"),
        ("sold", "protection"),
    ]
    assert bars[6]["text"] == SCHEDULE_TEXT["paused"] and Decimal(bars[10]["stop_sold"]) > 0
    assert (bars[10]["allocated"], bars[10]["cap"]) == ("100", "200")
    assert report["first_blocked"]["index"] == 6 and report["page"]["start"] == 0


def test_changed_pack_bytes_never_expose_receipts(home, monkeypatch):
    paper.arm(home, paper.plan(every=1))
    paper.step(home, monkeypatch, "10")
    path = Path(config.load_config(home).armed[0].pack_path)
    path.write_bytes(path.read_bytes() + b" ")
    body = project_replay_compare(home, **paper.MARKET, page=ComparisonPage(None, 10))
    assert "scheduled" not in body and body["unavailable"]["code"] == "pack_changed_since_arm"


def _binance_schedule(home):
    _seed_rules(home, "binance", "BTCUSDT", "BTC", "USDT")
    plan = paper.plan(every=1)
    plan["markets"] = [{"venue": "binance", "pair": "BTCUSDT"}]
    path = home / "btc-schedule.json"
    path.write_text(json.dumps(plan), encoding="utf-8")
    assert PaperService(home=home).arm(path, venue="binance", mode="paper", paper_balance=Decimal(1000)).ok
    return path


def test_a_schedule_on_a_venue_the_replay_does_not_cover_reads_as_a_schedule(home, monkeypatch):
    _binance_schedule(home)
    candles = paper.fixture._cache(home, "binance", "BTCUSDT", "10")
    paper.fixture._real_tick(home, "binance", candles, monkeypatch)
    body = project_replay_compare(home, venue="binance", pair="BTCUSDT", page=ComparisonPage(None, 10))
    assert body["unavailable"]["code"] == "scheduled_plan"
    # The arm's own receipt of its first bar, read as this arm's.
    (bar,) = body["scheduled"]["bars"]
    assert (bar["outcome"], bar["code"], bar["text"]) == ("waited", "warmup", SCHEDULE_TEXT["warmup"])


@pytest.mark.parametrize("damage", ["changed", "missing"])
def test_another_venue_still_reads_venue_not_supported_when_its_pack_cannot_be_read(home, damage):
    path = _binance_schedule(home)
    if damage == "changed":
        path.write_bytes(path.read_bytes() + b" ")
    else:
        path.unlink()
    for page in (None, ComparisonPage(None, 10)):
        body = project_replay_compare(home, venue="binance", pair="BTCUSDT", page=page)
        assert body["unavailable"]["code"] == "venue_not_supported_for_replay"


def test_the_schedule_and_its_review_stay_behind_the_workstation_session(home, monkeypatch):
    from tests.test_ns06_api import _bootstrap_and_get_csrf, _build_app
    from tests.test_strategy_review_decision_log import _post

    paper.arm(home, paper.plan(every=1, amount="0.001"))
    paper.step(home, monkeypatch, "10")
    app = _build_app(home)
    path = "/api/v1/paper/replay-compare?venue=kraken&pair=SUIUSD&start=first&limit=1&refusal_code=minimum_not_met"
    assert _get(app, path, session=None)[0] == 403
    csrf = _bootstrap_and_get_csrf(app, "boot-test-token")
    auth = next(iter(app.state.krellbot.sessions))
    before = _tree(home)
    status, body = _get(app, path, session=auth)
    assert status == 200 and body["unavailable"]["code"] == "scheduled_plan"
    (bar,) = body["scheduled"]["bars"]
    assert (bar["outcome"], bar["code"], bar["text"]) == ("blocked", "minimum_not_met", CODE_TEXT["minimum_not_met"])
    assert before == _tree(home)
    # A filter needs a paged read, as for any comparison.
    status, body = _get(app, "/api/v1/paper/replay-compare?venue=kraken&pair=SUIUSD&refusal_code=x", session=auth)
    assert (status, body["code"]) == (400, "invalid_refusal_filter")
    # A strategy review has no comparison to decide on: it reads the same reason, and refuses a decision with it.
    status, review = _get(app, "/api/v1/paper/strategy-review?venue=kraken&pair=SUIUSD", session=auth)
    assert (status, review["evidence"], review["unavailable"]["code"]) == (200, None, "scheduled_plan")
    keep = {"venue": "kraken", "pair": "SUIUSD", "review_key": "0" * 64, "decision": "keep", "reason": "Keep it."}
    status, refused = _post(app, csrf, auth, keep)
    assert (status, refused["code"], refused["message"]) == (
        409,
        "scheduled_plan",
        UNAVAILABLE_MESSAGES["scheduled_plan"],
    )
