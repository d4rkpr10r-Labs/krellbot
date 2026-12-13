"""Observed mark prices and carrying costs, no principal credit for a short sale."""

import json
from decimal import Decimal

import pytest

from krellbot import cli
from krellbot.pack.lint import check_document
from tests.test_grid_replay import pack as base_pack

HOUR = 3600000


def pack(side="short", product="linear_perpetual"):
    return {
        **base_pack(),
        "markets": [{"venue": "binance", "pair": "BTCUSDT"}],
        "risk": {"max_account_pct": 50, "stop": {"type": "pct", "pct": 50}},
        "execution": {
            "entries": [{"order_type": "market", "time_in_force": "ioc", "weight_bps": 10000}],
            "margin": {"side": side, "product": product, "leverage": 4, "collateral": "isolated"},
        },
    }


def tape(product="linear_perpetual"):
    def bars():
        return [
            {"ts_ms": i * HOUR, "open": "100", "close": "100", "low": "100", "high": "100", "volume": "1"}
            for i in range(5)
        ]

    return {
        "venue": "binance",
        "pair": "BTCUSDT",
        "cash": "1000",
        "timeframe": "1h",
        "fee_bps": 0,
        "frames": bars(),
        "marks": bars(),
        "instrument": {
            "venue": "binance",
            "pair": "BTCUSDT",
            "product": product,
            "quote": "USDT",
            "lot": "0.001",
            "max_leverage": 10,
            "maintenance_bps": 500,
            "liquidation_fee_bps": 25,
            "rate_period_bars": 1,
            "first_rate_ms": 0,
            "source": "public_recording",
        },
        "rates": [{"ts_ms": i * HOUR, "rate": "0.001"} for i in range(5)],
    }


def replay(document, recording):
    from krellbot.application.margin_replay import replay_margin

    return replay_margin(document, recording)


@pytest.mark.parametrize("side,carry,units", [("short", 4, -20), ("long", -4, 20)])
def test_funding_sign_and_isolated_margin(side, carry, units):
    result = replay(pack(side), tape())
    assert result["model"]["id"] == "isolated_mark"
    assert result["mode"] == "paper_replay" and result["model"]["size"] == "unknown"
    assert Decimal(result["cash"]) == 500
    assert Decimal(result["signed_quantity"]) == units
    assert Decimal(result["carrying_cash"]) == carry
    assert Decimal(result["margin"]) == 500 + carry
    assert Decimal(result["equity"]) == 1000 + carry
    assert [f["bar"] for f in result["funding"]] == [3, 4]
    assert result["decisions"][2]["liquidation_price"] is not None


@pytest.mark.parametrize("side,extreme,price", [("short", "high", "130"), ("long", "low", "70")])
def test_liquidation_uses_mark_even_when_the_trade_candle_is_unchanged(side, extreme, price):
    recorded = tape()
    recorded["marks"][3][extreme] = price
    result = replay(pack(side), recorded)
    assert result["liquidated"]
    assert result["fills"][-1]["reason"] == "liquidation"
    assert Decimal(result["fills"][-1]["fee"]) > 0
    assert Decimal(result["equity"]) == 500
    assert Decimal(result["uncovered"]) > 0
    assert Decimal(result["signed_quantity"]) == 0
    assert len(result["fills"]) == 2 and len(result["funding"]) == 1


def test_borrow_cost_is_charged_and_short_cover_returns_the_remainder(tmp_path, capsys):
    recording = tape("spot_margin_short")
    strategy = pack(product="spot_margin_short")
    strategy["risk"]["stop"]["pct"] = 5
    recording["marks"][-1]["high"] = "106"
    result = replay(strategy, recording)
    assert Decimal(result["carrying_cash"]) == -4
    assert result["fills"][-1]["reason"] == "stop"
    assert result["fills"][-1]["side"] == "buy"
    assert Decimal(result["cash"]) == 896
    assert Decimal(result["margin"]) == 0
    paths = [tmp_path / "pack.json", tmp_path / "recording.json"]
    for path, item in zip(paths, [strategy, recording], strict=True):
        path.write_text(json.dumps(item))
    assert cli.main(["krellbot", "margin", *map(str, paths)]) == 0
    assert json.loads(capsys.readouterr().out) == result


def test_frozen_frame_blocks_new_exposure_and_allows_liquidation():
    recorded = tape()
    recorded["frozen_ms"] = [2 * HOUR, 3 * HOUR, 4 * HOUR]
    assert not replay(pack(), recorded)["fills"]
    recorded["frozen_ms"] = [3 * HOUR, 4 * HOUR]
    recorded["marks"][3]["high"] = "130"
    assert replay(pack(), recorded)["liquidated"]


@pytest.mark.parametrize(
    "bad",
    ["missing_rate", "missing_mark", "wrong_pair", "leverage", "lot", "long_borrow", "duplicate", "missing_economics"],
)
def test_refuses_missing_or_inconsistent_public_economics(bad):
    strategy = pack()
    data = tape()
    if bad == "missing_rate":
        data["rates"].pop()
    if bad == "missing_mark":
        data["marks"].pop()
    if bad == "wrong_pair":
        data["instrument"]["pair"] = "ETHUSDT"
    if bad == "leverage":
        strategy["execution"]["margin"]["leverage"] = 11
    if bad == "lot":
        data["instrument"]["lot"] = "0"
    if bad == "long_borrow":
        strategy = pack("long", "spot_margin_short")
        assert check_document(strategy)
    if bad == "duplicate":
        data["rates"].append(data["rates"][-1])
    if bad == "missing_economics":
        del data["instrument"]["maintenance_bps"]
    with pytest.raises(ValueError):
        replay(strategy, data)


def test_stop_gap_covers_at_worse_open_before_extremes():
    strategy, data = pack(), tape()
    strategy["risk"]["stop"]["pct"] = 5
    data["marks"][4].update(open="107", high="130")
    result = replay(strategy, data)
    assert Decimal(result["fills"][-1]["price"]) == 107
    assert not result["liquidated"]


def test_negative_funding_and_entry_fee_do_not_spend_beyond_budget():
    strategy, data = pack(), tape()
    strategy["execution"]["margin"]["leverage"] = 3
    data["fee_bps"] = 10
    for row in data["rates"]:
        row["rate"] = "-0.001"
    result = replay(strategy, data)
    qty = -Decimal(result["signed_quantity"])
    assert qty > 0
    assert Decimal(result["cash"]) >= 500
    assert Decimal(result["carrying_cash"]) == -qty * Decimal("0.2")
    assert Decimal(result["equity"]) == 1000 - qty * Decimal("0.3")


def test_margin_draft_can_never_arm(tmp_path):
    from krellbot.application.strategy import DraftNotRunnable, StrategyDraftService

    store = StrategyDraftService(tmp_path)
    revision = store.create(pack())["revision_id"]
    assert not store.validate(revision)["runnable"]
    with pytest.raises(DraftNotRunnable):
        store.pack_for_arm(revision)
