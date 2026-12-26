"""A human can hold one run's buys without silencing its other work. All venues are in memory."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

import pytest
from fakes.live_grant import write_grant

from krellbot import config, run
from krellbot.application import live_gate, live_pause
from krellbot.run import daily_loss
from krellbot.run.lock import TickLock
from krellbot.run.reconcile import OwnershipIdentity
from krellbot.venues.base import OrderOutcome
from tests import test_close_position_sells_only_owned_qty as close
from tests import test_live_run_stops_from_the_workstation as stop

managing = stop.managing
no_network = stop.no_network
VENUE, PAIR, NOW = stop.VENUE, stop.PAIR, stop.NOW


@pytest.fixture(autouse=True)
def offline(managing, no_network):
    yield
    assert no_network == []


def _arm(home, monkeypatch, **changes):
    record = stop._record(home)
    record = replace(record, pack_sha256=sha256(Path(record.pack_path).read_bytes()).hexdigest(), **changes)
    stop._arm(home, monkeypatch, record)
    return stop._stored(home)


def _command(home, *, pause, ref, now=NOW):
    return live_pause.set_live_pause(home, venue=VENUE, pair=PAIR, expected_run_ref=ref, paused=pause, now=now)


def _pause(home):
    result = _command(home, pause=True, ref=live_pause.status(home, stop._stored(home))[0])
    assert (result.ok, result.code) == (True, "entries_paused"), result.message
    stored = stop._stored(home)
    assert live_pause.paused(home, stored)
    assert stored.entries_paused is False
    assert stored.closed_by_operator_at is None
    assert live_pause._marker(home, stored).is_file()
    assert not live_gate.kill_state(home).engaged


def _resume(home, *, now=NOW):
    return _command(home, pause=False, ref=live_pause.status(home, stop._stored(home))[0], now=now)


def _tick(home, venue, closes, *, now=NOW):
    assert stop._tick(home, venue, closes, clock=lambda: now) == 0


def test_pause_survives_reload_and_resume_waits_for_a_new_buy_signal(home, monkeypatch):
    _arm(home, monkeypatch)
    venue = stop._Venue()
    _pause(home)
    _tick(home, venue, stop.ENTRY)
    assert venue.placed() == []
    [record] = close._records(home, stop.PACK)
    detail = record["detail"]
    assert (record["bar_ts"], detail["reason"], detail["entry_qty"]) == (stop.ENTRY_BAR, "entry", "0")
    assert detail["kill_switch"] is False
    assert stop._unresolved(home) == []
    # Read back the arm after the tick's own config write.
    [stored] = config.load_config(home).armed
    assert live_pause.paused(home, stored)
    assert not stored.entries_paused and stored.closed_by_operator_at is None

    result = _resume(home)
    assert (result.ok, result.code) == (True, "entries_resumed"), result.message
    assert not live_pause.paused(home, stop._stored(home))
    _tick(home, venue, stop.ENTRY)
    assert venue.placed() == [], "Resume must not replay the held signal"
    _tick(home, venue, close.REENTRY)
    [entry] = venue.placed()
    assert entry[:3] == ("entry", stop._coid("entry", stop.T0 + 5 * stop.H), PAIR)
    assert entry[3] > 0


def test_the_same_signal_buys_without_pause(home, monkeypatch):
    _arm(home, monkeypatch)
    venue = stop._Venue()
    _tick(home, venue, stop.ENTRY)
    [entry] = venue.placed()
    assert entry[:3] == ("entry", stop._coid("entry", stop.ENTRY_BAR), PAIR)
    assert entry[3] > 0


def _position(home, monkeypatch):
    _arm(home, monkeypatch)
    stop._seed_owned(home, monkeypatch)
    return close._MemVenue(balances={"USD": Decimal(1000), stop.BASE: stop.OWNED + close.EXTERNAL}, stops=[])


def test_paused_run_repairs_its_missing_stop_then_exits_only_its_own_quantity(home, monkeypatch):
    venue = _position(home, monkeypatch)
    _pause(home)
    _tick(home, venue, stop.HOLD)
    assert venue.sent() == [("stop", stop._coid("stop", stop.T0 + 3 * stop.H), PAIR, stop.OWNED)]
    assert venue.orders[0].stop_price > 0
    venue.calls.clear()

    _tick(home, venue, close.EXIT)
    assert venue.sent() == [
        ("cancel_stops", PAIR),
        ("exit", stop._coid("exit", stop.T0 + 4 * stop.H), PAIR, stop.OWNED),
    ]
    assert venue.balances[stop.BASE] == close.EXTERNAL
    assert live_pause.paused(home, stop._stored(home))


@pytest.mark.parametrize("paused_first", [False, True])
def test_resume_clears_a_close_hold_only_after_the_sale_settles(home, monkeypatch, paused_first):
    venue = _position(home, monkeypatch)
    if paused_first:
        _pause(home)
    result = run.close_position(
        home=home,
        venue=VENUE,
        pair=PAIR,
        confirmation=PAIR,
        open_venue=lambda _: (venue, lambda *_: stop._bars(stop.HOLD)),
        clock=lambda: NOW,
    )
    assert (result.ok, result.code) == (True, "close_pending")
    assert "Once the sale is settled, use Resume new buys" in result.message
    coid = result.client_order_id
    assert venue.sent() == [("cancel_stops", PAIR), ("exit", coid, PAIR, stop.OWNED)]
    assert stop._unresolved(home) == [coid]
    stop._refused(_resume(home), "needs_reconcile")
    assert stop._stored(home).closed_by_operator_at == NOW
    assert venue.balances[stop.BASE] == close.EXTERNAL

    venue.outcomes[coid] = OrderOutcome(status="filled", filled_qty=stop.OWNED, authoritative=True)
    venue.calls.clear()
    _tick(home, venue, close.EXIT, now=NOW + 60)
    assert ("order_outcome", coid) in venue.calls
    assert venue.sent() == [] and stop._unresolved(home) == []
    sales = [r["detail"] for r in close._records(home, stop.PACK) if r["detail"].get("resolved_coid") == coid]
    assert [Decimal(s["exit_qty"]) for s in sales] == [stop.OWNED]
    assert stop._stored(home).closed_by_operator_at == NOW

    resumed = _resume(home, now=NOW + 61)
    assert (resumed.ok, resumed.code) == (True, "entries_resumed"), resumed.message
    stored = stop._stored(home)
    assert stored.closed_by_operator_at is None and not stored.entries_paused
    assert not live_pause.paused(home, stored)
    _tick(home, venue, close.REENTRY, now=NOW + 62)
    assert [call[0] for call in venue.sent()] == ["entry"]


def test_paused_check_resolves_a_lost_entry_without_resending_or_lifting_pause(home, monkeypatch):
    _arm(home, monkeypatch)
    _pause(home)
    lost = stop._commit_lost_live_entry(home)
    stop._refused(_resume(home), "needs_reconcile")
    assert stop._unresolved(home) == [lost]
    venue = stop._Venue()
    _tick(home, venue, stop.ENTRY)
    assert ("order_outcome", lost) in venue.calls
    assert venue.placed() == []
    assert stop._unresolved(home) == []
    assert live_pause.paused(home, stop._stored(home))
    assert _resume(home).ok


@pytest.mark.parametrize(
    "hold,code",
    [
        ("freeze", live_gate.CODE_KILL_SWITCH),
        ("expired", live_gate.CODE_LIVE_NOT_AUTHORIZED),
        ("paid", "license_required"),
        ("restore", "restore_unconfirmed"),
        ("disabled", live_gate.CODE_LIVE_DISABLED),
        ("missing_rules", "rules_unavailable"),
    ],
)
def test_refused_resume_preserves_both_holds(home, monkeypatch, hold, code):
    _arm(home, monkeypatch, requires_license=hold == "paid")
    _pause(home)
    if hold == "freeze":
        live_gate.engage_kill(home, reason="independent halt", now=NOW)
    elif hold == "expired":
        write_grant(home, venue=VENUE, pair=PAIR, expires_at=NOW - 1)
    elif hold == "restore":
        cfg = config.load_config(home)
        cfg.armed[0].entries_paused = True
        config.save_config(home, cfg)
    elif hold == "disabled":
        monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "0")
    elif hold == "missing_rules":
        Path(stop._stored(home).pack_path).unlink()

    before = stop._config_bytes(home), live_gate.auth_path(home).read_bytes(), live_gate.kill_state(home)
    stop._refused(_resume(home), code)
    assert (stop._config_bytes(home), live_gate.auth_path(home).read_bytes(), live_gate.kill_state(home)) == before
    assert live_pause.paused(home, stop._stored(home))
    if hold == "freeze":
        live_gate.release_kill(home)
        venue = stop._Venue()
        _tick(home, venue, stop.ENTRY)
        assert venue.placed() == [], "Releasing a global freeze cannot resume a run"


def test_resume_preserves_the_current_daily_loss_hold(home, monkeypatch):
    record = _arm(home, monkeypatch, starting_cash=Decimal(1000), daily_loss_limit_pct=Decimal(5))
    _pause(home)
    key = daily_loss.arm_key(OwnershipIdentity(pack_id=record.pack_id, venue=VENUE, pair=PAIR, mode="live"))
    state = {"day": daily_loss.utc_day(NOW), "day_open": "1000", "day_low": "949", "equity": "1000"}
    daily_loss.write_states(home, VENUE, {key: state})
    assert daily_loss.assess(record.daily_loss_limit_pct, record.starting_cash, state, now=NOW)[0] == "daily_loss_limit"
    stop._refused(_resume(home), "daily_loss_limit")
    assert live_pause.paused(home, stop._stored(home))
    assert daily_loss.read_states(home, VENUE) == {key: state}


def test_resume_requires_evidence_for_today_when_a_daily_loss_limit_applies(home, monkeypatch):
    _arm(home, monkeypatch, starting_cash=Decimal(1000), daily_loss_limit_pct=Decimal(5))
    _pause(home)
    stop._refused(_resume(home), "loss_limit_unavailable")
    assert live_pause.paused(home, stop._stored(home))


@pytest.mark.parametrize("numbered", [False, True])
def test_disarm_and_rearm_invalidate_both_actions_on_the_old_run(home, monkeypatch, numbered):
    number = config.NEW_ARM_ID if numbered else None
    _arm(home, monkeypatch, arm_id=number)
    _pause(home)
    old = live_pause.status(home, stop._stored(home))[0]
    assert stop._stop(home).ok
    stop._refused(_command(home, pause=False, ref=old), "not_armed")

    # A numbered arm can restart with the exact same pack within one second.
    replacement = _arm(
        home, monkeypatch, arm_id=number, armed_at_ts=stop.ARMED_AT if numbered else stop.ARMED_AT + 3600
    )
    assert live_pause.status(home, replacement)[0] != old
    assert not live_pause.paused(home, replacement)
    stop._refused(_command(home, pause=True, ref=""), "armed_again")
    stop._refused(_command(home, pause=True, ref=old), "armed_again")
    assert not live_pause.paused(home, stop._stored(home))
    _pause(home)
    stop._refused(_command(home, pause=False, ref=old), "armed_again")
    assert live_pause.paused(home, stop._stored(home))


def test_pause_is_scoped_to_the_reviewed_arm(home, monkeypatch):
    close._two_live_arms(home, monkeypatch)
    _pause(home)
    other = stop._stored(home, "ADAUSD")
    assert not live_pause.paused(home, other)
    assert not other.entries_paused and other.closed_by_operator_at is None


def test_commands_cannot_overtake_a_tick_or_target_a_paper_arm(home, monkeypatch):
    record = _arm(home, monkeypatch)
    ref = live_pause.status(home, record)[0]
    with TickLock(home, VENUE) as acquired:
        assert acquired
        stop._refused(_command(home, pause=True, ref=ref), "tick_running")
    assert not live_pause.paused(home, stop._stored(home))

    paper = stop._record(home, mode="paper")
    stop._arm(home, monkeypatch, paper)
    before = stop._config_bytes(home)
    stop._refused(_command(home, pause=True, ref=ref), "stored_mode_not_live")
    assert stop._config_bytes(home) == before


def test_an_unreadable_pause_still_holds_the_buy_and_cannot_be_cleared_blindly(home, monkeypatch):
    record = _arm(home, monkeypatch)
    _pause(home)
    marker = live_pause._marker(home, record)
    marker.unlink()
    marker.mkdir()
    venue = stop._Venue()
    _tick(home, venue, stop.ENTRY)
    assert venue.placed() == []
    stop._refused(_resume(home), "pause_unreadable")
    assert marker.is_dir() and live_pause.paused(home, stop._stored(home))


def test_failed_save_of_the_close_hold_cannot_release_a_pause(home, monkeypatch):
    _arm(home, monkeypatch)
    _pause(home)
    stored = config.load_config(home)
    stored.armed[0].closed_by_operator_at = NOW
    config.save_config(home, stored)

    def disk_full(*args, **kwargs):
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(config, "save_config", disk_full)
        stop._refused(_resume(home), "live_pause_unavailable")
    record = stop._stored(home)
    assert record.closed_by_operator_at == NOW
    assert live_pause.paused(home, record)
    assert _resume(home).ok
    record = stop._stored(home)
    assert record.closed_by_operator_at is None and not live_pause.paused(home, record)


@pytest.mark.parametrize("arm_id", [None, "42"])
def test_adopting_a_pending_pack_version_keeps_the_operators_pause(home, monkeypatch, arm_id):
    original = _arm(home, monkeypatch, arm_id=arm_id, pending_version="1.0.1")
    ref = live_pause.run_ref(original)
    _pause(home)
    venue = stop._Venue()
    _tick(home, venue, stop.FLAT)
    stored = stop._stored(home)
    assert stored.pack_version == "1.0.1"
    assert stored.pending_version is None
    assert live_pause.run_ref(stored) == ref
    assert live_pause.paused(home, stored)
    _tick(home, venue, close.REENTRY)
    assert venue.placed() == []
    assert _resume(home).ok


def test_resume_refuses_replaced_rules_even_when_they_are_readable(home, monkeypatch):
    armed = _arm(home, monkeypatch)
    _pause(home)
    path = Path(armed.pack_path)
    original = path.read_bytes()
    path.write_text('{"wrong":true}', encoding="utf-8")
    refused = _resume(home)
    assert (refused.effect, refused.code) == ("refused", "rules_unavailable")
    assert live_pause.paused(home, stop._stored(home))

    path.write_bytes(original)
    assert _resume(home).ok


def test_a_delayed_resume_cannot_release_a_newer_pause_on_the_same_arm(home, monkeypatch):
    original = _arm(home, monkeypatch)
    _pause(home)
    first, held = live_pause.status(home, stop._stored(home))
    assert held
    assert _resume(home).ok
    _pause(home)

    stored = stop._stored(home)
    assert live_pause.run_ref(stored) == live_pause.run_ref(original)
    assert live_pause.status(home, stored)[0] != first
    stop._refused(_command(home, pause=False, ref=first), "armed_again")
    assert live_pause.paused(home, stored)
    assert _resume(home).ok


def test_resume_refuses_a_conflicting_unread_paper_record_on_its_exchange(home, monkeypatch):
    record = _arm(home, monkeypatch)
    _pause(home)
    other = stop._record(home, mode="paper", pair="ADAUSD", pack_id="unread-paper")
    stored = config.load_config(home)
    stored.unread.append({**config._serialize_fields(other), "armed_at_ts": "unreadable"})
    config.save_config(home, stored)
    assert config.load_config(home).unread
    stop._refused(_resume(home), "venue_mode_conflict")
    assert live_pause.paused(home, record)
