"""Typed confirmation belongs to the current numbered run, including after a managed transfer."""

from decimal import Decimal

import pytest

from krellbot import cli, config, run
from krellbot.application import live_gate
from krellbot.application.paper import PaperService
from krellbot.venues.paper import PaperVenue
from tests.test_managed_schedule_handoff import examples, paper, rearm, step

pytestmark = pytest.mark.usefixtures("fresh_keyring")


@pytest.mark.parametrize("race", ["before_read", "during_read", "after_snapshot", "pause", "none"])
def test_confirmation_cannot_follow_the_position_to_a_replacement(home, monkeypatch, race):
    plan = examples()["timed"]
    paper.arm(home, plan)
    initial = step(home, monkeypatch, "9")
    (old,) = config.load_config(home).armed
    reads = []
    switched = []

    def replace_once():
        if not switched:
            rearm(home, plan)
            (active,) = config.load_config(home).armed
            assert old.arm_id != active.arm_id
            switched.append(active.arm_id)
            live_gate.engage_kill(home, reason="hold", now=2)

    def clock():
        if race == "before_read":
            replace_once()
        if race == "pause":
            assert PaperService(home).pause_entries(**paper.MARKET).ok
        return paper.fixture.NOW_S + 3600

    def fetch(venue, pair, tf, transport, **kwargs):
        reads.append((venue, pair, tf))
        if race == "during_read":
            replace_once()
        return [paper.fixture._bar(i, "9") for i in range(3)]

    monkeypatch.setattr(cli, "_default_fetch", fetch)
    monkeypatch.setattr(cli, "_default_transport", paper.fixture._FailingTransport)
    snapshot = PaperVenue.snapshot

    def after_snapshot(self):
        result = snapshot(self)
        if race == "after_snapshot" and reads:
            replace_once()
        return result

    monkeypatch.setattr(PaperVenue, "snapshot", after_snapshot)

    def close():
        return run.close_position(home=home, **paper.MARKET, confirmation="SUIUSD", clock=clock)

    if race not in {"none", "pause"}:
        result = close()
        assert switched
        assert not result.ok and result.effect == "refused"
        assert result.code == "paper_run_changed" and result.mode == "paper"
        assert "confirm" in result.message.lower()
        if race == "before_read":
            assert not reads
        current = paper.fixture._wallet(home, "kraken")
        assert current["balances"] == initial["balances"]
        assert current["open_orders"] == initial["open_orders"]
        assert current["recent_fills"] == initial["recent_fills"]
        (active,) = config.load_config(home).armed
        assert active.arm_id == switched[0] and not active.entries_paused
        assert not active.closed_by_operator_at
    else:
        live_gate.engage_kill(home, reason="hold", now=2)

    confirmed = close()
    assert confirmed.ok and confirmed.code == "position_closed"
    assert confirmed.sold_qty == Decimal(initial["balances"]["SUI"])
    closed = paper.fixture._wallet(home, "kraken")
    assert [fill["side"] for fill in closed["recent_fills"]] == ["buy", "sell"]
    assert not closed["open_orders"] and not Decimal(closed["balances"]["SUI"])
    assert live_gate.freeze_state(home).engaged


def test_rearm_before_snapshot_cannot_trigger_the_replacement_stop(home, monkeypatch):
    plan = examples()["timed"]
    paper.arm(home, plan)
    initial = step(home, monkeypatch, "9")
    assert initial["open_orders"]
    (old,) = config.load_config(home).armed
    read = PaperVenue.snapshot
    replaced = []

    def change_before_snapshot(self):
        if not replaced:
            replaced.append(True)
            rearm(home, plan)
        return read(self)

    def crossing(venue, pair, tf, transport, **kwargs):
        return [paper.fixture._bar(i, price) for i, price in enumerate(("10", "9", "1"))]

    monkeypatch.setattr(PaperVenue, "snapshot", change_before_snapshot)
    monkeypatch.setattr(cli, "_default_fetch", crossing)
    monkeypatch.setattr(cli, "_default_transport", paper.fixture._FailingTransport)
    result = run.close_position(
        home=home, **paper.MARKET, confirmation="SUIUSD", clock=lambda: paper.fixture.NOW_S + 3600
    )
    assert replaced
    (active,) = config.load_config(home).armed
    assert active.arm_id != old.arm_id and not active.closed_by_operator_at
    current = paper.fixture._wallet(home, "kraken")
    assert current["recent_fills"] == initial["recent_fills"]
    assert current["open_orders"] == initial["open_orders"]
    assert current["balances"] == initial["balances"]
    assert result.code == "paper_run_changed" and result.effect == "refused"


def test_refused_close_restores_the_previous_snapshot_guard(home):
    from contextlib import contextmanager

    from krellbot.venues.paper import default_rules, paper_close_guard

    venue = PaperVenue("kraken", rules_provider=default_rules, candle_reader=lambda *_: [], home=home)
    calls = []

    @contextmanager
    def outer():
        calls.append("outer")
        yield

    def refuse():
        calls.append("refused")
        raise RuntimeError("changed arm")

    with paper_close_guard(venue, outer):
        with pytest.raises(RuntimeError, match="changed arm"), paper_close_guard(venue, refuse):
            venue.snapshot()
        venue.snapshot()
    venue.snapshot()
    assert calls == ["refused", "outer"]
