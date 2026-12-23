"""Weighted DCA ladders and partial exits on a real paper wallet."""

import json
from decimal import Decimal

import pytest

from krellbot import config, journal
from krellbot.application import live_gate
from krellbot.application.paper import PaperService
from tests.test_recurring_spot_orders import IDENTITY, arm, check, fixture, plan, step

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


def lose_records(monkeypatch, lost):
    """Fail each journal write whose record ``lost`` picks, as a run that stops after its send would."""
    append = journal.append

    def write(record):
        if lost(record):
            raise OSError("journal write failed after the send")
        return append(record)

    monkeypatch.setattr(journal, "append", write)
    return lambda: monkeypatch.setattr(journal, "append", append)


def test_a_signal_exit_sells_everything_while_the_stop_does_not_cover_the_position(home, monkeypatch):
    pack = ladder(every=5)
    pack["exit"] = ["close", "<", "sma2"]
    arm(home, pack)
    step(home, monkeypatch, "10")
    wallet = fixture._wallet(home, "kraken")
    bought = Decimal(wallet["balances"]["SUI"])
    wallet["open_orders"][0]["qty"] = str(bought / 2)  # The stop no longer covers the whole position.
    (home / "run" / "paper-kraken.json").write_text(json.dumps(wallet))
    assert step(home, monkeypatch, "10", "10.1")["reason"] == "protection_mismatch"
    exit_tick = check(home, monkeypatch, "10", "10.1", "10")  # Below its two-bar average: exit.
    assert (exit_tick["reason"], Decimal(exit_tick["exit_qty"])) == ("exit", bought)
    wallet = fixture._wallet(home, "kraken")
    assert Decimal(wallet["balances"]["SUI"]) == 0 and not wallet["open_orders"]


@pytest.mark.parametrize("scaled", [True, False])
def test_a_lost_repair_record_does_not_hold_the_plan_once_its_stop_rests(home, monkeypatch, scaled):
    arm(home, ladder(every=3) if scaled else plan(every=3))
    step(home, monkeypatch, "10")
    wallet = fixture._wallet(home, "kraken")
    wallet["open_orders"] = []  # The position is owned with no stop resting.
    (home / "run" / "paper-kraken.json").write_text(json.dumps(wallet))
    restore = lose_records(monkeypatch, lambda record: True)
    with pytest.raises(OSError):
        step(home, monkeypatch, "10", "10")  # The repair stop rests. Its tick record is lost.
    restore()
    (repair,) = fixture._wallet(home, "kraken")["open_orders"]
    # A plan with profit targets sells at its first target; a plan without them buys on its next due bar.
    closes = ("10", "10", "10.6") if scaled else ("10", "10", "10", "10")
    receipts = [step(home, monkeypatch, *closes[:n]) for n in range(3, len(closes) + 1)]
    assert receipts[-1]["reason"] == ("take_profit" if scaled else "filled")
    assert "protection_mismatch" not in [row["reason"] for row in receipts]
    wallet = fixture._wallet(home, "kraken")
    (stop,) = wallet["open_orders"]
    assert Decimal(stop["qty"]) == Decimal(wallet["balances"]["SUI"])
    assert stop["coid"] == (repair["coid"] if scaled else wallet["recent_fills"][-1]["coid"])


@pytest.mark.parametrize("hold", ["paused", "stopped", "frozen"])
def test_profit_sales_and_the_remaining_stop_go_on_while_new_buys_are_held(home, monkeypatch, hold):
    arm(home, ladder(every=5))
    step(home, monkeypatch, "10")
    if hold == "paused":
        state = config.load_config(home)
        state.armed[0].entries_paused = True
        config.save_config(home, state)
    elif hold == "stopped":
        assert PaperService(home=home).disarm(venue="kraken", pair="SUIUSD").ok
    else:
        live_gate.engage_kill(home, reason="test", now=fixture.NOW_S)
    bought = Decimal(fixture._wallet(home, "kraken")["balances"]["SUI"])
    sale = step(home, monkeypatch, "10", "10.6")
    assert (sale["reason"], sale["ladder"]["targets_filled"]) == ("take_profit", [1])
    wallet = fixture._wallet(home, "kraken")
    (stop,) = wallet["open_orders"]
    assert Decimal(stop["qty"]) == Decimal(wallet["balances"]["SUI"]) < bought
    assert step(home, monkeypatch, "10", "10.6", "10.6", "10.6", "10.6", "10.6")["reason"] != "filled"
    step(home, monkeypatch, "10", "10.6", "10.6", "10.6", "10.6", "10.6", "11.5")
    wallet = fixture._wallet(home, "kraken")
    assert [fill["side"] for fill in wallet["recent_fills"]] == ["buy", "sell", "sell"]
    assert Decimal(wallet["balances"]["SUI"]) == 0 and not wallet["open_orders"]
    from krellbot.run.reconcile import project_ownership

    assert project_ownership(home, IDENTITY).attributable_qty == 0


@pytest.mark.parametrize("protected", [True, False])
def test_a_profit_sale_closes_the_trade_for_protections_only_when_it_sells_the_last_unit(home, monkeypatch, protected):
    pack = ladder()
    pack["execution"]["budget_schedule"]["cap_quote"] = "200"
    if protected:
        pack["risk"]["protections"] = {"version": 1, "cooldown": {"lock_bars": 2}}
    arm(home, pack)
    closes = ["10", "10"]  # Two installments: 40 and 60.
    for n in (1, 2):
        step(home, monkeypatch, *closes[:n])
    partial = step(home, monkeypatch, *closes, "10.6")
    assert partial["ladder"]["targets_filled"] == [1]
    final = step(home, monkeypatch, *closes, "10.6", "11.5")
    assert final["ladder"]["targets_filled"] == [2]
    if protected:
        # Assessed before this bar's sale: the partial sale before it closed no trade.
        assert fixture._tick_records(home)[-1]["detail"]["protections"]["status"] == "clear"
    assert Decimal(fixture._wallet(home, "kraken")["balances"]["SUI"]) == 0
    restart = step(home, monkeypatch, *closes, "10.6", "11.5", "11.5")
    assert (restart["outcome"], restart["reason"]) == (("skipped", "cooldown") if protected else ("filled", "filled"))


def test_a_ladder_plan_is_refused_for_live_exactly_as_a_recurring_plan(home, capsys):
    from krellbot.run import arm_terms_from_pack

    fixture._sol_like_rules(home, "kraken", "SUIUSD")
    pack = ladder()
    pack["execution"]["trailing_stop_bps"] = 200
    assert arm_terms_from_pack(plan(), venue="kraken", mode="live") == 2
    refused = capsys.readouterr().out
    assert arm_terms_from_pack(pack, venue="kraken", mode="live") == 2
    assert capsys.readouterr().out == refused
    assert arm_terms_from_pack(pack, venue="kraken", mode="paper").pack == pack


def test_three_entry_weights_never_spend_more_than_the_cap_fees_included(home, monkeypatch):
    pack = ladder()
    pack["execution"]["entries"] = [
        {"weight_bps": 3333, "order_type": "market", "time_in_force": "ioc"},
        {"weight_bps": 3333, "order_type": "market", "time_in_force": "ioc"},
        {"weight_bps": 3334, "order_type": "market", "time_in_force": "ioc"},
    ]
    pack["execution"]["budget_schedule"].update(installment_quote="10", cap_quote="10")
    arm(home, pack)
    receipts = [step(home, monkeypatch, *(["10"] * n)) for n in (1, 2, 3, 4)]
    assert [row["budget"] for row in receipts[:3]] == ["3.333", "3.333", "3.334"]
    assert [Decimal(row["debit"]) <= Decimal(row["budget"]) for row in receipts[:3]] == [True] * 3
    assert receipts[3]["reason"] == "cap_reached"
    assert 0 < 1000 - Decimal(fixture._wallet(home, "kraken")["balances"]["USD"]) <= 10


@pytest.mark.parametrize("interrupted", ["before_marked_sent", "before_its_record"])
def test_a_profit_sale_interrupted_by_a_restart_is_never_sent_again(home, monkeypatch, interrupted):
    from krellbot.storage.outbox import Outbox

    arm(home, ladder(every=5))
    step(home, monkeypatch, "10")
    bought = Decimal(fixture._wallet(home, "kraken")["balances"]["SUI"])
    if interrupted == "before_marked_sent":
        mark = Outbox._mark_sent

        def stop_after_the_wallet(self, coid):
            raise OSError("process stopped")

        monkeypatch.setattr(Outbox, "_mark_sent", stop_after_the_wallet)
        with pytest.raises(OSError):
            step(home, monkeypatch, "10", "10.6")
        monkeypatch.setattr(Outbox, "_mark_sent", mark)
    else:
        restore = lose_records(monkeypatch, lambda record: True)
        with pytest.raises(OSError):
            step(home, monkeypatch, "10", "10.6")
        restore()
    sold = fixture._wallet(home, "kraken")["recent_fills"][-1]
    assert sold["side"] == "sell"
    left = bought - Decimal(sold["qty"])
    for closes in (["10", "10.6"], ["10", "10.6", "10.6"]):  # The same bar again, then the next.
        check(home, monkeypatch, *closes)
        wallet = fixture._wallet(home, "kraken")
        assert [fill["side"] for fill in wallet["recent_fills"]] == ["buy", "sell"]
        (stop,) = wallet["open_orders"]
        assert Decimal(stop["qty"]) == Decimal(wallet["balances"]["SUI"]) == left
    from krellbot.run.reconcile import project_ownership

    # The journal names the sale once, as the wallet made it.
    sales = [row for row in fixture._tick_records(home) if Decimal(row["detail"]["exit_qty"])]
    assert [(row["detail"]["resolved_coid"], Decimal(row["detail"]["exit_qty"])) for row in sales] == [
        (sold["coid"], Decimal(sold["qty"]))
    ]
    if interrupted == "before_its_record":
        assert journal.summarize_record(sales[0]).endswith(f"take-profit sale {sold['qty']}")
    assert project_ownership(home, IDENTITY).attributable_qty == left


def test_a_ladder_armed_again_over_its_position_holds_like_a_recurring_plan_and_sells_at_no_target(home, monkeypatch):
    arm(home, ladder())
    step(home, monkeypatch, "10")
    assert PaperService(home=home).disarm(venue="kraken", pair="SUIUSD").ok
    arm(home, ladder())  # A new arm that owns what the stopped run left, with no average cost of its own.
    held = step(home, monkeypatch, "10", "10.6")  # Above the first target of the earlier run's buy.
    assert (held["outcome"], held["reason"]) == ("skipped", "holding")
    assert "installment skipped (holding)" in journal.summarize_record(fixture._tick_records(home)[-1])
    assert [fill["side"] for fill in fixture._wallet(home, "kraken")["recent_fills"]] == ["buy"]
    check(home, monkeypatch, "10", "10.6", "8")  # The stop still sells the whole position.
    wallet = fixture._wallet(home, "kraken")
    assert Decimal(wallet["balances"]["SUI"]) == 0 and not wallet["open_orders"]


def test_only_a_due_bar_records_an_installment_skipped_while_scaling_out(home, monkeypatch):
    arm(home, ladder(every=3))
    closes = ["10", "10", "10", "10.6", "10.6", "10.6", "10.6"]
    receipts = [step(home, monkeypatch, *closes[:n]) for n in range(1, len(closes) + 1)]
    assert [(row["outcome"], row["reason"]) for row in receipts[3:]] == [
        ("skipped", "take_profit"),
        ("waiting", "not_due"),
        ("waiting", "not_due"),
        ("skipped", "scaling_out"),
    ]


def test_a_sale_waits_while_the_wallet_would_fill_below_the_target_on_a_forming_bar(home, monkeypatch):
    arm(home, ladder(every=5))
    step(home, monkeypatch, "10")
    # The closed bar is above the first target. The paper wallet fills at the forming bar's lower price.
    candles = fixture._cache(home, "kraken", "SUIUSD", "10", "10", "10.6", forming="10.2")
    fixture._real_tick(home, "kraken", candles, monkeypatch, now=fixture.NOW_S + 3600)
    held = fixture._tick_records(home)[-1]["detail"]
    assert (held["installment"]["reason"], Decimal(held["exit_qty"])) == ("profit_price_not_met", 0)
    wallet = fixture._wallet(home, "kraken")
    (stop,) = wallet["open_orders"]
    assert [fill["side"] for fill in wallet["recent_fills"]] == ["buy"]
    assert Decimal(stop["qty"]) == Decimal(wallet["balances"]["SUI"])
    sale = step(home, monkeypatch, "10", "10.6", "10.6")  # That bar closed at the target: the sale goes through.
    assert (sale["reason"], sale["ladder"]["targets_filled"]) == ("take_profit", [1])
    assert [fill["side"] for fill in fixture._wallet(home, "kraken")["recent_fills"]] == ["buy", "sell"]
