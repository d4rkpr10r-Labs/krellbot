"""Only new exposure is frozen. Use local agent, scheduler and venue fixtures."""

from decimal import Decimal

import pytest

from krellbot import config, run
from krellbot.application import live_gate
from krellbot.application.markets import prediction_providers
from krellbot.application.paper import PaperService
from krellbot.application.prediction_runs import tick_scheduled_predictions
from krellbot.mcp import McpTools
from tests import test_agent_confirm_tickets as tickets
from tests import test_agent_paper_change_tools as changes
from tests import test_live_kill_switch_keeps_exits_and_stops as spot
from tests import test_prediction_market_workflow as events
from tests.test_markets_read_api import PAPER, call

workstation = events.workstation
states = pytest.mark.parametrize("frozen", [False, True])


@states
def test_direct_paper_arm(home, frozen):
    if frozen:
        spot._kill(home)
    rc = run.arm_pack(tickets._arm_pack(home), venue="kraken", mode="paper", paper_balance=Decimal(1000), home=home)
    assert rc == int(frozen)
    assert len(config.load_config(home).armed) == int(not frozen)


@states
@pytest.mark.parametrize("actor", ["krell", "mcp"])
@pytest.mark.parametrize("action", ["resume_entries", "paper_arm"])
def test_agent_entry(home, fresh_keyring, frozen, actor, action):
    changes._write_policy(home, mcp_allow_pause_resume=True)
    if action == "resume_entries":
        changes._save(home, changes._paper(home, entries_paused=True))
        params = changes.PAPER_MARKET
        core = changes._core(home)
    else:
        params = tickets._arm_params(home)
        _, _, core = tickets._krell_core(home)
    if actor == "krell":
        ticket = tickets._ticket(core.call(tickets.KRELL, action, params))
    if frozen:
        spot._kill(home)
    if actor == "mcp":
        if action == "resume_entries":
            # Change tools are registered only in an opted-in core.
            result = core.call(changes.CURSOR, action, params)
        else:
            result = McpTools(home, actor=changes.CURSOR).call(action, **params)
    else:
        result = core.call(tickets.KRELL, action, params, confirm_token=ticket)
    assert result["ok"] is not frozen, result
    if frozen:
        assert result["code"] == live_gate.CODE_KILL_SWITCH
    assert bool([a for a in config.load_config(home).armed if not a.entries_paused]) is not frozen


def test_old_krell_ticket_does_not_survive_freeze_release(home, fresh_keyring):
    _, _, core = tickets._krell_core(home)
    params = tickets._arm_params(home)
    ticket = tickets._ticket(core.call(tickets.KRELL, "paper_arm", params))
    spot._kill(home)
    live_gate.release_kill(home)
    assert not core.call(tickets.KRELL, "paper_arm", params, confirm_token=ticket)["ok"]
    assert not config.load_config(home).armed


@states
@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_scheduled_prediction(workstation, tmp_path, frozen, provider):
    app, headers, venues = workstation
    events.command(app, headers, "arm", **events.config(provider))
    if frozen:
        spot._kill(tmp_path)
    assert tick_scheduled_predictions(tmp_path, providers=prediction_providers(transport=venues)) == 0
    (row,) = call(app, PAPER + "runs", headers)[2]["runs"]
    assert row["last_decision"]["status"] == ("refused" if frozen else "filled")
    assert len(row["account"]["orders"]) == int(not frozen)


@states
@pytest.mark.parametrize("release", [False, True])
def test_spot_tick_compares_generation_after_sizing(home, monkeypatch, frozen, release):
    spot._arm(home, mode="paper")
    venue = spot._Venue()
    venue.mode = "paper"
    original = venue.order_by_coid

    def after_signal(coid):
        if frozen:
            spot._kill(home)
            if release:
                live_gate.release_kill(home)
        return original(coid)

    monkeypatch.setattr(venue, "order_by_coid", after_signal)
    assert spot._tick(home, venue, spot.ENTRY) == 0
    assert bool(venue.sent()) is not frozen
    if frozen:
        assert spot._tick_records(home)[-1]["detail"]["kill_switch"]
        assert config.load_config(home).armed[0].owned_qty == 0
        if not release:
            live_gate.release_kill(home)
        assert spot._tick(home, venue, spot.ENTRY) == 0
        assert venue.sent() == []


def test_paper_arm_loses_race_with_freeze_and_release(home, monkeypatch):
    original = run.arm_pack

    def intercept(*args, **kwargs):
        spot._kill(home)
        live_gate.release_kill(home)
        return original(*args, **kwargs)

    monkeypatch.setattr(run, "arm_pack", intercept)
    result = PaperService(home).arm(tickets._arm_pack(home), venue="kraken", mode="paper", paper_balance=Decimal(1000))
    assert not result.ok and result.code == live_gate.CODE_KILL_SWITCH
    assert not config.load_config(home).armed


def test_busy_generation_lock_refuses_arm_without_a_minimum_size_error(home, monkeypatch):
    from contextlib import nullcontext

    monkeypatch.setattr(live_gate, "home_file_lock", lambda *_: nullcontext(False))
    result = PaperService(home).arm(tickets._arm_pack(home), venue="kraken", mode="paper", paper_balance=Decimal(1000))
    assert not result.ok and result.code == live_gate.CODE_KILL_SWITCH
    assert not config.load_config(home).armed


@pytest.mark.parametrize("action", ["resume_entries", "paper_arm"])
def test_freeze_race_after_confirmation(home, fresh_keyring, monkeypatch, action):
    if action == "paper_arm":
        _, ledger, core = tickets._krell_core(home)
        params = tickets._arm_params(home)
    else:
        changes._save(home, changes._paper(home, entries_paused=True))
        core = changes._core(home)
        ledger = core._confirm
        params = changes.PAPER_MARKET
    ticket = tickets._ticket(core.call(tickets.KRELL, action, params))
    consume = ledger.consume

    def intercept(*args, **kwargs):
        verdict = consume(*args, **kwargs)
        assert verdict == "ok"
        spot._kill(home)
        live_gate.release_kill(home)
        return verdict

    monkeypatch.setattr(ledger, "consume", intercept)
    response = core.call(tickets.KRELL, action, params, confirm_token=ticket)
    assert not response["ok"] and response["code"] == live_gate.CODE_KILL_SWITCH
    assert not [a for a in config.load_config(home).armed if not a.entries_paused]


def test_nested_commit_rechecks_generation_and_preserves_exclusive_lock(home, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    lock = live_gate.home_file_lock
    monkeypatch.setattr(live_gate, "home_file_lock", lambda *args: lock(*args, timeout=0.1))

    def try_entry():
        with live_gate.entry_decision(home, 0) as allowed:
            return allowed

    with ThreadPoolExecutor(max_workers=1) as workers:
        with live_gate.entry_commit(home, 0):
            assert try_entry()
            with pytest.raises(live_gate.EntryFrozen), live_gate.entry_commit(home, 1):
                pytest.fail("a nested stale generation acquired permission")
            assert not workers.submit(try_entry).result(timeout=2)
        assert workers.submit(try_entry).result(timeout=2)
