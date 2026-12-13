"""Recurring spot plans use the real offline tick, journal, stops and wallet."""

from decimal import Decimal

import pytest

from krellbot import config, journal
from krellbot.application import live_gate
from krellbot.application.paper import PaperService, project_armed_size_preview
from krellbot.application.strategy import StrategyDraftService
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
