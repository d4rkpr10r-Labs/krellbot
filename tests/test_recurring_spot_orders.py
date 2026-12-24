"""Recurring spot plans use the real offline tick, journal, stops and wallet."""

import json
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot import config, journal
from krellbot.application import live_gate
from krellbot.application.paper import PaperService, project_armed_size_preview, project_pack_size_preview
from krellbot.application.strategy import StrategyDraftService
from krellbot.run.reconcile import OwnershipIdentity, project_ownership
from tests import test_entry_size_preview_matches_tick_sizing as fixture

pytestmark = pytest.mark.usefixtures("fresh_keyring")
MARKET = {"venue": "kraken", "pair": "SUIUSD"}


def plan(*, cap="60", amount="25", every=2, risk="50"):
    return {
        **fixture._pack(**MARKET, cap=risk, pack_id="scheduled-sui"),
        "schema_version": 1.1,
        "entry": ["close", ">", 9],
        "exit": ["sma2", "<", 1],
        "execution": {
            "entries": [{"order_type": "market", "time_in_force": "ioc", "weight_bps": 10000}],
            "budget_schedule": {"every_bars": every, "installment_quote": amount, "cap_quote": cap},
        },
    }


def arm(home, pack):
    fixture._sol_like_rules(home, "kraken", "SUIUSD")
    drafts = StrategyDraftService(home)
    revision = drafts.create(pack)["revision_id"]
    saved = drafts.validate(revision)
    assert saved["runnable"], saved
    path, data = drafts.pack_for_arm(revision)
    assert data == pack
    result = PaperService(home=home).arm(path, venue="kraken", mode="paper", paper_balance=Decimal(1000))
    assert result.ok, result.message
    drafts.mark_deployed(revision)
    assert drafts.get(revision)["runnable"]


def step(home, monkeypatch, *closes):
    candles = fixture._cache(home, "kraken", "SUIUSD", "10", *closes)
    fixture._real_tick(home, "kraken", candles, monkeypatch, now=fixture.NOW_S + (len(closes) - 1) * 3600)
    return fixture._tick_records(home)[-1]["detail"]["installment"]


def test_second_buy_resting_stop_cap_and_restart(home, monkeypatch):
    arm(home, plan())
    receipts = [step(home, monkeypatch, *(["10"] * n)) for n in range(1, 8)]
    assert [row["outcome"] for row in receipts] == [
        "filled",
        "waiting",
        "filled",
        "waiting",
        "filled",
        "waiting",
        "skipped",
    ]
    assert receipts[-1]["reason"] == "cap_reached"
    assert [row["budget"] for row in receipts if row["outcome"] == "filled"] == ["25", "25", "10"]
    wallet = fixture._wallet(home, "kraken")
    assert len(wallet["recent_fills"]) == 3
    assert 0 < 1000 - Decimal(wallet["balances"]["USD"]) <= 60
    (stop,) = wallet["open_orders"]
    assert Decimal(stop["qty"]) == Decimal(wallet["balances"]["SUI"])
    assert Decimal(fixture._tick_records(home)[-1]["detail"]["owned_qty_after"]) == Decimal(stop["qty"])
    assert "cap reached" in journal.summarize_record(fixture._tick_records(home)[-1])
    # Same closed bar, fresh process state. A repeated tick cannot consume another installment.
    step(home, monkeypatch, *(["10"] * 7))
    assert len(fixture._tick_records(home)) == 7
    assert fixture._wallet(home, "kraken") == wallet
    assert project_armed_size_preview(home, **MARKET, now=fixture.NOW_S)["state"] == "scheduled"
    step(home, monkeypatch, *(["10"] * 7), "8")
    flat = fixture._wallet(home, "kraken")
    assert not flat["open_orders"] and Decimal(flat["balances"]["SUI"]) == 0
    assert flat["recent_fills"][-1]["side"] == "sell"


def test_signal_freeze_and_gap_receipts_never_catch_up(home, monkeypatch):
    arm(home, plan(every=1))
    assert step(home, monkeypatch, "8")["reason"] == "flat"
    assert step(home, monkeypatch, "8", "10")["outcome"] == "filled"
    after_gap = step(home, monkeypatch, "8", "10", "10", "10", "10")
    assert after_gap["missed_slots"] == 2
    assert after_gap["allocated"] == "50"
    live_gate.engage_kill(home, reason="test", now=fixture.NOW_S)
    frozen = step(home, monkeypatch, "8", "10", "10", "10", "10", "10")
    assert frozen["reason"] == "frozen"
    assert len(fixture._wallet(home, "kraken")["recent_fills"]) == 2


def test_permissions_and_minimum_refusals_do_not_spend_budget(home, monkeypatch):
    arm(home, plan(amount="0.001", every=1))
    refused = step(home, monkeypatch, "10")
    assert refused["outcome"] == "skipped" and refused["allocated"] == "0"
    assert refused["reason"] == "minimum_not_met"
    state = config.load_config(home)
    state.armed[0].entries_paused = True
    config.save_config(home, state)
    assert step(home, monkeypatch, "10", "10")["reason"] == "paused"


def test_arm_risk_cap_is_an_aggregate_ceiling(home, monkeypatch):
    arm(home, plan(every=1, amount="20", risk="3"))
    assert step(home, monkeypatch, "10")["budget"] == "20"
    assert step(home, monkeypatch, "10", "10")["budget"] == "10"
    assert step(home, monkeypatch, "10", "10", "10")["reason"] == "cap_reached"
    assert Decimal(fixture._wallet(home, "kraken")["balances"]["USD"]) >= 970


def test_higher_execution_quote_cannot_overdraw_an_installment(home, monkeypatch):
    from krellbot.venues.paper import PaperVenue

    arm(home, plan())
    monkeypatch.setattr(PaperVenue, "_last_close_for", lambda self, pair: Decimal(21))
    refused = step(home, monkeypatch, "10")
    assert refused["outcome"] == "skipped" and refused["reason"] == "budget_exceeded"
    wallet = fixture._wallet(home, "kraken")
    assert wallet["balances"]["USD"] == "1000"
    assert not wallet["recent_fills"] and not wallet["open_orders"]


def test_a_lower_entry_price_cannot_lower_the_stop(home, monkeypatch):
    arm(home, plan(every=1))
    step(home, monkeypatch, "10")
    before = fixture._wallet(home, "kraken")["open_orders"][0]
    assert step(home, monkeypatch, "10", "9.9")["outcome"] == "filled"
    (after,) = fixture._wallet(home, "kraken")["open_orders"]
    assert after["stop_price"] == before["stop_price"]
    assert Decimal(after["qty"]) > Decimal(before["qty"])


def test_paper_cli_accepts_supported_schedules_only(home):
    import json

    from krellbot.cli import cmd_arm

    fixture._sol_like_rules(home, "kraken", "SUIUSD")
    path = home / "plan.json"
    pack = plan()
    args = [str(path), "--venue", "kraken", "--mode", "paper", "--paper-balance", "1000"]
    path.write_text(json.dumps(pack))
    assert cmd_arm(args) == 0
    assert config.load_config(home).armed[0].mode == "paper"


def test_dispatch_rejects_scheduled_context_outside_paper(home):
    from krellbot.run import _dispatch_place
    from krellbot.storage.outbox import ModeError

    with pytest.raises(ModeError, match="paper-only"):
        _dispatch_place(
            home=home, mode="live", venue="kraken", coid="never-send", body="{}", venue_obj=None, scheduled=object()
        )
    assert not (home / "ops.sqlite").exists()


def test_skipped_bars_only_advance_the_clock_in_the_journal(home, monkeypatch):
    arm(home, plan(every=2))
    skipped = step(home, monkeypatch, "8")
    assert skipped["reason"] == "flat"
    assert not fixture._wallet(home, "kraken").get("installments")
    assert step(home, monkeypatch, "8", "10")["reason"] == "not_due"
    filled = step(home, monkeypatch, "8", "10", "10")
    assert filled["outcome"] == "filled"
    assert filled["anchor_ms"] == skipped["anchor_ms"]
    assert next(iter(fixture._wallet(home, "kraken")["installments"].values())) == filled


IDENTITY = OwnershipIdentity(pack_id="scheduled-sui", venue="kraken", pair="SUIUSD", mode="paper")


def arm_with_shipped_rules(home, pack):
    """Arm as ``arm`` does, with no rules snapshot: SUIUSD then uses Kraken's built-in 5 SUI minimum."""
    drafts = StrategyDraftService(home)
    revision = drafts.create(pack)["revision_id"]
    assert drafts.validate(revision)["runnable"]
    path, _data = drafts.pack_for_arm(revision)
    result = PaperService(home=home).arm(path, venue="kraken", mode="paper", paper_balance=Decimal(1000))
    assert result.ok, result.message


def tick_on(home, monkeypatch, *closes):
    """One offline tick over exactly these closed hourly bars. Returns every tick record."""
    candles = fixture._cache(home, "kraken", "SUIUSD", *closes)
    fixture._real_tick(home, "kraken", candles, monkeypatch, now=fixture.NOW_S + (len(closes) - 2) * 3600)
    return fixture._tick_records(home)


def bought(wallet):
    return sum((Decimal(f["qty"]) for f in wallet["recent_fills"] if f["side"] == "buy"), Decimal(0))


@pytest.mark.parametrize(
    ("every", "closes"),
    [
        pytest.param(1, ["3.50"] * 4 + ["4.00", "4.50"], id="every-bar"),
        pytest.param(2, ["3.50"] * 6 + ["4.00", "4.50"], id="docs-example-every-two-bars"),
    ],
)
def test_the_stop_rises_on_a_due_bar_whose_installment_is_refused(home, monkeypatch, every, closes):
    # At 3.50 an installment of 25 buys about 7.1 SUI. The clipped last one of 10
    # buys about 2.8, under the 5 SUI minimum, so every later due bar refuses it.
    arm_with_shipped_rules(home, {**plan(every=every), "entry": ["close", ">", 1]})
    for n in range(2, len(closes) + 1):
        records = tick_on(home, monkeypatch, *closes[:n])
    assert records[-1]["detail"]["installment"]["reason"] == "minimum_not_met"
    wallet = fixture._wallet(home, "kraken")
    assert [fill["side"] for fill in wallet["recent_fills"]] == ["buy", "buy"]
    (stop,) = wallet["open_orders"]
    assert Decimal(stop["qty"]) == bought(wallet)
    assert Decimal(stop["stop_price"]) == Decimal("4.50") * Decimal("0.95")


def test_a_stop_filled_after_a_repair_and_an_installment_debits_the_whole_position(home, monkeypatch):
    arm(home, plan(every=1, cap="50"))
    assert step(home, monkeypatch, "10")["outcome"] == "filled"
    wallet_path = home / "run" / "paper-kraken.json"
    state = json.loads(wallet_path.read_text(encoding="utf-8"))
    state["open_orders"] = []  # The position is owned with no stop resting.
    wallet_path.write_text(json.dumps(state), encoding="utf-8")
    receipts = [step(home, monkeypatch, *(["10"] * n)) for n in (2, 3)]
    step(home, monkeypatch, "10", "10", "10", "9")  # The bar's low reaches the stop.
    wallet = fixture._wallet(home, "kraken")
    assert Decimal(wallet["balances"]["SUI"]) == 0 and not wallet["open_orders"]
    assert Decimal(fixture._tick_records(home)[-1]["detail"]["stop_qty"]) == bought(wallet)
    assert project_ownership(home, IDENTITY).attributable_qty == 0
    # The repair tick adds nothing. The next due bar buys under the repaired stop.
    assert [(row["outcome"], row["reason"]) for row in receipts] == [("skipped", "protection"), ("filled", "filled")]


@pytest.mark.parametrize("rerun", ["same_bar", "next_bar"])
def test_an_installment_whose_tick_record_was_lost_is_journaled_once_from_its_receipt(home, monkeypatch, rerun):
    arm(home, plan(every=2))
    step(home, monkeypatch, "10")
    step(home, monkeypatch, "10", "10")
    append = journal.append

    def lose_filled_records(record):
        slot = record["detail"].get("installment")
        if isinstance(slot, dict) and slot.get("outcome") == "filled":
            raise OSError("journal write failed after the send")
        return append(record)

    monkeypatch.setattr(journal, "append", lose_filled_records)
    with pytest.raises(OSError):
        step(home, monkeypatch, "10", "10", "10")
    monkeypatch.setattr(journal, "append", append)
    lost = fixture._wallet(home, "kraken")["recent_fills"][-1]
    assert lost["side"] == "buy"
    assert all(row["detail"].get("entry_coid") != lost["coid"] for row in fixture._tick_records(home))

    closes = ["10"] * (3 if rerun == "same_bar" else 4)
    step(home, monkeypatch, *closes)
    records = fixture._tick_records(home)
    step(home, monkeypatch, *closes)
    assert fixture._tick_records(home) == records
    named = [row["detail"] for row in records if row["detail"].get("entry_coid") == lost["coid"]]
    assert [Decimal(detail["entry_qty"]) for detail in named] == [Decimal(lost["qty"])]
    wallet = fixture._wallet(home, "kraken")
    assert [fill["side"] for fill in wallet["recent_fills"]] == ["buy", "buy"]
    assert project_ownership(home, IDENTITY).attributable_qty == bought(wallet)
    step(home, monkeypatch, *closes, "9")  # The one stop now covering both installments fills.
    assert Decimal(fixture._tick_records(home)[-1]["detail"]["stop_qty"]) == bought(wallet)
    assert project_ownership(home, IDENTITY).attributable_qty == 0


def close_position_on(home, *closes):
    """Close position while the latest closed bar is ``step``'s last over ``closes``, before any tick of it."""
    from krellbot import run
    from krellbot.application.paper import build_paper_rules_provider
    from krellbot.venues.paper import PaperVenue

    bars = [fixture._bar(i, close) for i, close in enumerate(("10", *closes))]
    now = float(fixture.NOW_S + (len(closes) - 1) * 3600)
    wallet = PaperVenue(
        "kraken",
        rules_provider=build_paper_rules_provider(home, "kraken"),
        candle_reader=lambda _venue, _pair: bars,
        home=home,
        starting_cash=Decimal(1000),
        clock=lambda: now,
        timeframe_for_pair=lambda _pair: "1h",
    )
    return run.close_position(
        venue="kraken",
        pair="SUIUSD",
        confirmation="SUIUSD",
        open_venue=lambda _armed: (wallet, lambda _venue, _pair: bars),
        home=home,
        clock=lambda: now,
    )


def second_installment_with_its_tick_record_lost(home, monkeypatch):
    """Two installments, the second's tick record lost after the wallet filled it (bar 3). Returns its fill."""
    arm(home, plan(every=2))
    step(home, monkeypatch, "10")
    step(home, monkeypatch, "10", "10")
    append = journal.append

    def lose_filled_records(record):
        slot = record["detail"].get("installment")
        if isinstance(slot, dict) and slot.get("outcome") == "filled":
            raise OSError("journal write failed after the send")
        return append(record)

    monkeypatch.setattr(journal, "append", lose_filled_records)
    with pytest.raises(OSError):
        step(home, monkeypatch, "10", "10", "10")
    monkeypatch.setattr(journal, "append", append)
    lost = fixture._wallet(home, "kraken")["recent_fills"][-1]
    assert lost["side"] == "buy"
    return lost


@pytest.mark.parametrize("closed_on", ["installment_bar", "later_bar"])
def test_close_position_after_an_installments_tick_record_was_lost_leaves_the_journal_owning_nothing(
    home, monkeypatch, closed_on
):
    lost = second_installment_with_its_tick_record_lost(home, monkeypatch)

    # Before the run's next check, the person closes the position. Its one stop
    # covers both installments, so Close sells both.
    closes = ["10"] * (3 if closed_on == "installment_bar" else 4)
    result = close_position_on(home, *closes)
    assert (result.ok, result.code) == (True, "position_closed")
    wallet = fixture._wallet(home, "kraken")
    assert result.sold_qty == bought(wallet)
    assert Decimal(wallet["balances"]["SUI"]) == 0 and not wallet["open_orders"]

    step(home, monkeypatch, *closes)  # The run's next check.
    records = fixture._tick_records(home)
    step(home, monkeypatch, *closes)
    assert fixture._tick_records(home) == records
    named = [row["detail"] for row in records if row["detail"].get("entry_coid") == lost["coid"]]
    assert [Decimal(detail["entry_qty"]) for detail in named] == [Decimal(lost["qty"])]
    # The wallet holds nothing of the run, and neither does its journal.
    assert project_ownership(home, IDENTITY).attributable_qty == 0
    assert [fill["side"] for fill in fixture._wallet(home, "kraken")["recent_fills"]] == ["buy", "buy", "sell"]


def test_a_close_after_the_stop_sold_a_lost_installment_sells_none_of_the_wallets_other_units(home, monkeypatch):
    lost = second_installment_with_its_tick_record_lost(home, monkeypatch)
    external = Decimal(1)  # SUI in the same paper wallet that the run never bought
    wallet_path = home / "run" / "paper-kraken.json"
    state = json.loads(wallet_path.read_text(encoding="utf-8"))
    state["balances"]["SUI"] = str(Decimal(state["balances"]["SUI"]) + external)
    wallet_path.write_text(json.dumps(state), encoding="utf-8")

    # Bar 4's low reaches the one stop: the wallet sells both installments as Close reads it.
    result = close_position_on(home, "10", "10", "10", "9")
    assert (result.ok, result.effect, result.code) == (False, "refused", "nothing_to_close")
    wallet = fixture._wallet(home, "kraken")
    assert Decimal(wallet["balances"]["SUI"]) == external
    assert [fill["side"] for fill in wallet["recent_fills"]] == ["buy", "buy", "sell"]

    step(home, monkeypatch, "10", "10", "10", "9")  # The run's next check debits the stop's fill.
    records = fixture._tick_records(home)
    step(home, monkeypatch, "10", "10", "10", "9")
    assert fixture._tick_records(home) == records
    named = [row["detail"] for row in records if row["detail"].get("entry_coid") == lost["coid"]]
    assert [Decimal(detail["entry_qty"]) for detail in named] == [Decimal(lost["qty"])]
    assert [Decimal(row["detail"]["stop_qty"]) for row in records if Decimal(row["detail"]["stop_qty"])] == [
        bought(wallet)
    ]
    assert project_ownership(home, IDENTITY).attributable_qty == 0
    assert Decimal(fixture._wallet(home, "kraken")["balances"]["SUI"]) == external


@pytest.mark.parametrize("failure", ["plan_check", "arm_identity"])
def test_a_plan_failing_the_tick_check_holds_entries_while_exits_and_later_runs_go_on(home, monkeypatch, failure):
    arm(home, {**plan(every=1), "exit": ["close", "<", "sma2"]})
    fixture._sol_like_rules(home, "kraken", "SOLUSD")
    fixture._arm(home, "kraken", "SOLUSD", balance="1000", cap="10", pack_id="later-run")
    (first,) = [r for r in tick_on(home, monkeypatch, "10", "10") if r["pack"] == "scheduled-sui"]
    assert first["detail"]["installment"]["outcome"] == "filled"
    held = Decimal(fixture._wallet(home, "kraken")["balances"]["SUI"])
    state = config.load_config(home)
    (armed,) = [a for a in state.armed if a.pack_id == "scheduled-sui"]
    if failure == "plan_check":
        path = Path(armed.pack_path)
        edited = {**json.loads(path.read_text(encoding="utf-8")), "origin": "/home/demo/notes.txt"}
        path.write_text(json.dumps(edited), encoding="utf-8")
    else:
        armed.arm_id = None
        config.save_config(home, state)

    records = tick_on(home, monkeypatch, "10", "10", "10")  # An installment would be due.
    bar = fixture.T0_MS + 2 * fixture.HOUR_MS
    (held_tick,) = [r for r in records if r["pack"] == "scheduled-sui" and r["bar_ts"] == bar]
    assert held_tick["detail"]["intent_refused"] == "plan_refused"
    assert "installment" not in held_tick["detail"]
    assert "plan_refused" in journal.summarize_record(held_tick)
    assert [r["pack"] for r in records if r["bar_ts"] == bar] == ["scheduled-sui", "later-run"]
    assert [fill["side"] for fill in fixture._wallet(home, "kraken")["recent_fills"]] == ["buy"]

    records = tick_on(home, monkeypatch, "10", "10", "10", "9.8")  # Below its two-bar average: exit.
    (exit_tick,) = [r for r in records if r["pack"] == "scheduled-sui" and r["bar_ts"] == bar + fixture.HOUR_MS]
    assert exit_tick["detail"]["reason"] == "exit"
    assert Decimal(exit_tick["detail"]["exit_qty"]) == held
    assert Decimal(fixture._wallet(home, "kraken")["balances"]["SUI"]) == 0
    assert any(r["pack"] == "later-run" and r["bar_ts"] == bar + fixture.HOUR_MS for r in records)

    # Flat on a bar its rules would buy on: a refused plan never becomes one v1 entry.
    records = tick_on(home, monkeypatch, "10", "10", "10", "9.8", "10")
    (flat_tick,) = [r for r in records if r["pack"] == "scheduled-sui" and r["bar_ts"] == bar + 2 * fixture.HOUR_MS]
    assert (flat_tick["detail"]["reason"], flat_tick["detail"]["intent_refused"]) == ("entry", "plan_refused")
    assert Decimal(flat_tick["detail"]["entry_qty"]) == 0
    assert Decimal(fixture._wallet(home, "kraken")["balances"]["SUI"]) == 0


# ---- a new arm buys its first installment only from a flat position ----------------
#
# The budget belongs to the arm number. An apply, a stop and a start, or a plan
# armed over a v1 run's position makes a new arm that owns what the strategy
# holds, so it waits until the strategy is flat before it buys, as a v1 entry does.


def v1(*, risk="50"):
    """The plan's strategy as a v1 pack: one signal entry while flat, and no schedule."""
    return {
        **fixture._pack(**MARKET, cap=risk, pack_id="scheduled-sui"),
        "entry": ["close", ">", 9],
        "exit": ["sma2", "<", 1],
    }


def check(home, monkeypatch, *closes):
    """``step`` for any run on the market: the last tick record's detail."""
    candles = fixture._cache(home, "kraken", "SUIUSD", "10", *closes)
    fixture._real_tick(home, "kraken", candles, monkeypatch, now=fixture.NOW_S + (len(closes) - 1) * 3600)
    return fixture._tick_records(home)[-1]["detail"]


def apply(home, pack):
    """Save ``pack`` as a revision, validate it and apply it to the paper run on the market in one step."""
    drafts = StrategyDraftService(home)
    revision = drafts.create(pack)["revision_id"]
    assert drafts.validate(revision)["runnable"]
    path, _data = drafts.pack_for_arm(revision)
    running = config.find_armed(config.load_config(home), "kraken", "SUIUSD")
    result = PaperService(home=home).apply_revision(
        path, venue="kraken", pair="SUIUSD", running_revision_id=running.pack_sha256
    )
    assert (result.ok, result.code) == (True, "revision_applied"), result.message
    applied = config.find_armed(config.load_config(home), "kraken", "SUIUSD")
    assert applied.arm_id != running.arm_id and applied.owned_qty == running.owned_qty


def spent(home):
    return 1000 - Decimal(fixture._wallet(home, "kraken")["balances"]["USD"])


def test_an_applied_revision_buys_no_installment_until_the_run_is_flat(home, monkeypatch):
    arm(home, plan(every=1))
    assert [step(home, monkeypatch, *(["10"] * n))["budget"] for n in (1, 2, 3)] == ["25", "25", "10"]
    assert step(home, monkeypatch, *(["10"] * 4))["reason"] == "cap_reached"
    before = spent(home)
    apply(home, {**plan(every=1), "label": "Scheduled SUI, renamed"})

    held = [step(home, monkeypatch, *(["10"] * n)) for n in (5, 6)]
    assert [(row["outcome"], row["reason"], row["allocated"]) for row in held] == [("skipped", "holding", "0")] * 2
    assert "installment skipped (holding)" in journal.summarize_record(fixture._tick_records(home)[-1])
    assert [fill["side"] for fill in fixture._wallet(home, "kraken")["recent_fills"]] == ["buy"] * 3
    assert spent(home) == before <= 60
    assert project_armed_size_preview(home, **MARKET, now=fixture.NOW_S)["state"] == "holding"

    check(home, monkeypatch, *(["10"] * 6), "8")  # The bar's low reaches the stop: it sells the whole position.
    assert Decimal(fixture._wallet(home, "kraken")["balances"]["SUI"]) == 0
    restart = step(home, monkeypatch, *(["10"] * 6), "8", "10")
    assert (restart["outcome"], restart["budget"], restart["allocated"], restart["cap"]) == ("filled", "25", "25", "60")


def test_a_plan_applied_over_a_v1_position_buys_nothing_until_flat(home, monkeypatch):
    arm(home, v1())
    assert Decimal(check(home, monkeypatch, "10")["entry_qty"]) > 0  # The v1 entry buys with half the account.
    before = spent(home)
    assert 490 < before <= 500
    apply(home, plan(every=1))

    held = [step(home, monkeypatch, *(["10"] * n)) for n in (2, 3, 4)]
    assert [(row["outcome"], row["reason"]) for row in held] == [("skipped", "holding")] * 3
    assert [fill["side"] for fill in fixture._wallet(home, "kraken")["recent_fills"]] == ["buy"]
    assert spent(home) == before  # Never more than the 50% the run reserved.

    check(home, monkeypatch, "10", "10", "10", "10", "8")  # The stop sells the v1 position.
    restart = step(home, monkeypatch, "10", "10", "10", "10", "8", "10")
    assert (restart["outcome"], restart["allocated"], restart["cap"]) == ("filled", "25", "60")


def test_a_plan_armed_again_while_its_position_is_held_buys_nothing_until_flat(home, monkeypatch):
    arm(home, plan(every=1))
    assert step(home, monkeypatch, "10")["outcome"] == "filled"
    assert PaperService(home=home).disarm(venue="kraken", pair="SUIUSD").ok
    # Stopped, the run's exits and stop are still managed, and it buys nothing.
    assert step(home, monkeypatch, "10", "10")["reason"] == "paused"
    shown = project_pack_size_preview(
        home, venue="kraken", pack=plan(every=1), paper_balance=Decimal(1000), now=fixture.NOW_S
    )
    assert shown["state"] == "holding"

    arm(home, plan(every=1))  # The same plan again: a new arm that owns what the stopped run left.
    held = [step(home, monkeypatch, *(["10"] * n)) for n in (3, 4)]
    assert [(row["outcome"], row["reason"]) for row in held] == [("skipped", "holding")] * 2
    assert [fill["side"] for fill in fixture._wallet(home, "kraken")["recent_fills"]] == ["buy"]
    assert project_armed_size_preview(home, **MARKET, now=fixture.NOW_S)["state"] == "holding"


def test_a_plan_started_again_from_flat_buys_its_whole_schedule_again(home, monkeypatch):
    arm(home, plan(every=1))
    assert step(home, monkeypatch, "10")["outcome"] == "filled"
    check(home, monkeypatch, "10", "8")  # The stop sells it: flat.
    assert PaperService(home=home).disarm(venue="kraken", pair="SUIUSD").ok
    arm(home, plan(every=1))

    receipts = [step(home, monkeypatch, "10", "8", *(["10"] * n)) for n in (1, 2, 3, 4)]
    # Its second and third installments add to the position its own first one bought.
    assert [(row["outcome"], row["budget"]) for row in receipts[:3]] == [
        ("filled", "25"),
        ("filled", "25"),
        ("filled", "10"),
    ]
    assert receipts[3]["reason"] == "cap_reached"
    wallet = fixture._wallet(home, "kraken")
    (stop,) = wallet["open_orders"]
    assert Decimal(stop["qty"]) == Decimal(wallet["balances"]["SUI"]) > 0


@pytest.mark.parametrize("switch", ["apply", "stop_and_start"])
def test_an_installment_whose_tick_record_was_lost_before_a_new_arm_is_journaled_once_from_its_receipt(
    home, monkeypatch, switch
):
    lost = second_installment_with_its_tick_record_lost(home, monkeypatch)
    # Before the run's next check, a new arm number takes the run over. The
    # wallet's receipt still names the arm that bought.
    if switch == "apply":
        apply(home, {**plan(every=2), "label": "Scheduled SUI, renamed"})
    else:
        assert PaperService(home=home).disarm(venue="kraken", pair="SUIUSD").ok
        arm(home, plan(every=2))

    assert step(home, monkeypatch, *(["10"] * 4))["reason"] == "holding"
    records = fixture._tick_records(home)
    step(home, monkeypatch, *(["10"] * 4))
    assert fixture._tick_records(home) == records
    named = [row["detail"] for row in records if row["detail"].get("entry_coid") == lost["coid"]]
    assert [Decimal(detail["entry_qty"]) for detail in named] == [Decimal(lost["qty"])]
    assert project_ownership(home, IDENTITY).attributable_qty == bought(fixture._wallet(home, "kraken"))
    check(home, monkeypatch, *(["10"] * 4), "8")  # The one stop covering both installments sells them.
    assert Decimal(fixture._wallet(home, "kraken")["balances"]["SUI"]) == 0
    assert project_ownership(home, IDENTITY).attributable_qty == 0


def test_a_run_holding_a_position_it_did_not_buy_still_raises_its_stop_and_exits(home, monkeypatch):
    pack = {**plan(every=1), "exit": ["close", "<", "sma2"]}
    arm(home, pack)
    assert step(home, monkeypatch, "10")["outcome"] == "filled"
    apply(home, {**pack, "label": "Scheduled SUI, renamed"})

    assert step(home, monkeypatch, "10", "11")["reason"] == "holding"
    (stop,) = fixture._wallet(home, "kraken")["open_orders"]
    assert Decimal(stop["stop_price"]) == Decimal(11) * Decimal("0.95")
    exit_tick = check(home, monkeypatch, "10", "11", "10.5")  # Below its two-bar average: exit.
    assert (exit_tick["reason"], Decimal(exit_tick["exit_qty"])) == ("exit", Decimal(stop["qty"]))
    wallet = fixture._wallet(home, "kraken")
    assert Decimal(wallet["balances"]["SUI"]) == 0 and not wallet["open_orders"]


def test_a_later_runs_preview_counts_no_installment_for_a_plan_holding_what_it_did_not_buy(home, monkeypatch):
    arm(home, plan(every=1))
    fixture._sol_like_rules(home, "kraken", "SOLUSD")
    fixture._arm(home, "kraken", "SOLUSD", balance="1000", cap="10", pack_id="later-run")
    (first,) = [r for r in tick_on(home, monkeypatch, "10", "10") if r["pack"] == "scheduled-sui"]
    assert first["detail"]["installment"]["outcome"] == "filled"

    def earlier():
        shown = project_armed_size_preview(home, venue="kraken", pair="SOLUSD", now=fixture.NOW_S)
        return [(row["pack_id"], row["sizing"], row["spend"]) for row in shown["earlier_runs"]]

    # Holding what its own installment bought, the plan can buy again first.
    assert earlier() == [("scheduled-sui", "unpriced", "25")]
    apply(home, {**plan(every=1), "label": "Scheduled SUI, renamed"})
    assert earlier() == []
