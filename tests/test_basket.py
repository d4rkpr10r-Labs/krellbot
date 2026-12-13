"""One fee-aware wallet funds a multi-asset paper replay."""

import json
from decimal import Decimal

import pytest

from krellbot import cli
from krellbot.pack.lint import check_document
from tests.test_grid_replay import pack as base


def basket():
    return {
        **base(),
        "id": "mode-rebalance",
        "markets": [{"venue": "kraken", "pair": "BTCUSD"}, {"venue": "kraken", "pair": "ETHUSD"}],
        "mode": {
            "kind": "rebalance",
            "threshold_pct": 0.05,
            "targets": [
                {"symbol": "BTC", "weight_pct": 50},
                {"symbol": "ETH", "weight_pct": 30},
                {"symbol": "USD", "weight_pct": 20},
            ],
        },
        "risk": {"max_account_pct": 80, "stop": {"type": "pct", "pct": 20}},
        "execution": {
            "entries": [{"order_type": "market", "time_in_force": "ioc", "weight_bps": 10000}],
            "basket": {"signal_pair": "BTCUSD", "model": "next_open"},
        },
    }


def recording():
    def bars(prices):
        return [
            {"ts_ms": i * 3600000, **{field: str(n) for field in ("open", "high", "low", "close")}, "volume": "1000"}
            for i, n in enumerate(prices)
        ]

    return {
        "venue": "kraken",
        "timeframe": "1h",
        "cash": "1000",
        "fee_bps": 40,
        "series": {"BTCUSD": bars([10, 10, 10, 10, 20]), "ETHUSD": bars([5] * 5)},
    }


def run(pack, tape):
    from krellbot.application.basket import replay_basket

    return replay_basket(pack, tape)


def test_drift_reallocates_sale_proceeds_and_meets_tolerance_with_fees(tmp_path, capsys):
    assert check_document(basket()) == []
    result = run(basket(), recording())
    assert result["mode"] == "paper_replay" and result["model"]["size"] == "unknown"
    fills = result["fills"]
    assert [(f["bar"], f["symbol"], f["side"]) for f in fills] == [
        (2, "BTC", "buy"),
        (2, "ETH", "buy"),
        (4, "BTC", "sell"),
        (4, "ETH", "buy"),
    ]
    assert result["decisions"][2]["reason"] == "within_band"
    cash = Decimal(1000)
    for fill in fills:
        amount = Decimal(fill["qty"]) * Decimal(fill["price"])
        fee = Decimal(fill["fee"])
        cash += (amount if fill["side"] == "sell" else -amount) - fee
        assert cash == Decimal(fill["cash"]) and cash >= 0 and fee > 0
    assert Decimal(result["cash"]) == cash
    assert result["within_tolerance"]
    for row in result["weights"]:
        assert abs(Decimal(row["weight_pct"]) - Decimal(row["target_pct"])) <= Decimal("0.05")
    paths = [tmp_path / name for name in ("basket.json", "bars.json")]
    for path, doc in zip(paths, [basket(), recording()], strict=True):
        path.write_text(json.dumps(doc))
    assert cli.main(["krellbot", "basket", *map(str, paths)]) == 0
    assert json.loads(capsys.readouterr().out) == result


def test_freeze_holds_additions_but_allows_reductions_and_stops():
    tape = recording()
    tape["frozen_ms"] = [4 * 3600000]
    result = run(basket(), tape)
    assert [fill["side"] for fill in result["fills"] if fill["bar"] == 4] == ["sell"]
    assert not result["within_tolerance"] and result["decisions"][-1]["reason"] == "frozen"
    tape["series"]["ETHUSD"][-1]["low"] = "3"
    result = run(basket(), tape)
    assert result["fills"][-1]["reason"] == "stop" and result["fills"][-1]["symbol"] == "ETH"
    assert all(fill["side"] != "buy" for fill in result["fills"] if fill["bar"] == 4)


@pytest.mark.parametrize(
    "issue", ["mixed_currency", "mixed_venue", "duplicate", "bad_cap", "date_gap", "misaligned", "risk"]
)
def test_rejects_mixed_asset_pools_unsupported_controls_and_incomplete_recordings(issue):
    pack, tape = basket(), recording()
    if issue == "mixed_currency":
        pack["markets"][1]["pair"] = "ETHUSDT"
        tape["series"]["ETHUSDT"] = tape["series"].pop("ETHUSD")
    if issue == "mixed_venue":
        pack["markets"][1]["venue"] = "coinbase"
    if issue == "duplicate":
        pack["mode"]["targets"][1]["symbol"] = "BTC"
    if issue == "bad_cap":
        pack["risk"]["max_account_pct"] = 79
    if issue == "date_gap":
        tape["series"]["BTCUSD"].pop()
    if issue == "misaligned":
        for row in tape["series"]["ETHUSD"]:
            row["ts_ms"] += 1
    if issue == "risk":
        pack["risk"]["protections"] = {"cooldown_bars": 1}
    with pytest.raises(ValueError):
        run(pack, tape)


def test_no_cash_target_still_funds_every_leg_without_a_negative_wallet():
    pack = basket()
    pack["risk"]["max_account_pct"] = 100
    pack["mode"]["targets"] = [{"symbol": "BTC", "weight_pct": 70}, {"symbol": "ETH", "weight_pct": 30}]
    result = run(pack, recording())
    assert result["within_tolerance"]
    assert Decimal(0) <= Decimal(result["cash"]) < Decimal("0.000001")


def test_editor_validation_refuses_ambiguous_targets_and_mixed_venues():
    pack = basket()
    pack["mode"]["targets"][1]["symbol"] = "BTC"
    assert any(row["field"] == "mode.targets" for row in check_document(pack))
    pack = basket()
    pack["markets"][1]["venue"] = "coinbase"
    assert any(row["field"] == "markets" for row in check_document(pack))


def test_full_freeze_refuses_initial_purchases_and_keeps_the_wallet_in_cash():
    tape = recording()
    tape["frozen_ms"] = [index * 3600000 for index in range(5)]
    result = run(basket(), tape)
    assert not result["fills"] and Decimal(result["cash"]) == 1000
    assert result["within_tolerance"] is False
