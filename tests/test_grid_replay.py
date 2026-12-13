"""Known crossings with real pack validation and no paper wallet mutations."""

import json
from decimal import Decimal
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


def simulate(plan, tape):
    from krellbot.execution.grid import replay_grid

    return replay_grid(plan, tape)


def test_known_crossings_touch_is_not_a_fill_round_trip_and_replenish(tmp_path, capsys):
    assert check_document(pack()) == []
    result = simulate(pack(), recording())
    assert result["model"]["size"] == "unknown"
    assert [(f["bar"], f["level"], f["side"]) for f in result["fills"]] == [
        (3, 1, "buy"),
        (4, 2, "buy"),
        (5, 1, "sell"),
        (5, 2, "sell"),
        (6, 1, "buy"),
    ]
    assert [Decimal(row["realized"]) for row in result["levels"]] == [8, 10]
    assert [Decimal(row["held"]) for row in result["levels"]] == [4, 0]
    assert Decimal(result["cash"]) == 378
    assert simulate(pack(), recording()) == result
    files = [tmp_path / name for name in ("grid.json", "recording.json")]
    for path, item in zip(files, [pack(), recording()], strict=True):
        path.write_text(json.dumps(item))
    assert cli.main(["krellbot", "grid", *map(str, files)]) == 0
    output = capsys.readouterr().out
    assert json.loads(output) == result
    assert str(tmp_path) not in output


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
    tape = recording()
    for frame in tape["frames"]:
        frame["book"] = {"observed_at_ms": frame["ts_ms"] + 3600000, "asks": [], "bids": []}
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


def test_integer_json_numbers_with_decimal_points_still_have_exact_allocation():
    grid = pack()
    grid["risk"]["max_account_pct"] = 20.0
    grid["execution"]["entries"][0]["weight_bps"] = 5000.0
    assert check_document(grid) == []
    assert simulate(grid, recording())["levels"] == simulate(pack(), recording())["levels"]


def test_expanded_risk_controls_cannot_silently_drop_out_of_grid_replay():
    grid = pack()
    grid["risk"]["protections"] = {"cooldown_bars": 3}
    assert any(error["field"] == "execution.grid" for error in check_document(grid))
