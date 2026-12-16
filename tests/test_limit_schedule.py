"""Closed-price limit triggers, deadlines and timed exits through the real paper outbox."""

from decimal import Decimal

import pytest

from krellbot import journal
from krellbot.application import live_gate
from krellbot.pack.lint import check_document
from tests.test_recurring_spot_orders import arm, fixture, plan, step

pytestmark = pytest.mark.usefixtures("fresh_keyring")


def scheduled(tif="gtd", timeout=2):
    strategy = plan(every=5)
    row = {"order_type": "limit", "time_in_force": tif, "weight_bps": 10000, "limit_price": "10"}
    if tif == "gtd":
        row["timeout_bars"] = timeout
    strategy["entry"] = ["close", ">", 10.5]
    strategy["execution"].update(entries=[row], limit_model="close_confirmed_v1")
    return strategy


def test_cross_on_last_eligible_bar_fills_once_after_restart_even_if_signal_flat(home, monkeypatch):
    arm(home, scheduled())
    first = step(home, monkeypatch, "11")
    assert first["reason"] == "limit_waiting" and first["allocated"] == "0"
    assert "limit" in journal.summarize_record(fixture._tick_records(home)[-1])
    assert step(home, monkeypatch, "11", "10.1")["reason"] == "limit_waiting"
    final = step(home, monkeypatch, "11", "10.1", "9.99")
    assert final["outcome"] == "filled" and final["allocated"] == "25"
    assert final["limit"]["placed_ms"] == first["bar_ms"]
    assert final["limit"]["state"] == "filled" and final["signal"] == "flat"
    step(home, monkeypatch, "11", "10.1", "9.99")
    wallet = fixture._wallet(home, "kraken")
    (fill,) = wallet["recent_fills"]
    assert Decimal(fill["price"]) <= 10
    assert len(wallet["open_orders"]) == 1


def test_timeout_does_not_backfill_when_price_later_crosses(home, monkeypatch):
    arm(home, scheduled())
    step(home, monkeypatch, "11")
    step(home, monkeypatch, "11", "10.1")
    timeout = step(home, monkeypatch, "11", "10.1", "10.1")
    assert timeout["reason"] == "limit_expired"
    assert "expired" in journal.summarize_record(fixture._tick_records(home)[-1])
    step(home, monkeypatch, "11", "10.1", "10.1", "9.9")
    assert not fixture._wallet(home, "kraken")["recent_fills"]


def test_missed_deadline_and_immediate_order_are_never_filled_late(home, monkeypatch):
    arm(home, scheduled(timeout=1))
    step(home, monkeypatch, "11")
    assert step(home, monkeypatch, "11", "9", "9")["reason"] == "limit_expired"
    assert not fixture._wallet(home, "kraken")["recent_fills"]


@pytest.mark.parametrize("tif", ["ioc", "fok"])
def test_no_queue_for_immediate_limits(home, monkeypatch, tif):
    arm(home, scheduled(tif))
    assert step(home, monkeypatch, "11")["reason"] == "limit_cancelled"
    step(home, monkeypatch, "11", "9.5")
    assert not fixture._wallet(home, "kraken")["recent_fills"]


def test_freeze_cancels_resting_order_before_a_crossing(home, monkeypatch):
    arm(home, scheduled("gtc"))
    step(home, monkeypatch, "11")
    live_gate.engage_kill(home, reason="test", now=fixture.NOW_S)
    result = step(home, monkeypatch, "11", "9.9")
    assert result["reason"] == "frozen" and result["limit"]["state"] == "cancelled"
    assert not fixture._wallet(home, "kraken")["recent_fills"]


def test_quote_above_the_limit_never_fills_even_when_budget_allows(home, monkeypatch):
    from krellbot.venues.paper import PaperVenue

    arm(home, scheduled())
    step(home, monkeypatch, "11")
    monkeypatch.setattr(PaperVenue, "_last_close_for", lambda self, pair: Decimal("10.01"))
    assert step(home, monkeypatch, "11", "9.99")["reason"] == "limit_price_exceeded"
    assert not fixture._wallet(home, "kraken")["recent_fills"]


def test_timed_exit_uses_first_fill_and_stays_available_when_frozen(home, monkeypatch):
    strategy = plan(every=1)
    strategy["execution"]["time_exit_bars"] = 2
    arm(home, strategy)
    step(home, monkeypatch, "10")
    assert step(home, monkeypatch, "10", "10")["outcome"] == "filled"
    live_gate.engage_kill(home, reason="test", now=fixture.NOW_S)
    exit_row = step(home, monkeypatch, "10", "10", "10")
    assert exit_row["reason"] == "time_exit"
    assert "time exit" in journal.summarize_record(fixture._tick_records(home)[-1])
    wallet = fixture._wallet(home, "kraken")
    assert [r["side"] for r in wallet["recent_fills"]] == ["buy", "buy", "sell"]
    assert not wallet["open_orders"] and Decimal(wallet["balances"]["SUI"]) == 0


@pytest.mark.parametrize("invalid", [0, -1, False, 1.5, 1000001])
def test_invalid_time_windows_fail_lint(invalid):
    strategy = scheduled()
    strategy["execution"]["time_exit_bars"] = invalid
    assert check_document(strategy)


def test_pack_exit_cancels_waiting_limit_without_replacing_it(home, monkeypatch):
    strategy = scheduled("gtc")
    strategy["exit"] = ["sma2", "<", 10]
    arm(home, strategy)
    step(home, monkeypatch, "11")
    cleared = step(home, monkeypatch, "11", "8")
    assert cleared["limit"]["state"] == "cancelled"
    assert not fixture._wallet(home, "kraken")["recent_fills"]


def test_timed_position_starts_its_horizon_at_the_fill(home, monkeypatch):
    strategy = scheduled("gtc")
    strategy["execution"]["time_exit_bars"] = 1
    arm(home, strategy)
    step(home, monkeypatch, "11")
    step(home, monkeypatch, "11", "10.2")
    fill = step(home, monkeypatch, "11", "10.2", "9.9")
    assert fill["first_buy_ms"] == fill["bar_ms"]
    assert fill["time_exit_ms"] - fill["first_buy_ms"] == 3600000
    assert step(home, monkeypatch, "11", "10.2", "9.9", "10")["reason"] == "time_exit"
    assert Decimal(fixture._wallet(home, "kraken")["balances"]["SUI"]) == 0


def test_freeze_release_before_next_tick_invalidates_the_pending_bid(home, monkeypatch):
    arm(home, scheduled("gtc"))
    first = step(home, monkeypatch, "11")
    repeated = step(home, monkeypatch, "11")
    assert repeated == first
    assert len(fixture._tick_records(home)) == 1
    live_gate.engage_kill(home, reason="between ticks", now=fixture.NOW_S)
    live_gate.release_kill(home)
    result = step(home, monkeypatch, "11", "9.9")
    assert result["reason"] == "freeze_changed"
    assert result["limit"]["state"] == "cancelled"
    assert not fixture._wallet(home, "kraken")["recent_fills"]


def test_intervening_local_pause_invalidates_waiting_limit(home, monkeypatch):
    from krellbot import config

    arm(home, scheduled("gtc"))
    step(home, monkeypatch, "11")
    load = config.load_config

    def after_resume(*args, **kwargs):
        result = load(*args, **kwargs)
        result.armed[0].hold_generation = 1
        return result

    monkeypatch.setattr(config, "load_config", after_resume)
    result = step(home, monkeypatch, "11", "9.9")
    assert result["reason"] == "pause_changed"
    assert result["limit"]["state"] == "cancelled"
    assert not fixture._wallet(home, "kraken")["recent_fills"]
