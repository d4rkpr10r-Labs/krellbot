"""Known crossings with real pack validation and no paper wallet mutations."""

import json
from decimal import ROUND_FLOOR, Decimal, Inexact, localcontext
from pathlib import Path

import pytest

from krellbot import cli
from krellbot.pack.lint import check_document


def pack(model="grid_cross"):
    source = json.loads((Path(__file__).parent / "fixtures/packs/valid.json").read_bytes())
    return {
        **source,
        "schema_version": 1.1,
        "entry": ["close", ">", 1],
        "exit": ["sma2", "<", 1],
        "indicators": {"sma2": {"fn": "sma", "src": "close", "len": 2}},
        "risk": {"max_account_pct": 20, "stop": {"type": "pct", "pct": 30}},
        "execution": {
            "entries": [
                {"order_type": "limit", "limit_price": "10", "time_in_force": "gtc", "weight_bps": 5000},
                {"order_type": "limit", "limit_price": "8", "time_in_force": "gtc", "weight_bps": 5000},
            ],
            "grid": {"sell_limits": ["12", "10"], "model": model},
        },
    }


def recording():
    ranges = [(11, 11), (11, 11), (10, 12), (9, 14), (7.9, 12), (10, 13), (9, 11)]
    return {
        "venue": "kraken",
        "pair": "SUIUSD",
        "timeframe": "1h",
        "cash": "400",
        "fee_bps": 0,
        "frames": [
            {"ts_ms": i * 3600000, "open": "11", "close": "11", "low": str(low), "high": str(high), "volume": "30"}
            for i, (low, high) in enumerate(ranges)
        ],
    }


def booked():
    tape = recording()
    for frame in tape["frames"]:
        frame["book"] = {"observed_at_ms": frame["ts_ms"] + 3600000, "asks": [], "bids": []}
    return tape


def simulate(plan, tape):
    from krellbot.execution.grid import replay_grid

    return replay_grid(plan, tape)


def test_known_crossings_touch_is_not_a_fill_round_trip_and_replenish():
    assert check_document(pack()) == []
    result = simulate(pack(), recording())
    assert (result["model"]["id"], result["model"]["resolution"], result["model"]["size"]) == (
        "grid_cross",
        "bar",
        "unknown",
    )
    # Bar 2 only touches 10. Bar 3 crosses it.
    assert [(f["bar"], f["level"], f["side"], Decimal(f["price"]), Decimal(f["qty"])) for f in result["fills"]] == [
        (3, 1, "buy", 10, 4),
        (4, 2, "buy", 8, 5),
        (5, 1, "sell", 12, 4),
        (5, 2, "sell", 10, 5),
        (6, 1, "buy", 10, 4),
    ]
    assert [Decimal(row["realized"]) for row in result["levels"]] == [8, 10]
    assert [Decimal(row["held"]) for row in result["levels"]] == [4, 0]
    assert Decimal(result["cash"]) == 378
    assert simulate(pack(), recording()) == result
    assert json.loads(json.dumps(result)) == result  # Plain JSON, ready for a later workstation route.


def test_stop_precedes_profitable_cross_and_costs_lower_returns():
    tape = recording()
    tape["frames"][4]["low"] = "6"
    tape["frames"][4]["high"] = "15"
    tape["fee_bps"] = 20
    result = simulate(pack(), tape)
    sale = result["fills"][1]
    assert sale["reason"] == "stop"
    assert Decimal(sale["price"]) == 7
    assert Decimal(sale["fee"]) > 0
    assert Decimal(result["levels"][0]["realized"]) < 0


def test_observed_depth_is_consumed_once_and_partial_sales_keep_inventory():
    tape = booked()
    tape["frames"][3]["book"].update(asks=[["8", "5"]], bids=[["7.9", "3"]])
    tape["frames"][5]["book"].update(asks=[["13", "2"]], bids=[["12", "2"]])
    result = simulate(pack("depth_constrained"), tape)
    assert result["model"]["resolution"] == "order_book"
    assert sum(Decimal(f["qty"]) for f in result["fills"] if f["side"] == "buy") == 5
    assert sum(Decimal(f["qty"]) for f in result["fills"] if f["side"] == "sell") == 2
    assert sum(Decimal(row["held"]) for row in result["levels"]) == 3
    tape["frames"][3]["book"]["observed_at_ms"] += 1
    with pytest.raises(ValueError, match="book"):
        simulate(pack("depth_constrained"), tape)


@pytest.mark.parametrize("invalid", ["duplicated", "market", "target", "mixed"])
def test_rejects_ambiguous_ladders(invalid):
    bad = pack()
    plan = bad["execution"]
    if invalid == "duplicated":
        plan["entries"][1]["limit_price"] = "10"
    if invalid == "market":
        plan["entries"][1] = {"order_type": "market", "time_in_force": "ioc", "weight_bps": 5000}
    if invalid == "target":
        plan["grid"]["sell_limits"][1] = "7"
    if invalid == "mixed":
        plan["trailing_stop_bps"] = 100
    assert check_document(bad)
    with pytest.raises(ValueError):
        simulate(bad, recording())


def test_no_lookahead_unknown_size_and_strict_asset_binding():
    tape = recording()
    baseline = simulate(pack(), tape)
    tape["frames"][-1]["low"] = "10"
    changed = simulate(pack(), tape)
    assert baseline["fills"][:-1] == changed["fills"]
    for domain in ("recording", "decisions", "cash"):
        assert baseline["sha256"][domain] != changed["sha256"][domain]
    assert baseline["sha256"]["pack"] == changed["sha256"]["pack"]
    tape["pair"] = "ETHUSD"
    with pytest.raises(ValueError):
        simulate(pack(), tape)
    with pytest.raises(ValueError):
        simulate(pack("depth_constrained"), recording())


def test_last_level_orders_explain_resting_buy_and_held_sell():
    result = simulate(pack(), recording())
    first, second = result["levels"]
    assert first["resting"] == {"side": "sell", "price": "12", "qty": first["held"]}
    assert second["resting"] == {"side": "buy", "price": "8", "qty": "5.00000000"}


def test_consecutive_bars_and_depth_price_priority_are_mandatory():
    tape = recording()
    tape["frames"][1]["ts_ms"] += 1
    with pytest.raises(ValueError, match="consecutive"):
        simulate(pack(), tape)
    tape = recording()
    tape["frames"][0]["book"] = {"observed_at_ms": 3600000, "asks": [["9", "5"], ["8", "4"]], "bids": []}
    for frame in tape["frames"][1:]:
        frame["book"] = {"observed_at_ms": frame["ts_ms"] + 3600000, "asks": [], "bids": []}
    with pytest.raises(ValueError, match="unordered book"):
        simulate(pack("depth_constrained"), tape)


def test_a_whole_cap_written_as_a_float_allocates_exactly_and_a_float_weight_is_refused():
    grid = pack()
    grid["risk"]["max_account_pct"] = 20.0  # The v1 rules accept this cap.
    assert check_document(grid) == []
    assert simulate(grid, recording())["levels"] == simulate(pack(), recording())["levels"]
    grid["execution"]["entries"][0]["weight_bps"] = 5000.0  # Execution counts refuse a decimal point.
    assert [error["field"] for error in check_document(grid)] == ["execution.entries.0.weight_bps"]
    with pytest.raises(ValueError):
        simulate(grid, recording())


def test_expanded_risk_controls_cannot_silently_drop_out_of_grid_replay():
    grid = pack()
    grid["risk"]["protections"] = {"version": 1, "cooldown": {"lock_bars": 3}}  # Valid in a v1 pack.
    assert [error["field"] for error in check_document(grid)] == ["execution.grid"]
    with pytest.raises(ValueError):
        simulate(grid, recording())


@pytest.mark.parametrize("execution", ["grid", ["grid"], {"grid": 1}])
def test_a_document_that_is_not_a_spot_plan_is_refused_as_a_value(execution):
    legacy = {"id": "old-pack", "public_label": "Old pack", "execution": execution}
    with pytest.raises(ValueError):
        simulate(legacy, recording())


def test_a_deeply_nested_plan_is_refused_as_a_value():
    deep = pack()
    rule = ["close", ">", 1]
    for _ in range(5000):
        rule = {"all": [rule]}
    deep["entry"] = rule
    with pytest.raises(ValueError):
        simulate(deep, recording())


def test_replay_never_reads_the_callers_decimal_context():
    tape = recording()
    tape["fee_bps"] = 7
    expected = simulate(pack(), tape)
    with localcontext() as context:
        context.rounding = ROUND_FLOOR
        context.traps[Inexact] = True
        assert simulate(pack(), tape) == expected


def test_book_mode_stop_wins_a_bar_whose_low_reached_it():
    tape = booked()
    tape["frames"][3]["book"]["asks"] = [["10", "4"]]  # Level 1 buys 4 at 10. Its stop is 7.
    tape["frames"][4].update(low="6", high="13")
    tape["frames"][4]["book"].update(bids=[["12.5", "10"]], asks=[["12.6", "1"]])
    result = simulate(pack("depth_constrained"), tape)
    sale = result["fills"][-1]
    assert (sale["bar"], sale["level"], sale["side"], sale["reason"]) == (4, 1, "sell", "stop")
    assert Decimal(sale["price"]) == 7  # Never above the stop, though the closing bid was 12.5.
    assert Decimal(result["levels"][0]["realized"]) == -12


def fills(result):
    return [
        (f["bar"], f["level"], f["side"], Decimal(f["price"]), Decimal(f["qty"]), f["reason"]) for f in result["fills"]
    ]


def test_book_mode_resting_orders_fill_at_their_own_limits_not_at_better_quotes():
    tape = booked()
    tape["frames"][3]["book"].update(asks=[["8.5", "10"]], bids=[["8.4", "1"]])
    tape["frames"][5]["book"].update(asks=[["13.1", "10"]], bids=[["13", "10"]])
    result = simulate(pack("depth_constrained"), tape)
    assert fills(result) == [
        (3, 1, "buy", 10, 4, "limit"),  # An ask of 8.5 only shows that the buy at 10 filled.
        (5, 1, "sell", 12, 4, "limit"),  # A bid of 13 only shows that the sale at 12 filled.
    ]
    assert Decimal(result["levels"][0]["realized"]) == 8
    assert Decimal(result["cash"]) == 408
    assert "fills at its own limit" in result["model"]["assumptions"]


def test_book_mode_pack_exit_sells_into_the_next_closing_bids():
    plan = pack("depth_constrained")
    plan["exit"] = ["sma2", "<", 10.5]
    tape = booked()
    tape["frames"][3]["book"]["asks"] = [["10", "4"]]
    tape["frames"][4]["close"] = "9.9"  # Bar 4 closes on the exit signal.
    tape["frames"][5]["book"]["bids"] = [["11.5", "1"], ["11", "10"]]
    assert fills(simulate(plan, tape)) == [
        (3, 1, "buy", 10, 4, "limit"),
        (5, 1, "sell", Decimal("11.5"), 1, "signal_exit"),
        (5, 1, "sell", 11, 3, "signal_exit"),
    ]


def test_book_mode_stop_applies_on_the_purchase_bar():
    tape = booked()
    # Bar 3 opens at 11, falls to 6 and closes at 9.5. Level 1 buys at 10, so its stop at 7 is hit too.
    tape["frames"][3].update(open="11", high="11", low="6", close="9.5")
    tape["frames"][3]["book"].update(asks=[["9.6", "10"]], bids=[["9.5", "1"]])
    tape["frames"][4]["book"]["bids"] = [["8", "10"]]
    result = simulate(pack("depth_constrained"), tape)
    assert fills(result) == [
        (3, 1, "buy", 10, 4, "limit"),
        (3, 1, "sell", 7, 1, "stop"),  # The closing bids hold one unit, sold at no more than the stop.
        (4, 1, "sell", 7, 3, "stop"),  # The triggered stop sells the rest into the next closing bids.
    ]
    assert Decimal(result["levels"][0]["realized"]) == -12


def test_a_stop_left_unsold_on_its_purchase_bar_halts_the_other_buys():
    tape = booked()
    tape["frames"][3].update(open="11", high="11", low="6", close="8")
    tape["frames"][3]["book"].update(asks=[["7.9", "10"]], bids=[["7.8", "1"]])
    result = simulate(pack("depth_constrained"), tape)
    assert fills(result) == [
        (3, 1, "buy", 10, 4, "limit"),
        (3, 1, "sell", 7, 1, "stop"),  # Three units are left to sell, so level 2 does not buy at 8.
    ]
    assert [row["pending_exit"] for row in result["levels"]] == ["stop", None]


def stop_then_pack_exit():
    """Level 1 buys 4 at 10 with a stop at 7. Bar 4 falls through the stop, sells 1 and closes on a pack exit."""
    plan = pack("depth_constrained")
    plan["exit"] = ["sma2", "<", 10.5]
    tape = booked()
    tape["frames"][3]["book"]["asks"] = [["10", "4"]]
    tape["frames"][4].update(low="6.5", close="9.9")
    tape["frames"][4]["book"]["bids"] = [["6.9", "1"]]
    # Bars 5 and 6 recover above the stop, close on the pack exit again, and their bids take the rest.
    tape["frames"][5].update(open="9.9", high="10", low="9.4", close="9.5")
    tape["frames"][5]["book"].update(bids=[["9.5", "1"]], asks=[["9.6", "10"]])
    tape["frames"][6].update(open="9.5", high="9.8", low="9.4", close="9.7")
    tape["frames"][6]["book"].update(bids=[["9.6", "10"]], asks=[["9.7", "10"]])
    return plan, tape


def test_book_mode_a_triggered_stop_keeps_its_cap_after_a_pack_exit():
    plan, tape = stop_then_pack_exit()
    result = simulate(plan, tape)
    assert [row["signal"] for row in result["decisions"]][-2:] == ["exit", "exit"]
    assert fills(result) == [
        (3, 1, "buy", 10, 4, "limit"),
        (4, 1, "sell", Decimal("6.9"), 1, "stop"),
        (5, 1, "sell", 7, 1, "stop"),  # Not 9.5: the pack exit cannot lift the triggered stop's cap.
        (6, 1, "sell", 7, 2, "stop"),
    ]
    assert Decimal(result["levels"][0]["realized"]) == Decimal("-12.1")
    assert "A later pack exit leaves a triggered stop in place" in result["model"]["assumptions"]


def test_the_ledger_still_reports_a_triggered_stop_when_the_last_bar_signals_an_exit():
    plan, tape = stop_then_pack_exit()
    signals = {row["bar"]: row["signal"] for row in simulate(plan, tape)["decisions"]}
    assert signals[5] == "exit"  # Bar 5 acts on bar 4's close.
    del tape["frames"][5:]  # Now the recording ends on bar 4, which triggered the stop and closed on the exit.
    result = simulate(plan, tape)
    assert fills(result)[-1] == (4, 1, "sell", Decimal("6.9"), 1, "stop")
    assert [(Decimal(row["held"]), row["pending_exit"], row["resting"]) for row in result["levels"]] == [
        (3, "stop", None),
        (0, None, None),
    ]


def test_book_mode_a_pending_pack_exit_becomes_a_stop_when_a_bar_reaches_the_stop():
    plan = pack("depth_constrained")
    plan["exit"] = ["sma2", "<", 10.5]
    tape = booked()
    tape["frames"][3]["book"]["asks"] = [["10", "4"]]  # Level 1 buys 4 at 10. Its stop is 7.
    tape["frames"][4]["close"] = "9.9"  # Bar 4 stays above the stop and closes on the pack exit.
    tape["frames"][5].update(open="9.9", high="10", low="9.4", close="9.6")
    tape["frames"][5]["book"].update(bids=[["9.5", "1"]], asks=[["9.7", "10"]])
    tape["frames"][6].update(open="9.6", high="9.8", low="6.5", close="9")
    tape["frames"][6]["book"].update(bids=[["8.9", "10"]], asks=[["9.1", "10"]])
    result = simulate(plan, tape)
    assert fills(result) == [
        (3, 1, "buy", 10, 4, "limit"),
        (5, 1, "sell", Decimal("9.5"), 1, "signal_exit"),
        (6, 1, "sell", 7, 3, "stop"),  # Not 8.9: bar 6 fell through the stop before its bids closed.
    ]
    assert "a pending pack exit becomes a stop if the stop triggers" in result["model"]["assumptions"]


@pytest.mark.parametrize(
    ("bids", "sold"),
    [
        ([[["12", "2"]], [["12", "2"]], []], "2"),  # The same displayed size is spent already.
        ([[["12", "2"]], [["12", "3"]], []], "3"),  # Only the increase is new size.
        ([[["12", "1"]], [["11", "5"]], [["12", "1"]]], "2"),  # A price gone inside the shown range resets.
        ([[["12", "1"]], [["12.5", "0.5"]], [["12", "1"]]], "1.5"),  # One beyond the deepest row stays spent.
    ],
)
def test_book_depth_taken_in_one_frame_stays_spent_in_later_frames(bids, sold):
    tape = booked()
    tape["frames"][3]["book"]["asks"] = [["10", "4"]]  # Level 1 buys 4 at 10 and rests its sale at 12.
    for frame, rows in zip(tape["frames"][4:], bids, strict=True):
        frame["book"]["bids"] = rows
    result = simulate(pack("depth_constrained"), tape)
    assert sum(Decimal(f["qty"]) for f in result["fills"] if f["side"] == "sell") == Decimal(sold)


def test_a_closed_round_trip_books_realized_pnl_equal_to_its_cash_change():
    tape = booked()
    tape["fee_bps"] = 13
    tape["frames"][3]["book"]["asks"] = [["9.7", "1"], ["9.9", "2"], ["10", "0.33333333"]]
    tape["frames"][5]["book"].update(bids=[["12.3", "0.7"], ["12.1", "1.1"]], asks=[["12.4", "1"]])
    tape["frames"][6]["book"].update(bids=[["12.05", "5"]], asks=[["12.4", "1"]])
    result = simulate(pack("depth_constrained"), tape)
    assert [Decimal(row["held"]) for row in result["levels"]] == [0, 0]
    with localcontext() as context:
        context.prec = 200
        assert sum(Decimal(row["realized"]) for row in result["levels"]) == Decimal(result["cash"]) - 400


def test_every_book_is_checked_before_any_bar_is_replayed(monkeypatch):
    from krellbot.execution import grid

    def replayed(*_args):
        raise AssertionError("signals were computed before every book was checked")

    monkeypatch.setattr(grid.evaluate, "run_series", replayed)
    tape = booked()
    tape["frames"][-1]["book"]["asks"] = [["13", "1"], ["12.9", "1"]]
    with pytest.raises(ValueError, match="unordered book"):
        simulate(pack("depth_constrained"), tape)


def test_recorded_books_over_the_row_bound_are_refused(monkeypatch):
    from krellbot.execution import grid

    tape = booked()
    for frame in tape["frames"]:
        frame["book"].update(asks=[["13", "1"]], bids=[["9", "1"]])
    monkeypatch.setattr(grid, "MAX_BOOK_ROWS", 14)  # Seven frames with two rows each fit exactly.
    assert simulate(pack("depth_constrained"), tape)["fills"] == []
    monkeypatch.setattr(grid, "MAX_BOOK_ROWS", 13)
    with pytest.raises(ValueError, match="book rows"):
        simulate(pack("depth_constrained"), tape)


def test_a_replay_over_the_fill_bound_is_refused(monkeypatch):
    from krellbot.execution import grid

    monkeypatch.setattr(grid, "MAX_FILLS", 5)  # The known crossings make exactly five fills.
    assert len(simulate(pack(), recording())["fills"]) == 5
    monkeypatch.setattr(grid, "MAX_FILLS", 4)
    with pytest.raises(ValueError, match="fills"):
        simulate(pack(), recording())


def test_a_grid_plan_stays_inspection_only_wherever_it_could_arm_or_backtest(tmp_path, capsys):
    from krellbot.application.strategy import DraftNotRunnable, StrategyDraftService
    from krellbot.pack import evaluate
    from krellbot.pack.formats import PLAN_ARM_REFUSAL
    from krellbot.pack.lint import check
    from krellbot.pack.spot_plan import recurring_plan
    from krellbot.run import arm_terms_from_pack

    grid = pack()
    assert not recurring_plan(grid)
    # Arming, backtests and research all run this check.
    assert check(grid) == [{"field": "execution", "message": PLAN_ARM_REFUSAL}]
    assert arm_terms_from_pack(grid, venue="kraken", mode="paper") == 2
    with pytest.raises(ValueError):
        evaluate.run(grid, [])
    drafts = StrategyDraftService(tmp_path)
    saved = drafts.validate(drafts.create(grid)["revision_id"])
    assert (saved["state"], saved["runnable"]) == ("validated", False)
    with pytest.raises(DraftNotRunnable):
        drafts.pack_for_arm(saved["revision_id"])
    capsys.readouterr()
    cli._print_dsl_pack(grid)
    assert "Inspection only. Cannot arm or backtest." in capsys.readouterr().out


def test_a_validator_from_before_the_grid_field_refuses_a_grid_plan():
    from importlib import resources

    from jsonschema import Draft202012Validator

    schema = json.loads(resources.files("krellbot.pack").joinpath("schema-execution-v1.1.json").read_text())
    del schema["properties"]["grid"]
    errors = list(Draft202012Validator(schema).iter_errors(pack()["execution"]))
    assert [error.validator for error in errors] == ["additionalProperties"]
