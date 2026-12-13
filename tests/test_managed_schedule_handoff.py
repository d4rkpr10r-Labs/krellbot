"""A new arm takes over existing exposure without reviving the old entry instruction."""

import json
from decimal import Decimal

import pytest

from krellbot import config
from krellbot.application import live_gate
from krellbot.application.paper import PaperService
from tests.test_paper_plan_examples import examples, paper
from tests.test_pinned_paper_exits import step

pytestmark = pytest.mark.usefixtures("fresh_keyring")


def rearm(home, doc):
    (previous,) = config.load_config(home).armed
    assert PaperService(home).disarm(**paper.MARKET).ok
    assert config.tick_records(home)[0].entries_paused
    paper.arm(home, doc)
    (current,) = config.load_config(home).armed
    assert current.arm_id != previous.arm_id and not current.entries_paused


def last(home):
    return paper.fixture._tick_records(home)[-1]["detail"]["installment"]


@pytest.mark.parametrize("duration", [6, 8])
def test_original_open_time_and_current_duration_survive_repeated_transfers(home, monkeypatch, duration):
    plan = examples()["timed"]
    paper.arm(home, plan)
    step(home, monkeypatch, "9")
    opened = last(home)["first_buy_ms"]
    plan["execution"]["time_exit_bars"] = duration
    rearm(home, plan)
    step(home, monkeypatch, "9", "9")
    slot = last(home)
    assert slot["first_buy_ms"] == opened and slot["time_exit_ms"] == opened + duration * 3600000
    rearm(home, plan)
    live_gate.engage_kill(home, reason="reduce", now=1)
    for n in range(3, duration + 1):
        state = step(home, monkeypatch, *(["9"] * n))
        assert len(state["recent_fills"]) == 1
    closed = step(home, monkeypatch, *(["9"] * (duration + 1)))
    assert [f["side"] for f in closed["recent_fills"]] == ["buy", "sell"]
    assert Decimal(closed["balances"]["SUI"]) == 0 and not closed["open_orders"]
    assert last(home)["reason"] == "time_exit"
    assert live_gate.freeze_state(home).engaged


@pytest.mark.parametrize("sold", [False, True])
def test_scaled_order_retains_cost_and_completed_targets_across_a_managed_stop(home, monkeypatch, sold):
    plan = examples()["scaled"]
    paper.arm(home, plan)
    closes = ["10", "10"]
    step(home, monkeypatch, *closes[:1])
    step(home, monkeypatch, *closes)
    average = last(home)["ladder"]["average"]
    if sold:
        closes.append("10.6")
        step(home, monkeypatch, *closes)
    rearm(home, plan)
    live_gate.engage_kill(home, reason="reduce", now=1)
    closes.append("10.7")
    partial = step(home, monkeypatch, *closes)
    assert last(home)["ladder"]["average"] == average
    assert [f["side"] for f in partial["recent_fills"]] == ["buy", "buy", "sell"]
    assert Decimal(partial["open_orders"][0]["qty"]) == Decimal(partial["balances"]["SUI"])
    closed = step(home, monkeypatch, *closes, "11.3")
    assert last(home)["ladder"]["targets_filled"] == [2]
    assert not closed["open_orders"] and Decimal(closed["balances"]["SUI"]) == 0


def test_a_rearm_cannot_double_the_cap_of_the_current_holding(home, monkeypatch):
    plan = examples()["recurring"]
    paper.arm(home, plan)
    for n in range(1, 4):
        step(home, monkeypatch, *(["10"] * n))
    assert last(home)["allocated"] == "60"
    rearm(home, plan)
    state = step(home, monkeypatch, *(["10"] * 4))
    assert len(state["recent_fills"]) == 3
    assert last(home)["reason"] == "cap_reached"


def test_a_waiting_bid_is_never_reissued_by_the_next_arm(home, monkeypatch):
    plan = examples()["timed"]
    paper.arm(home, plan)
    step(home, monkeypatch, "9")
    for n in range(2, 7):
        step(home, monkeypatch, "9", *(["10.1"] * (n - 1)))
    assert last(home)["reason"] == "limit_waiting"
    rearm(home, plan)
    closed = step(home, monkeypatch, "9", *(["10.1"] * 5), "9")
    assert last(home)["reason"] == "time_exit"
    assert "limit" not in last(home)
    assert [row["side"] for row in closed["recent_fills"]] == ["buy", "sell"]


def test_unverified_clock_cannot_force_a_sale_of_the_held_position(home, monkeypatch):
    plan = examples()["timed"]
    paper.arm(home, plan)
    step(home, monkeypatch, "9")
    (old,) = config.load_config(home).armed
    rearm(home, plan)
    path = home / "run" / "paper-kraken.json"
    wallet = json.loads(path.read_bytes())
    wallet["installments"][old.arm_id]["first_buy_ms"] = 1
    path.write_text(json.dumps(wallet), encoding="utf-8")
    state = step(home, monkeypatch, "9", "9")
    assert len(state["recent_fills"]) == len(state["open_orders"]) == 1
    assert last(home)["reason"] == "holding_age_unknown"


def test_changed_entry_count_cannot_strand_the_remnant(home, monkeypatch):
    plan = examples()["scaled"]
    paper.arm(home, plan)
    step(home, monkeypatch, "10")
    assert last(home)["ladder"]["next_level"] == 1
    plan["execution"]["entries"] = [{**plan["execution"]["entries"][0], "weight_bps": 10000}]
    rearm(home, plan)
    live_gate.engage_kill(home, reason="reduce", now=1)
    state = step(home, monkeypatch, "10", "11.2")
    assert Decimal(state["balances"]["SUI"]) == 0 and not state["open_orders"]
    assert last(home)["reason"] == "take_profit"


@pytest.mark.parametrize("key,value", [("allocated", "0"), ("version", True), ("version", 1.0)])
def test_disputed_prior_allocation_cannot_authorize_new_spending(home, monkeypatch, key, value):
    plan = examples()["recurring"]
    paper.arm(home, plan)
    step(home, monkeypatch, "10")
    (old,) = config.load_config(home).armed
    rearm(home, plan)
    path = home / "run" / "paper-kraken.json"
    wallet = json.loads(path.read_bytes())
    wallet["installments"][old.arm_id][key] = value
    path.write_text(json.dumps(wallet), encoding="utf-8")
    state = step(home, monkeypatch, "10", "10")
    assert len(state["recent_fills"]) == len(state["open_orders"]) == 1
    assert last(home)["reason"] == "schedule_unknown"


def test_larger_cash_and_cap_cannot_expand_the_open_lot_after_restart(home, monkeypatch):
    from krellbot.application.strategy import StrategyDraftService

    plan = paper.plan(cap="300", every=1, risk="6")
    paper.arm(home, plan)
    step(home, monkeypatch, "10")
    first = last(home)
    assert Decimal(first["cap"]) == 60
    assert PaperService(home).disarm(**paper.MARKET).ok
    plan["execution"]["budget_schedule"]["cap_quote"] = "500"
    drafts = StrategyDraftService(home)
    revision = drafts.create(plan)["revision_id"]
    assert drafts.validate(revision)["runnable"]
    path, _ = drafts.pack_for_arm(revision)
    assert PaperService(home).arm(path, venue="kraken", mode="paper", paper_balance=Decimal(5000)).ok
    (active,) = config.load_config(home).armed
    assert Decimal(active.starting_cash) == 5000
    for n in range(2, 5):
        state = step(home, monkeypatch, *(["10"] * n))
        assert last(home)["anchor_ms"] == first["anchor_ms"]
        assert Decimal(last(home)["cap"]) == 60
    assert len(state["recent_fills"]) == 3
    assert Decimal(last(home)["allocated"]) == 60 and last(home)["reason"] == "cap_reached"


def test_new_flat_arm_starts_a_fresh_budget(home, monkeypatch):
    plan = examples()["recurring"]
    paper.arm(home, plan)
    step(home, monkeypatch, "10")
    first = last(home)
    stopped = step(home, monkeypatch, "10", "4")
    assert not Decimal(stopped["balances"]["SUI"])
    assert PaperService(home).disarm(**paper.MARKET).ok
    paper.arm(home, plan)
    step(home, monkeypatch, "10", "4", "10")
    assert last(home)["allocated"] == first["allocated"]
    assert last(home)["reason"] == "filled"
    assert last(home)["anchor_ms"] > first["anchor_ms"]


def test_non_due_arm_does_not_revive_a_limit_even_when_price_would_fill(home, monkeypatch):
    plan = examples()["timed"]
    plan["execution"]["time_exit_bars"] = 10
    paper.arm(home, plan)
    step(home, monkeypatch, "9")
    for n in range(2, 7):
        step(home, monkeypatch, "9", *(["10.1"] * (n - 1)))
    assert last(home)["limit"]["state"] == "waiting"
    rearm(home, plan)
    state = step(home, monkeypatch, "9", *(["10.1"] * 5), "9")
    assert len(state["recent_fills"]) == 1
    assert last(home)["reason"] == "not_due" and "limit" not in last(home)


def test_matching_symbol_and_qty_are_insufficient_for_handoff(home, monkeypatch):
    from krellbot.execution.recurring import previous_installment

    plan = examples()["timed"]
    paper.arm(home, plan)
    wallet = step(home, monkeypatch, "9")
    tick = paper.fixture._tick_records(home)[-1]
    rearm(home, plan)
    (active,) = config.load_config(home).armed
    qty = Decimal(wallet["balances"]["SUI"])

    def check(row):
        return previous_installment(wallet["installments"], [row], active, owned=qty)

    assert check(tick)["first_buy_ms"] == tick["bar_ts"]
    other = {**tick, "pack": "unrelated"}
    for row in (
        other,
        {**tick, "venue": "elsewhere"},
        {**tick, "detail": {**tick["detail"], "mode": "live"}},
        {**tick, "detail": {**tick["detail"], "owned_qty_after": "5"}},
        {**tick, "detail": {**tick["detail"], "entry_coid": "other"}},
    ):
        assert check(row) == {"schedule_unknown": True}
    prior_close = {**tick, "detail": {**tick["detail"], "owned_qty_after": "0"}}
    assert previous_installment(wallet["installments"], [tick, prior_close], active, owned=qty) == {
        "schedule_unknown": True
    }


def test_interrupted_feed_does_not_erase_the_prior_holding_clock(home, monkeypatch):
    plan = examples()["timed"]
    paper.arm(home, plan)
    step(home, monkeypatch, "9")
    opened = last(home)["first_buy_ms"]
    rearm(home, plan)
    live_gate.engage_kill(home, reason="reduce", now=1)
    fixture = paper.fixture
    csv = fixture._cache(home, "kraken", "SUIUSD")
    fixture._real_tick(home, "kraken", csv, monkeypatch, now=fixture.NOW_S + 3600)
    assert fixture._tick_records(home)[-1]["detail"]["reason"] == "no_candles"
    state = step(home, monkeypatch, *(["9"] * 7))
    assert last(home)["first_buy_ms"] == opened
    assert last(home)["reason"] == "time_exit"
    assert not Decimal(state["balances"]["SUI"]) and not state["open_orders"]


@pytest.mark.parametrize("revision", ["shorter", "no_targets", "same"])
def test_rearm_after_a_partial_sale_never_reopens_an_entry(home, monkeypatch, revision):
    plan = examples()["scaled"]
    paper.arm(home, plan)
    step(home, monkeypatch, "10")
    state = step(home, monkeypatch, "10", "10.6")
    assert last(home)["ladder"]["targets_filled"] == [1]
    assert [f["side"] for f in state["recent_fills"]] == ["buy", "sell"]
    old = Decimal(state["balances"]["SUI"])
    if revision == "shorter":
        plan["execution"]["take_profits"] = [{"gain_bps": 1000, "weight_bps": 10000}]
    elif revision == "no_targets":
        plan["execution"].pop("take_profits")
    rearm(home, plan)
    state = step(home, monkeypatch, "10", "10.6", "10.7")
    assert Decimal(state["balances"]["SUI"]) == old
    assert last(home)["reason"] == "scaling_out"
