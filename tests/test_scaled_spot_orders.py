"""Weighted DCA ladders and partial exits on a real paper wallet."""

from decimal import Decimal

import pytest

from krellbot.application import live_gate
from tests.test_recurring_spot_orders import arm, fixture, plan, step

pytestmark = pytest.mark.usefixtures("fresh_keyring")


def ladder(*, every=1):
    pack = plan(amount="100", cap="100", every=every)
    pack["execution"].update(
        entries=[
            {"weight_bps": 4000, "order_type": "market", "time_in_force": "ioc"},
            {"weight_bps": 6000, "order_type": "market", "time_in_force": "fok"},
        ],
        take_profits=[
            {"gain_bps": 500, "weight_bps": 3000},
            {"gain_bps": 1000, "weight_bps": 7000},
        ],
    )
    return pack


def test_two_entry_weights_average_cost_scaled_profits_and_one_remaining_stop(home, monkeypatch):
    arm(home, ladder())
    assert step(home, monkeypatch, "10")["budget"] == "40"
    second = step(home, monkeypatch, "10", "9.8")
    assert second["budget"] == "60"
    assert second["allocated"] == "100"
    w = fixture._wallet(home, "kraken")
    fills = w["recent_fills"]
    quantity = Decimal(w["balances"]["SUI"])
    average = sum(Decimal(f["price"]) * Decimal(f["qty"]) for f in fills) / quantity
    assert Decimal(second["ladder"]["average"]) == average
    # The first target is above 10.3 but below 10.5 only with the second, cheaper buy.
    step(home, monkeypatch, "10", "9.8", "10.3")
    assert len(fixture._wallet(home, "kraken")["recent_fills"]) == 2
    live_gate.engage_kill(home, reason="test", now=fixture.NOW_S)
    profit = step(home, monkeypatch, "10", "9.8", "10.3", "10.5")
    assert profit["ladder"]["targets_filled"] == [1]
    w = fixture._wallet(home, "kraken")
    sold = Decimal(w["recent_fills"][-1]["qty"])
    assert 0 <= quantity * Decimal("0.30") - sold < Decimal("0.001")
    (stop,) = w["open_orders"]
    assert Decimal(stop["qty"]) == Decimal(w["balances"]["SUI"]) == quantity - sold
    # A repeated crossing does not sell the first slice again.
    step(home, monkeypatch, "10", "9.8", "10.3", "10.5", "10.55")
    assert len(fixture._wallet(home, "kraken")["recent_fills"]) == 3
    final = step(home, monkeypatch, "10", "9.8", "10.3", "10.5", "10.55", "11.5")
    assert final["ladder"]["targets_filled"] == [2]
    w = fixture._wallet(home, "kraken")
    assert [f["side"] for f in w["recent_fills"]] == ["buy", "buy", "sell", "sell"]
    assert not w["open_orders"] and Decimal(w["balances"]["SUI"]) == 0
    assert Decimal(w["balances"]["USD"]) > 1000


def test_jump_clears_all_levels_before_next_due_buy(home, monkeypatch):
    arm(home, ladder(every=5))
    step(home, monkeypatch, "10")
    jump = step(home, monkeypatch, "10", "12")
    assert jump["ladder"]["targets_filled"] == [1, 2]
    wallet = fixture._wallet(home, "kraken")
    assert [x["side"] for x in wallet["recent_fills"]] == ["buy", "sell"]
    assert Decimal(wallet["balances"]["SUI"]) == 0


def test_stop_sells_only_the_remainder(home, monkeypatch):
    arm(home, ladder())
    step(home, monkeypatch, "10")
    step(home, monkeypatch, "10", "10.6")
    before = fixture._wallet(home, "kraken")
    assert before["recent_fills"][-1]["side"] == "sell"
    step(home, monkeypatch, "10", "10.6", "8")
    w = fixture._wallet(home, "kraken")
    assert Decimal(w["balances"]["SUI"]) == 0
    assert Decimal(w["recent_fills"][-1]["qty"]) == Decimal(before["balances"]["SUI"])
    assert not w["open_orders"]


def test_trailing_stop_tracks_peak_after_entry_and_never_moves_down(home, monkeypatch):
    pack = ladder(every=5)
    pack["execution"].pop("take_profits")
    pack["execution"]["trailing_stop_bps"] = 200
    arm(home, pack)
    step(home, monkeypatch, "10")
    step(home, monkeypatch, "10", "11")
    step(home, monkeypatch, "10", "11", "10.9")
    (stop,) = fixture._wallet(home, "kraken")["open_orders"]
    assert Decimal(stop["stop_price"]) == Decimal("10.78")
    step(home, monkeypatch, "10", "11", "10.9", "10.7")
    assert Decimal(fixture._wallet(home, "kraken")["balances"]["SUI"]) == 0


def test_trailing_after_a_flat_signal_preserves_the_actual_signal(home, monkeypatch):
    pack = ladder()
    pack["entry"] = ["close", "<", 10.5]
    pack["execution"].pop("take_profits")
    pack["execution"]["trailing_stop_bps"] = 200
    arm(home, pack)
    step(home, monkeypatch, "10")
    assert step(home, monkeypatch, "10", "11")["reason"] == "flat"
    assert fixture._tick_records(home)[-1]["detail"]["reason"] == "flat"
    wallet = fixture._wallet(home, "kraken")
    assert len(wallet["recent_fills"]) == 1
    assert Decimal(wallet["open_orders"][0]["stop_price"]) == Decimal("10.78")


def test_take_profit_excludes_slippage_and_keeps_trailing_the_remainder(home, monkeypatch):
    pack = ladder()
    pack["execution"]["trailing_stop_bps"] = 200
    arm(home, pack)
    step(home, monkeypatch, "10")
    held = step(home, monkeypatch, "10", "10.50")
    assert held["reason"] == "profit_price_not_met"
    assert len(fixture._wallet(home, "kraken")["recent_fills"]) == 1
    filled = step(home, monkeypatch, "10", "10.50", "10.6")
    assert filled["ladder"]["targets_filled"] == [1]
    (stop,) = fixture._wallet(home, "kraken")["open_orders"]
    assert Decimal(stop["stop_price"]) == Decimal("10.38")


def test_tiny_remainder_waits_for_the_whole_sale(home, monkeypatch):
    pack = ladder()
    pack["execution"]["take_profits"][0]["weight_bps"] = 9999
    pack["execution"]["take_profits"][1]["weight_bps"] = 1
    arm(home, pack)
    step(home, monkeypatch, "10")
    assert step(home, monkeypatch, "10", "10.6")["reason"] == "profit_below_minimum"
    assert len(fixture._wallet(home, "kraken")["recent_fills"]) == 1
    complete = step(home, monkeypatch, "10", "10.6", "11.5")
    assert complete["ladder"]["targets_filled"] == [1, 2]
    assert Decimal(fixture._wallet(home, "kraken")["balances"]["SUI"]) == 0


@pytest.mark.parametrize("field,foreign", [("coid", "foreign-stop"), ("side", "buy")])
@pytest.mark.parametrize("action", ["buy", "profit", "trail"])
def test_unrelated_protection_is_never_resized_or_raised(home, monkeypatch, field, foreign, action):
    import json

    pack = ladder(every=5 if action == "trail" else 1)
    pack["execution"]["trailing_stop_bps"] = 200
    arm(home, pack)
    step(home, monkeypatch, "10")
    wallet = fixture._wallet(home, "kraken")
    wallet["open_orders"][0][field] = foreign
    (home / "run" / "paper-kraken.json").write_text(json.dumps(wallet))
    receipt = step(home, monkeypatch, "10", "10.6" if action == "profit" else "10.2")
    after = fixture._wallet(home, "kraken")
    assert after["open_orders"] == wallet["open_orders"]
    assert after["balances"] == wallet["balances"]
    assert after["recent_fills"] == wallet["recent_fills"]
    assert receipt["reason"] == "protection_mismatch"


def test_profit_sale_after_a_repair_and_a_later_non_due_bar(home, monkeypatch):
    import json

    arm(home, ladder(every=5))
    step(home, monkeypatch, "10")
    wallet = fixture._wallet(home, "kraken")
    wallet["open_orders"] = []
    (home / "run" / "paper-kraken.json").write_text(json.dumps(wallet))
    fixed = step(home, monkeypatch, "10", "10.1")
    assert fixed["stop_coid"] == fixture._wallet(home, "kraken")["open_orders"][0]["coid"]
    waiting = step(home, monkeypatch, "10", "10.1", "10.2")
    assert waiting["stop_coid"] == fixed["stop_coid"]
    resumed = step(home, monkeypatch, "10", "10.1", "10.2", "10.6")
    assert resumed["reason"] == "take_profit"
    (stop,) = fixture._wallet(home, "kraken")["open_orders"]
    assert stop["coid"] == fixed["stop_coid"]


def test_integral_execution_numbers_survive_json_float_round_trip(home, monkeypatch):
    grid = ladder()
    execution = grid["execution"]
    execution["entries"][0]["weight_bps"] = 4000.0
    execution["take_profits"][0]["gain_bps"] = 500.0
    execution["take_profits"][0]["weight_bps"] = 3000.0
    execution["budget_schedule"]["every_bars"] = 1.0
    execution["trailing_stop_bps"] = 200.0
    arm(home, grid)
    first = step(home, monkeypatch, "10")
    assert first["budget"] == "40" and type(first["period_ms"]) is int
    assert step(home, monkeypatch, "10", "10.6")["reason"] == "take_profit"
