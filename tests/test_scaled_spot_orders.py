"""Weighted DCA ladders and partial exits on a real paper wallet."""

import json
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot import config, journal
from krellbot.application import alerts, live_gate
from krellbot.application.paper import PaperService
from tests.test_recurring_spot_orders import IDENTITY, arm, check, close_position_on, fixture, plan, step, tick_on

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
    # A due buy names the mismatch; the trail's bar has none due. Both record it.
    assert receipt["reason"] == ("not_due" if action == "trail" else "protection_mismatch")
    assert fixture._tick_records(home)[-1]["detail"]["intent_refused"] == "protection_mismatch"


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
    assert step(home, monkeypatch, "10", "10.1")["reason"] == "not_due"
    assert fixture._tick_records(home)[-1]["detail"]["intent_refused"] == "protection_mismatch"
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
    # No buy is due on this bar, so its installment names no reason for one.
    assert (held["installment"]["reason"], Decimal(held["exit_qty"])) == ("not_due", 0)
    wallet = fixture._wallet(home, "kraken")
    (stop,) = wallet["open_orders"]
    assert [fill["side"] for fill in wallet["recent_fills"]] == ["buy"]
    assert Decimal(stop["qty"]) == Decimal(wallet["balances"]["SUI"])
    sale = step(home, monkeypatch, "10", "10.6", "10.6")  # That bar closed at the target: the sale goes through.
    assert (sale["reason"], sale["ladder"]["targets_filled"]) == ("take_profit", [1])
    assert [fill["side"] for fill in fixture._wallet(home, "kraken")["recent_fills"]] == ["buy", "sell"]


def bars(home, monkeypatch, *rows):
    """``step`` over bars with their own open, high, low and close: the installment receipt."""
    from krellbot.data.cache import cache_path, write_cache
    from krellbot.pack.model import Candle

    first = Candle(fixture.T0_MS, *(Decimal(10),) * 4, Decimal(100))
    later = [
        Candle(fixture.T0_MS + i * fixture.HOUR_MS, *map(Decimal, row), Decimal(100)) for i, row in enumerate(rows, 1)
    ]
    write_cache(home, "kraken", "SUIUSD", "1h", [first, *later])
    path = cache_path(home, "kraken", "SUIUSD", "1h")
    fixture._real_tick(home, "kraken", path, monkeypatch, now=fixture.NOW_S + (len(rows) - 1) * 3600)
    return fixture._tick_records(home)[-1]["detail"]["installment"]


def trailing(*, every, bps=200):
    pack = ladder(every=every)
    pack["execution"].pop("take_profits")
    pack["execution"]["trailing_stop_bps"] = bps
    return pack


WHOLE_NUMBER_FIELDS = [
    "entries.0.weight_bps",
    "take_profits.1.gain_bps",
    "take_profits.0.weight_bps",
    "trailing_stop_bps",
    "budget_schedule.every_bars",
]


@pytest.mark.parametrize("field", WHOLE_NUMBER_FIELDS)
def test_a_plan_whose_whole_numbers_are_written_as_floats_is_refused_before_it_can_arm(home, capsys, field):
    from krellbot.application.strategy import StrategyDraftService
    from krellbot.cli import cmd_arm

    pack = ladder()
    pack["execution"]["trailing_stop_bps"] = 200
    *keys, last = field.split(".")
    node = pack["execution"]
    for key in keys:
        node = node[int(key) if key.isdigit() else key]
    node[last] = float(node[last])  # The same number, written as 4000.0.
    fixture._sol_like_rules(home, "kraken", "SUIUSD")
    path = home / "plan.json"
    path.write_text(json.dumps(pack))
    assert f'"{last}": {node[last]}' in path.read_text()
    assert cmd_arm([str(path), "--venue", "kraken", "--mode", "paper", "--paper-balance", "1000"]) == 2
    assert f"execution.{field}:" in capsys.readouterr().out
    assert not PaperService(home=home).arm(path, venue="kraken", mode="paper", paper_balance=Decimal(1000)).ok
    assert not config.load_config(home).armed
    drafts = StrategyDraftService(home)
    saved = drafts.validate(drafts.create(pack)["revision_id"])
    assert not saved["runnable"]
    assert [error["field"] for error in saved["errors"]] == [f"execution.{field}"]


def test_a_plan_armed_with_whole_numbers_written_as_floats_keeps_its_stop_and_exit_and_later_runs(home, monkeypatch):
    from pathlib import Path

    from tests.test_recurring_spot_orders import tick_on

    pack = ladder(every=1)
    pack["exit"] = ["close", "<", "sma2"]
    pack["execution"]["trailing_stop_bps"] = 200
    arm(home, pack)
    fixture._sol_like_rules(home, "kraken", "SOLUSD")
    fixture._arm(home, "kraken", "SOLUSD", balance="1000", cap="10", pack_id="later-run")
    (first,) = [r for r in tick_on(home, monkeypatch, "10", "10") if r["pack"] == "scheduled-sui"]
    assert first["detail"]["installment"]["outcome"] == "filled"
    held = Decimal(fixture._wallet(home, "kraken")["balances"]["SUI"])
    # An earlier build armed this plan with every whole number written as a float.
    (armed,) = [a for a in config.load_config(home).armed if a.pack_id == "scheduled-sui"]
    stored = json.loads(Path(armed.pack_path).read_text(encoding="utf-8"))
    execution = stored["execution"]
    for row in execution["entries"] + execution["take_profits"]:
        row.update({key: float(value) for key, value in row.items() if key.endswith("_bps")})
    execution["trailing_stop_bps"] = 200.0
    execution["budget_schedule"]["every_bars"] = 1.0
    Path(armed.pack_path).write_text(json.dumps(stored), encoding="utf-8")

    records = tick_on(home, monkeypatch, "10", "10", "10.4")  # A buy would be due, and the stop rises.
    bar = fixture.T0_MS + 2 * fixture.HOUR_MS
    (refused,) = [r for r in records if r["pack"] == "scheduled-sui" and r["bar_ts"] == bar]
    assert refused["detail"]["intent_refused"] == "plan_refused"
    assert "installment" not in refused["detail"]
    assert any(r["pack"] == "later-run" and r["bar_ts"] == bar for r in records)
    wallet = fixture._wallet(home, "kraken")
    (stop,) = [order for order in wallet["open_orders"] if order["pair"] == "SUIUSD"]
    assert (Decimal(stop["stop_price"]), Decimal(stop["qty"])) == (Decimal("10.4") * Decimal("0.95"), held)

    records = tick_on(home, monkeypatch, "10", "10", "10.4", "10.1")  # Below its two-bar average: exit.
    (exit_tick,) = [r for r in records if r["pack"] == "scheduled-sui" and r["bar_ts"] == bar + fixture.HOUR_MS]
    assert (exit_tick["detail"]["reason"], Decimal(exit_tick["detail"]["exit_qty"])) == ("exit", held)
    assert Decimal(fixture._wallet(home, "kraken")["balances"]["SUI"]) == 0
    assert any(r["pack"] == "later-run" and r["bar_ts"] == bar + fixture.HOUR_MS for r in records)


@pytest.mark.parametrize(("trail", "raised"), [(None, "10.07"), (200, "10.38"), (900, "10.07")])
@pytest.mark.parametrize("sale", ["filled", "refused", "held"])
def test_a_bar_that_decides_a_profit_sale_still_raises_the_strategys_own_stop(home, monkeypatch, sale, trail, raised):
    from krellbot import run as kb_run

    pack = ladder(every=5)
    if trail:
        pack["execution"]["trailing_stop_bps"] = trail
    arm(home, pack)
    step(home, monkeypatch, "10")
    bought = Decimal(fixture._wallet(home, "kraken")["balances"]["SUI"])
    if sale == "held":
        monkeypatch.setattr(kb_run, "_unsettled_exits", lambda _view, _identity: ["an-earlier-exit"])
    # The pack's 5% stop under the 10.6 close is 10.07. A 2% trail is 10.38, a 9% trail 9.64.
    # A refused sale: the wallet would fill at the forming bar's 10.45, below the 10.50 target.
    candles = fixture._cache(
        home, "kraken", "SUIUSD", "10", "10", "10.6", forming="10.45" if sale == "refused" else None
    )
    fixture._real_tick(home, "kraken", candles, monkeypatch, now=fixture.NOW_S + 3600)
    detail = fixture._tick_records(home)[-1]["detail"]
    wallet = fixture._wallet(home, "kraken")
    (stop,) = wallet["open_orders"]
    assert Decimal(stop["stop_price"]) == Decimal(raised)
    assert Decimal(stop["qty"]) == Decimal(wallet["balances"]["SUI"]) == bought - Decimal(detail["exit_qty"])
    if sale == "filled":
        assert (detail["reason"], detail["installment"]["reason"]) == ("exit", "take_profit")
        assert Decimal(detail["exit_qty"]) > 0
    else:
        # Nothing was sold, so the journal keeps the strategy's own signal.
        assert (detail["reason"], Decimal(detail["exit_qty"])) == ("entry", 0)


@pytest.mark.parametrize("close", ["10.5", "10.78"])
def test_a_due_buy_waits_while_the_trailing_stop_is_at_or_above_the_close(home, monkeypatch, close):
    arm(home, trailing(every=1))
    bars(home, monkeypatch, ("10", "10", "10", "10"))
    # The next bar reaches 11. Its 2% trail, 10.78, is above or at its close.
    held = bars(home, monkeypatch, ("10", "10", "10", "10"), ("10", "11", "10.4", close))
    assert (held["outcome"], held["reason"]) == ("skipped", "stop_at_or_above_close")
    assert "installment skipped (stop at or above close)" in journal.summarize_record(fixture._tick_records(home)[-1])
    wallet = fixture._wallet(home, "kraken")
    assert [fill["side"] for fill in wallet["recent_fills"]] == ["buy"]
    (stop,) = wallet["open_orders"]
    assert (Decimal(stop["stop_price"]), Decimal(stop["qty"])) == (Decimal("10.78"), Decimal(wallet["balances"]["SUI"]))


@pytest.mark.parametrize("scaled", [True, False])
def test_a_stop_the_run_cannot_verify_is_shown_on_every_bar_and_skips_only_a_due_buy(home, monkeypatch, scaled):
    arm(home, ladder(every=3) if scaled else plan(every=3))
    step(home, monkeypatch, "10")
    wallet = fixture._wallet(home, "kraken")
    wallet["open_orders"][0]["coid"] = "foreign-stop"
    (home / "run" / "paper-kraken.json").write_text(json.dumps(wallet))
    unchanged = {key: wallet[key] for key in ("open_orders", "balances", "recent_fills")}
    waiting = step(home, monkeypatch, "10", "10.8")  # No buy is due. The 5% stop would rise to 10.26.
    record = fixture._tick_records(home)[-1]
    assert (waiting["outcome"], waiting["reason"]) == ("waiting", "not_due")
    assert record["detail"]["intent_refused"] == "protection_mismatch"
    assert journal.summarize_record(record) == "refused: protection_mismatch (SUIUSD)"
    assert {key: fixture._wallet(home, "kraken")[key] for key in unchanged} == unchanged
    due = step(home, monkeypatch, "10", "10.8", "10.8", "10.8")
    assert (due["outcome"], due["reason"]) == ("skipped", "protection_mismatch")
    assert fixture._tick_records(home)[-1]["detail"]["intent_refused"] == "protection_mismatch"
    # One Operations alert, counted on both bars: the one with no buy due and the due one.
    (alert,) = [a for a in alerts.collect(home, now=fixture.NOW_S + 3 * 3600) if a.code == "protection_mismatch"]
    assert (alert.kind, alert.severity, alert.pair, alert.count) == ("intent_refused", "warning", "SUIUSD", 2)
    assert {key: fixture._wallet(home, "kraken")[key] for key in unchanged} == unchanged


def test_the_trail_ignores_the_entry_bars_high_and_follows_later_highs_not_closes(home, monkeypatch):
    arm(home, trailing(every=5))
    entry = ("10", "12", "9.9", "10")  # The buy fills at this close. Its high came before the buy.
    bars(home, monkeypatch, entry)
    (stop,) = fixture._wallet(home, "kraken")["open_orders"]
    assert Decimal(stop["stop_price"]) == Decimal("9.80")
    bars(home, monkeypatch, entry, ("10", "11", "10.4", "10.5"))
    (stop,) = fixture._wallet(home, "kraken")["open_orders"]
    assert Decimal(stop["stop_price"]) == Decimal("10.78")  # From the high of 11, not the close of 10.5.


def test_the_trail_keeps_a_peak_only_the_journal_recorded(home, monkeypatch):
    arm(home, trailing(every=5))
    assert Decimal(step(home, monkeypatch, "10")["ladder"]["peak"]) == 10  # The wallet's receipt of the buy.
    assert Decimal(step(home, monkeypatch, "10", "11")["ladder"]["peak"]) == 11  # No fill: only the journal has it.
    lower = step(home, monkeypatch, "10", "11", "10.9")
    assert Decimal(lower["ladder"]["peak"]) == 11
    (stop,) = fixture._wallet(home, "kraken")["open_orders"]
    assert Decimal(stop["stop_price"]) == Decimal("10.78")


def test_a_jump_over_two_of_three_targets_sells_them_once_and_the_third_sells_the_rest(home, monkeypatch):
    pack = ladder(every=5)
    pack["execution"]["take_profits"] = [
        {"gain_bps": 500, "weight_bps": 3000},
        {"gain_bps": 1000, "weight_bps": 3000},
        {"gain_bps": 2000, "weight_bps": 4000},
    ]
    arm(home, pack)
    step(home, monkeypatch, "10")
    bought = Decimal(fixture._wallet(home, "kraken")["balances"]["SUI"])
    jump = step(home, monkeypatch, "10", "11.1")  # Above the first two targets, below the third.
    assert (jump["reason"], jump["ladder"]["targets_filled"], jump["ladder"]["completed"]) == ("take_profit", [1, 2], 2)
    wallet = fixture._wallet(home, "kraken")
    (sale,) = [fill for fill in wallet["recent_fills"] if fill["side"] == "sell"]
    assert Decimal(sale["qty"]) == (bought * Decimal("0.6")).quantize(Decimal("0.001"), rounding="ROUND_DOWN")
    (stop,) = wallet["open_orders"]
    assert Decimal(stop["qty"]) == bought - Decimal(sale["qty"])
    step(home, monkeypatch, "10", "11.1", "11.2")  # Still above the second target: nothing more is sold.
    assert [fill["side"] for fill in fixture._wallet(home, "kraken")["recent_fills"]] == ["buy", "sell"]
    last = step(home, monkeypatch, "10", "11.1", "11.2", "12.2")
    assert (last["ladder"]["targets_filled"], last["ladder"]["completed"]) == ([3], 3)
    wallet = fixture._wallet(home, "kraken")
    assert [fill["side"] for fill in wallet["recent_fills"]] == ["buy", "sell", "sell"]
    assert Decimal(wallet["balances"]["SUI"]) == 0 and not wallet["open_orders"]


def test_a_target_slice_that_rounds_to_no_units_waits_instead_of_selling():
    from krellbot.execution.ladder import Ladder
    from krellbot.execution.recurring import Installment
    from krellbot.pack.model import Candle, Target
    from krellbot.venues.base import PairRules

    plan_ = ladder()["execution"]
    scale = Ladder(level=1, count=2, average=Decimal(10), completed=0, peak=Decimal(10))
    owned = Decimal("0.001")  # 30% of it is less than one 0.001 lot.
    order = Installment("1", "SUIUSD", owned, 0, 1, 1, 0, Decimal(100), Decimal(40), Decimal(60), "due", scale)
    signal = Target(True, Decimal("10.07"), "entry")
    bar = Candle(fixture.T0_MS, *(Decimal("10.6"),) * 4, Decimal(100))
    rules = PairRules(ordermin=Decimal(0), costmin=Decimal(0), lot_decimals=3, price_decimals=2)
    assert scale.evaluate(order, plan_, bar, signal, rules, lambda: Decimal("10.59")) == signal
    assert (scale.sell, scale.targets, order.reason) == (Decimal(0), [], "profit_below_minimum")


def test_a_profit_sale_of_no_units_never_becomes_a_sale_of_the_whole_position(home, monkeypatch):
    from krellbot.execution.ladder import Ladder

    evaluate = Ladder.evaluate

    def no_units(self, *args, **kwargs):
        target = evaluate(self, *args, **kwargs)
        self.sell = Decimal(0)  # A sale decided for no units.
        return target

    arm(home, ladder(every=5))
    step(home, monkeypatch, "10")
    before = fixture._wallet(home, "kraken")
    monkeypatch.setattr(Ladder, "evaluate", no_units)
    step(home, monkeypatch, "10", "10.6")  # Above the first target.
    after = fixture._wallet(home, "kraken")
    assert (after["recent_fills"], after["balances"]) == (before["recent_fills"], before["balances"])
    (stop,) = after["open_orders"]
    assert Decimal(stop["qty"]) == Decimal(after["balances"]["SUI"])
    assert not [body for body in outbox_bodies(home) if body["kind"] == "exit"]  # Nothing was even committed.


def outbox_bodies(home):
    from krellbot.storage.database import OperationalStore

    rows = OperationalStore(home / "ops.sqlite").read_ledger()
    return [json.loads(json.loads(payload)["body"]) for _id, kind, payload in rows if kind == "outbox"]


def test_a_partial_sale_rests_what_it_leaves_under_the_strategys_stop_in_the_same_write(home, monkeypatch):
    from krellbot import run as kb_run

    arm(home, ladder(every=5))
    step(home, monkeypatch, "10")

    def no_raise(*_args, **_kwargs):
        raise RuntimeError("the tick stopped before any stop raise")

    monkeypatch.setattr(kb_run, "_raise_arm_stop", no_raise)
    assert step(home, monkeypatch, "10", "10.6")["reason"] == "take_profit"
    wallet = fixture._wallet(home, "kraken")
    (stop,) = wallet["open_orders"]
    # The pack's 5% stop under the 10.6 close, written with the sale itself.
    assert (Decimal(stop["stop_price"]), Decimal(stop["qty"])) == (Decimal("10.07"), Decimal(wallet["balances"]["SUI"]))


def test_the_paper_wallet_refuses_a_profit_sale_of_no_units_and_keeps_the_stop(home):
    from krellbot.execution.ladder import Ladder
    from krellbot.execution.recurring import Installment
    from krellbot.pack.model import Candle
    from krellbot.venues.base import PairRules, VenueRejectedError
    from krellbot.venues.paper import PaperVenue

    bar = Candle(fixture.T0_MS, *(Decimal(10),) * 4, Decimal(100))
    rules = PairRules(ordermin=Decimal("0.001"), costmin=Decimal(1), lot_decimals=3, price_decimals=2)
    wallet = PaperVenue(
        "kraken",
        rules_provider=lambda pair: rules,
        candle_reader=lambda venue, pair: [bar],
        home=home,
        starting_cash=Decimal(1000),
    )
    wallet.place_entry_with_stop("buy-1", Decimal(5), Decimal("9.5"), pair="SUIUSD")
    before = fixture._wallet(home, "kraken")
    scale = Ladder(level=0, count=2, average=Decimal(10), completed=0, peak=Decimal(10), targets=[1])
    owned = Decimal(5)
    order = Installment(
        "1",
        "SUIUSD",
        owned,
        0,
        1,
        1,
        0,
        Decimal(100),
        Decimal(50),
        Decimal(0),
        "profit_pending",
        scale,
        "buy-1",
        "sell-1",
    )
    with pytest.raises(VenueRejectedError) as nothing:
        wallet.place_exit("sell-1", Decimal(0), pair="SUIUSD", order=order)
    with pytest.raises(VenueRejectedError) as whole:
        wallet.place_exit("sell-1", owned, pair="SUIUSD", order=order)  # Never the whole position instead.
    # A typed refusal: the tick journals its code and settles the sale as never executed.
    assert nothing.value.code == whole.value.code == "profit_price_not_met"
    assert fixture._wallet(home, "kraken") == before


@pytest.mark.parametrize(
    "ladder_record",
    [{"peak": "eleven"}, {"peak": "NaN"}, {"peak": "Infinity"}, {"peak": None}, {"peak": 11.5}, {}, "eleven", None],
)
def test_a_damaged_peak_in_the_journal_neither_stops_the_tick_nor_moves_the_stop(home, monkeypatch, ladder_record):
    arm(home, trailing(every=5))
    step(home, monkeypatch, "10")
    step(home, monkeypatch, "10", "10.2")
    (path,) = (home / "journal").glob("*.jsonl")
    lines = path.read_text(encoding="utf-8").splitlines()
    last = max(i for i, line in enumerate(lines) if json.loads(line)["kind"] == "tick")
    record = json.loads(lines[last])  # Bar 2: no fill, so only the journal recorded its peak of 10.2.
    record["detail"]["installment"]["ladder"] = ladder_record
    lines[last] = json.dumps(record)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    (before,) = fixture._wallet(home, "kraken")["open_orders"]
    receipt = step(home, monkeypatch, "10", "10.2", "10.1")
    # The wallet's peak of 10 from the buy, then this bar's 10.1. The damaged record is left out.
    assert Decimal(receipt["ladder"]["peak"]) == Decimal("10.1")
    (stop,) = fixture._wallet(home, "kraken")["open_orders"]
    assert stop == before


@pytest.mark.parametrize("targets", [True, False])
def test_a_run_started_again_over_its_position_trails_with_no_recorded_buy_price(home, monkeypatch, targets):
    pack = ladder(every=5) if targets else trailing(every=5)
    pack["execution"]["trailing_stop_bps"] = 200
    arm(home, pack)
    rows = [("10", "10", "10", "10")]  # The buy at 10. Its 2% trail is 9.80.
    bars(home, monkeypatch, *rows)
    assert PaperService(home=home).disarm(venue="kraken", pair="SUIUSD").ok
    arm(home, pack)  # A new arm owns the position, with no buy price of its own.
    rows.append(("10", "10.4", "10", "10.2"))
    assert bars(home, monkeypatch, *rows)["reason"] == "holding"
    (stop,) = fixture._wallet(home, "kraken")["open_orders"]
    assert Decimal(stop["stop_price"]) == Decimal("10.19")  # 2% under the high of 10.4.
    rows.append(("10.3", "10.35", "10.25", "10.3"))
    assert Decimal(bars(home, monkeypatch, *rows)["ladder"]["peak"]) == Decimal("10.4")  # Kept with no fill.
    rows.append(("10.3", "10.6", "10.3", "10.5"))  # At the first target of the earlier run's buy price.
    bars(home, monkeypatch, *rows)
    wallet = fixture._wallet(home, "kraken")
    (stop,) = wallet["open_orders"]
    assert (Decimal(stop["stop_price"]), Decimal(stop["qty"])) == (Decimal("10.38"), Decimal(wallet["balances"]["SUI"]))
    assert [fill["side"] for fill in wallet["recent_fills"]] == ["buy"]  # No profit sale without a buy price.


def edit_plan_file(home, change):
    """Rewrite the armed plan file in place, as Krellbot itself never does."""
    (armed,) = [a for a in config.load_config(home).armed if a.pack_id == "scheduled-sui"]
    path = Path(armed.pack_path)
    pack = json.loads(path.read_text(encoding="utf-8"))
    if change == "fewer_entries":
        pack["execution"]["entries"] = [{"weight_bps": 10000, "order_type": "market", "time_in_force": "ioc"}]
    elif change == "fewer_targets":
        pack["execution"]["take_profits"] = [{"gain_bps": 500, "weight_bps": 10000}]
    else:
        pack["timeframe"] = "4h"
    path.write_text(json.dumps(pack), encoding="utf-8")


def tick_4h(home, monkeypatch, *closes):
    """One offline tick over closed four-hour bars from ``T0_MS``. Returns every tick record."""
    from krellbot.data.cache import cache_path, write_cache
    from krellbot.pack.model import Candle

    step_ms = 4 * fixture.HOUR_MS
    candles = [Candle(fixture.T0_MS + i * step_ms, *(Decimal(c),) * 4, Decimal(100)) for i, c in enumerate(closes)]
    write_cache(home, "kraken", "SUIUSD", "4h", candles)
    now = (fixture.T0_MS + len(closes) * step_ms) // 1000 + 60
    fixture._real_tick(home, "kraken", cache_path(home, "kraken", "SUIUSD", "4h"), monkeypatch, now=now)
    return fixture._tick_records(home)


@pytest.mark.parametrize("change", ["fewer_entries", "fewer_targets", "another_timeframe"])
def test_a_plan_changed_under_its_position_holds_buys_and_profit_sales_and_keeps_its_stop_and_exit(
    home, monkeypatch, change
):
    arm(home, {**ladder(every=1), "exit": ["close", "<", "sma2"]})
    fixture._sol_like_rules(home, "kraken", "SOLUSD")
    fixture._arm(home, "kraken", "SOLUSD", balance="1000", cap="10", pack_id="later-run")
    closes = ["10", "10"]
    tick_on(home, monkeypatch, *closes)  # The first weighted buy.
    if change == "fewer_targets":
        closes.append("10.6")
        tick_on(home, monkeypatch, *closes)  # The first target sells 30%.
    edit_plan_file(home, change)
    held = Decimal(fixture._wallet(home, "kraken")["balances"]["SUI"])

    def sui(rows):
        return [row for row in rows if row["pair"] == "SUIUSD"]

    fills = sui(fixture._wallet(home, "kraken")["recent_fills"])

    def run_check(*more):
        records = (
            tick_4h(home, monkeypatch, "10", *more)
            if change == "another_timeframe"
            else tick_on(home, monkeypatch, *closes, *more)
        )
        bar = records[-1]["bar_ts"]
        (mine,) = [r for r in records if r["pack"] == "scheduled-sui" and r["bar_ts"] == bar]
        assert any(r["pack"] == "later-run" and r["bar_ts"] == bar for r in records)  # Later runs still tick.
        return mine

    first = run_check("10.6")  # A buy would be due.
    assert (first["detail"]["installment"]["outcome"], first["detail"]["installment"]["reason"]) == (
        "skipped",
        "plan_changed",
    )
    assert journal.summarize_record(first).endswith("installment skipped (plan changed)")
    # Above every profit target: the run sells at none of them, and its stop rises 5% under the close.
    higher = run_check("10.6", "12")["detail"]
    assert (higher["installment"]["reason"], Decimal(higher["exit_qty"])) == ("plan_changed", 0)
    wallet = fixture._wallet(home, "kraken")
    (stop,) = sui(wallet["open_orders"])
    assert (Decimal(stop["stop_price"]), Decimal(stop["qty"])) == (Decimal("11.4"), held)
    assert sui(wallet["recent_fills"]) == fills
    exit_tick = run_check("10.6", "12", "11.5")["detail"]  # Below its two-bar average: the exit sells it all.
    assert (exit_tick["reason"], Decimal(exit_tick["exit_qty"])) == ("exit", held)
    wallet = fixture._wallet(home, "kraken")
    assert Decimal(wallet["balances"]["SUI"]) == 0 and not sui(wallet["open_orders"])
    # Once flat, the plan buys again from its first entry. A first bar off the plan's bars never comes due.
    after = run_check("10.6", "12", "11.5", "12.5")["detail"]["installment"]
    expected = ("skipped", "plan_changed") if change == "another_timeframe" else ("filled", "filled")
    assert (after["outcome"], after["reason"]) == expected


@pytest.mark.parametrize(("every", "receipt"), [(5, ("waiting", "not_due")), (1, ("skipped", "reconciliation"))])
def test_a_held_profit_sale_leaves_the_installment_with_its_own_reason(home, monkeypatch, every, receipt):
    from krellbot import run as kb_run

    arm(home, ladder(every=every))
    step(home, monkeypatch, "10")
    monkeypatch.setattr(kb_run, "_unsettled_exits", lambda _view, _identity: ["an-earlier-exit"])
    held = step(home, monkeypatch, "10", "10.6")  # Above the first target while an earlier exit is unsettled.
    assert (held["outcome"], held["reason"]) == receipt
    assert "profit" not in journal.summarize_record(fixture._tick_records(home)[-1])
    assert [fill["side"] for fill in fixture._wallet(home, "kraken")["recent_fills"]] == ["buy"]


@pytest.mark.parametrize("before", ["not_due", "profit_pending"])
@pytest.mark.parametrize("refusal", ["profit_price_not_met", "protection_mismatch"])
def test_a_sale_the_wallet_refuses_names_its_reason_only_in_place_of_a_due_buy(home, before, refusal):
    from krellbot.execution.ladder import Ladder
    from krellbot.execution.recurring import Installment
    from krellbot.pack.model import Candle
    from krellbot.venues.base import PairRules, VenueRejectedError
    from krellbot.venues.paper import PaperVenue

    bar = Candle(fixture.T0_MS, *(Decimal(10),) * 4, Decimal(100))
    rules = PairRules(ordermin=Decimal("0.001"), costmin=Decimal(1), lot_decimals=3, price_decimals=2)
    wallet = PaperVenue(
        "kraken",
        rules_provider=lambda pair: rules,
        candle_reader=lambda venue, pair: [bar],
        home=home,
        starting_cash=Decimal(1000),
    )
    wallet.place_entry_with_stop("buy-1", Decimal(5), Decimal("9.5"), pair="SUIUSD")
    before_wallet = fixture._wallet(home, "kraken")
    # The wallet sells at 9.99. A 10.50 minimum is out of reach; a stop under another id is not the run's.
    minimum, stop_coid = (Decimal("10.5"), "buy-1") if refusal == "profit_price_not_met" else (Decimal(9), "other")
    scale = Ladder(level=0, count=2, average=Decimal(9), completed=0, peak=Decimal(10), sell=Decimal(1))
    scale.minimum, scale.targets = minimum, [1]
    order = Installment(
        "1", "SUIUSD", Decimal(5), 0, 1, 1, 0, Decimal(100), Decimal(50), Decimal(0), before, scale, stop_coid, "sell-1"
    )
    with pytest.raises(VenueRejectedError) as refused:
        wallet.place_exit("sell-1", Decimal(1), pair="SUIUSD", order=order)
    assert refused.value.code == refusal  # Typed: the tick journals it and settles the sale as never executed.
    assert order.reason == (refusal if before == "profit_pending" else "not_due")
    assert fixture._wallet(home, "kraken") == before_wallet


def test_a_profit_sale_the_wallet_would_fill_below_its_target_is_never_committed(home, monkeypatch):
    from krellbot.execution import obligations

    arm(home, ladder(every=5))
    step(home, monkeypatch, "10")
    # The closed bar is above the first target. The wallet would sell at the forming bar's lower price.
    candles = fixture._cache(home, "kraken", "SUIUSD", "10", "10", "10.6", forming="10.2")
    fixture._real_tick(home, "kraken", candles, monkeypatch, now=fixture.NOW_S + 3600)
    assert not [body for body in outbox_bodies(home) if body["kind"] == "exit"]
    assert not obligations.read_obligations(home).blocks_entries(venue="kraken", mode="paper")
    held = Decimal(fixture._wallet(home, "kraken")["balances"]["SUI"])
    result = close_position_on(home, "10", "10.6")  # Close position does not wait for the next run.
    assert (result.ok, result.code, result.sold_qty) == (True, "position_closed", held)


def exit_intents(home):
    """Each exit committed to the Outbox, oldest first: its coid and whether it was marked sent."""
    from krellbot.storage.database import OperationalStore

    rows = OperationalStore(home / "ops.sqlite").read_ledger()
    records = [json.loads(payload) for _id, kind, payload in rows if kind == "outbox"]
    return [(row["coid"], row["sent"]) for row in records if json.loads(row["body"])["kind"] == "exit"]


@pytest.mark.parametrize("after", ["close", "next_run"])
@pytest.mark.parametrize(("every", "receipt"), [(5, ("waiting", "not_due")), (1, ("skipped", "profit_price_not_met"))])
def test_a_profit_sale_the_wallet_refuses_as_it_sells_is_journaled_and_settled_as_never_executed(
    home, monkeypatch, every, receipt, after
):
    from krellbot.execution import obligations
    from krellbot.venues.paper import PaperVenue

    arm(home, ladder(every=every))
    step(home, monkeypatch, "10")
    bought = Decimal(fixture._wallet(home, "kraken")["balances"]["SUI"])
    modeled = PaperVenue.modeled_exit_price
    reads = []

    def falls_before_the_sale(self, pair):
        # An online run reads candles again for each price. The tick decides the
        # sale at its own read. By the wallet's read as it sells, the price fell.
        reads.append(pair)
        return modeled(self, pair) - (Decimal("0.5") if len(reads) > 1 else 0)

    monkeypatch.setattr(PaperVenue, "modeled_exit_price", falls_before_the_sale)
    check(home, monkeypatch, "10", "10.6")  # Above the first target when the tick decides.
    record = fixture._tick_records(home)[-1]
    detail = record["detail"]
    assert len(reads) == 2  # Decided, then refused by the wallet.
    assert (detail["reason"], Decimal(detail["exit_qty"])) == ("entry", 0)
    assert (detail["installment"]["outcome"], detail["installment"]["reason"]) == receipt
    assert detail["intent_refused"] == "profit_price_not_met"
    assert journal.summarize_record(record) == "refused: profit_price_not_met (SUIUSD)"
    (alert,) = [a for a in alerts.collect(home, now=fixture.NOW_S + 3600) if a.code == "profit_price_not_met"]
    assert (alert.kind, alert.pair) == ("intent_refused", "SUIUSD")
    # Committed once, never sent, and settled as never executed: nothing stays open.
    ((refused, sent),) = exit_intents(home)
    assert sent is False
    assert not obligations.read_obligations(home).unresolved
    settled = obligations.read_resolution(home, refused)
    assert (settled["outcome"], settled["filled_qty"], settled["code"]) == ("absent", "0", "profit_price_not_met")
    wallet = fixture._wallet(home, "kraken")
    assert [fill["side"] for fill in wallet["recent_fills"]] == ["buy"]
    (stop,) = wallet["open_orders"]
    # The stop still covers all that is owned, and rises to the pack's 5% under the 10.6 close.
    assert (Decimal(stop["qty"]), Decimal(stop["stop_price"])) == (bought, Decimal("10.07"))
    monkeypatch.setattr(PaperVenue, "modeled_exit_price", modeled)
    if after == "close":
        result = close_position_on(home, "10", "10.6")  # Close position does not wait for the next run.
        assert (result.ok, result.code, result.sold_qty) == (True, "position_closed", bought)
        return
    # The next run decides afresh, under its own bar's id. The refused id is never sent.
    sale = step(home, monkeypatch, "10", "10.6", "10.62")
    assert (sale["reason"], sale["ladder"]["targets_filled"]) == ("take_profit", [1])
    ((first, first_sent), (later, later_sent)) = exit_intents(home)
    assert (first, first_sent, later_sent) == (refused, False, True) and later != refused
    wallet = fixture._wallet(home, "kraken")
    assert [(fill["side"], fill["coid"]) for fill in wallet["recent_fills"][1:]] == [("sell", later)]
    (stop,) = wallet["open_orders"]
    assert Decimal(stop["qty"]) == Decimal(wallet["balances"]["SUI"]) < bought
    assert not obligations.read_obligations(home).unresolved


def test_a_warmup_bar_still_raises_the_trailing_stop(home, monkeypatch):
    from krellbot.data.cache import cache_path, write_cache
    from krellbot.pack.model import Candle

    arm(home, trailing(every=5))
    bars(home, monkeypatch, ("10", "10", "10", "10"))  # The buy at 10. Its 2% trail is 9.80.
    # The feed has only this bar, so the exit's two-bar average has no value: the signal is warming up.
    later = Candle(fixture.T0_MS + 2 * fixture.HOUR_MS, Decimal(10), Decimal(11), Decimal(10), Decimal("10.9"), 100)
    write_cache(home, "kraken", "SUIUSD", "1h", [later])
    path = cache_path(home, "kraken", "SUIUSD", "1h")
    fixture._real_tick(home, "kraken", path, monkeypatch, now=fixture.NOW_S + 3600)
    assert fixture._tick_records(home)[-1]["detail"]["reason"] == "warmup"
    (stop,) = fixture._wallet(home, "kraken")["open_orders"]
    assert Decimal(stop["stop_price"]) == Decimal("10.78")  # 2% under the high of 11.


def test_the_trails_peak_follows_bars_whose_stop_cannot_be_verified(home, monkeypatch):
    arm(home, trailing(every=5))
    rows = [("10", "10", "10", "10")]
    bars(home, monkeypatch, *rows)
    path = home / "run" / "paper-kraken.json"

    def name_stop(coid):
        wallet = json.loads(path.read_text(encoding="utf-8"))
        previous, wallet["open_orders"][0]["coid"] = wallet["open_orders"][0]["coid"], coid
        path.write_text(json.dumps(wallet), encoding="utf-8")
        return previous

    own = name_stop("foreign-stop")
    rows.append(("10", "11", "10", "10.5"))
    seen = bars(home, monkeypatch, *rows)
    assert fixture._tick_records(home)[-1]["detail"]["intent_refused"] == "protection_mismatch"
    assert Decimal(seen["ladder"]["peak"]) == 11
    name_stop(own)
    rows.append(("10.5", "10.6", "10.4", "10.5"))
    bars(home, monkeypatch, *rows)
    (stop,) = fixture._wallet(home, "kraken")["open_orders"]
    assert Decimal(stop["stop_price"]) == Decimal("10.78")  # 2% under the high of 11, seen while unverified.


def test_the_trails_peak_follows_the_high_of_an_exit_bar_whose_sale_is_held(home, monkeypatch):
    from krellbot import run as kb_run

    arm(home, {**trailing(every=5), "exit": ["close", "<", "sma2"]})
    rows = [("10", "10", "10", "10")]  # The buy at 10. Its 2% trail is 9.80.
    bars(home, monkeypatch, *rows)
    unsettled = kb_run._unsettled_exits
    monkeypatch.setattr(kb_run, "_unsettled_exits", lambda _view, _identity: ["an-earlier-exit"])
    rows.append(("10", "10.6", "9.9", "9.9"))  # Below its two-bar average: an exit, held. Its high is 10.6.
    held = bars(home, monkeypatch, *rows)
    detail = fixture._tick_records(home)[-1]["detail"]
    assert (detail["reason"], Decimal(detail["exit_qty"])) == ("exit", 0)
    assert Decimal(held["ladder"]["peak"]) == Decimal("10.6")
    (stop,) = fixture._wallet(home, "kraken")["open_orders"]
    assert Decimal(stop["stop_price"]) == Decimal("9.80")  # An exit bar raises no stop.
    monkeypatch.setattr(kb_run, "_unsettled_exits", unsettled)
    rows.append(("9.9", "10.5", "9.9", "10.45"))
    bars(home, monkeypatch, *rows)
    wallet = fixture._wallet(home, "kraken")
    (stop,) = wallet["open_orders"]
    # 2% under the held exit bar's high of 10.6, not this bar's 10.5.
    assert (Decimal(stop["stop_price"]), Decimal(stop["qty"])) == (Decimal("10.38"), Decimal(wallet["balances"]["SUI"]))


@pytest.mark.parametrize("trail", [None, 200])
def test_a_position_with_no_recorded_buy_price_sells_at_no_target_even_with_no_venue_minimum(trail):
    from krellbot.execution.ladder import Ladder
    from krellbot.execution.recurring import Installment
    from krellbot.pack.model import Candle, Target
    from krellbot.venues.base import PairRules

    plan_ = ladder()["execution"]
    if trail:
        plan_["trailing_stop_bps"] = trail
    scale = Ladder(level=0, count=2, average=Decimal(0), completed=0, peak=Decimal(0))
    order = Installment("1", "SUIUSD", Decimal(5), 0, 1, 1, 0, Decimal(100), Decimal(40), Decimal(60), "due", scale)
    signal = Target(True, Decimal("9.5"), "entry")
    bar = Candle(fixture.T0_MS, Decimal(10), Decimal("10.4"), Decimal(10), Decimal(10), Decimal(100))
    rules = PairRules(ordermin=Decimal(0), costmin=Decimal(0), lot_decimals=3, price_decimals=2)
    target = scale.evaluate(order, plan_, bar, signal, rules, lambda: Decimal("9.99"))
    assert (scale.sell, scale.targets, order.reason) == (Decimal(0), [], "basis_unknown")
    # The trail needs no buy price: 2% under the high of 10.4.
    assert target == (Target(True, Decimal("10.192"), "entry") if trail else signal)


@pytest.mark.parametrize(
    ("level", "completed", "fits"),
    [(0, 0, True), (1, 0, True), (2, 0, False), (-1, 0, False), (0, 1, True), (0, 2, False)],
)
def test_saved_progress_fits_a_plan_only_while_its_next_entry_and_completed_targets_exist(level, completed, fits):
    from krellbot.execution.ladder import Ladder

    plan_ = ladder()["execution"]  # Two entries and two profit targets.
    assert Ladder(level, 2, Decimal(10), completed, Decimal(10)).fits(plan_) is fits


def test_a_wallet_that_cannot_price_a_profit_sale_holds_it_and_the_run_goes_on(home, monkeypatch):
    from krellbot.venues.paper import PaperVenue

    arm(home, ladder(every=5))
    step(home, monkeypatch, "10")

    def feed_down(self, pair):
        raise RuntimeError("the candle feed could not be read")

    monkeypatch.setattr(PaperVenue, "modeled_exit_price", feed_down)
    detail = check(home, monkeypatch, "10", "10.6")  # Above the first target.
    assert (detail["installment"]["reason"], Decimal(detail["exit_qty"])) == ("not_due", 0)
    assert not [body for body in outbox_bodies(home) if body["kind"] == "exit"]
    wallet = fixture._wallet(home, "kraken")
    (stop,) = wallet["open_orders"]
    assert [fill["side"] for fill in wallet["recent_fills"]] == ["buy"]
    assert Decimal(stop["stop_price"]) == Decimal("10.07")  # The strategy's 5% stop still rises.
