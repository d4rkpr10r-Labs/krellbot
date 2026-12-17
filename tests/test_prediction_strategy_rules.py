"""Pack rules use only historical observations and the tradable side of a fresh book."""

from decimal import Decimal, localcontext

import pytest

from krellbot.application.prediction_runs import PredictionRuns
from krellbot.pack.event_contract import check_event, pack_from_run
from krellbot.predictions.edge import decide
from krellbot.predictions.fees import FeeSchedule
from tests.test_event_paper_ledger import NOW, book, market
from tests.test_prediction_run_recovery import Clock, PublicData


def strategy(**kwargs):
    return pack_from_run(
        {
            "run_id": "forecast",
            "provider": "kalshi",
            "market_id": "BINARY-A",
            "capital": "10",
            "quantity": "100",
            "minimum_edge": "0.02",
            "probability_yes": "0.8",
            "source": "Synthetic forecast",
            "as_of_ms": NOW,
            "expires_at_ms": NOW + 1_000_000,
            **kwargs,
        }
    )


@pytest.mark.parametrize(
    "key, value",
    [
        ("entry", {"kind": "threshold", "leg": "yes", "max_price": "0.30", "live": True}),
        ("entry", {"kind": "threshold", "leg": "maybe", "max_price": "0.3"}),
        ("entry", {"kind": "threshold", "leg": "no", "max_price": "0"}),
        ("entry", {"kind": "closing_window", "minutes": 0}),
        ("entry", {"kind": "closing_window", "minutes": 1.0}),
        ("entry", {"kind": "mean_reversion", "lookback": 51, "drop": "0.01", "leg": "yes"}),
        ("entry", {"kind": "mean_reversion", "lookback": 5, "drop": "0.01\n", "leg": "yes"}),
        ("sizing", {"kind": "kelly", "fraction": "1.000001"}),
        ("sizing", {"kind": "percent", "percent": "100.1"}),
        ("sizing", {"kind": "percent", "percent": "10", "fraction": "0.5"}),
        ("stop_loss", "0.7"),
        ("take_profit", "1"),
        ("daily_loss", "0"),
        ("category_capital", "1000001"),
    ],
)
def test_invalid_or_ambiguous_rule_is_rejected(key, value):
    pack = strategy()
    pack["risk"]["take_profit"] = "0.7"
    target = pack if key == "entry" else pack["risk"]
    target[key] = value
    assert check_event(pack)


def choice(pack, multiplier="0"):
    return decide(
        pack,
        market(),
        book(bids=[("0.35", "100")], asks=[("0.4", "100")]),
        FeeSchedule("quadratic", Decimal(multiplier)),
        NOW,
        book_observed_ms=NOW,
        available=Decimal(10),
    )


def test_threshold_filters_to_its_own_executable_ask_and_preserves_after_fee_edge():
    pack = strategy(probability_yes="0.10")
    pack["entry"] = {"kind": "threshold", "leg": "no", "max_price": "0.64"}
    assert choice(pack)["reason"] == "ask_above_threshold"
    pack["entry"]["max_price"] = "0.65"
    assert choice(pack)["intent"] == "buy_no"
    pack["entry"]["leg"] = "yes"
    assert choice(pack)["status"] == "no_trade"  # The NO side would qualify.


def test_percent_and_fractional_kelly_are_downsized_for_estimated_fees():
    pack = strategy()
    pack["risk"]["sizing"] = {"kind": "percent", "percent": "10"}
    assert Decimal(choice(pack)["spend_limit"]) == 1
    assert Decimal(choice(pack, "1")["quantity"]) < Decimal(choice(pack)["quantity"])
    pack["risk"]["sizing"] = {"kind": "kelly", "fraction": "0.25"}
    with localcontext() as ctx:
        ctx.prec = 3
        free = choice(pack)
        fee = choice(pack, "1")
    # For c = 0.40 and q = 0.8, a quarter Kelly stake is one sixth of 10.
    assert Decimal(free["spend_limit"]) == Decimal("1.666666666666")
    assert Decimal(fee["estimated_cost"]) <= Decimal(fee["spend_limit"]) < Decimal(free["spend_limit"])
    pack["forecast"]["probability_yes"] = "0.41"
    assert choice(pack, "1")["status"] == "no_trade"


def test_closing_window_and_mean_reversion_wait_for_prior_unique_asks_across_restart(tmp_path):
    pack = strategy()
    pack["entry"] = {"kind": "closing_window", "minutes": 16}
    assert choice(pack)["reason"] == "outside_closing_window"
    pack["entry"]["minutes"] = 17
    assert choice(pack)["status"] == "trade"

    pack["entry"] = {"kind": "mean_reversion", "leg": "yes", "lookback": 2, "drop": "0.03"}
    clock = Clock()
    client = PublicData(clock)
    client.frozen = True

    def service():
        return PredictionRuns(tmp_path, {"kalshi": client}, clock_ms=clock)

    def check(request_id):
        return service().command("tick", {"run_id": "forecast", "request_id": request_id})

    service().command("arm", {"pack": pack})
    client.price = "0.50"
    assert check("first")["last_decision"]["reason"] == "collecting_prior_asks"
    duplicate = check("duplicate")
    assert duplicate["last_decision"]["reason"] == "awaiting_newer_ask"
    assert len(duplicate["ask_history"]) == 1
    client.price = "0.46"
    clock.ms += 5
    assert check("second")["last_decision"]["reason"] == "collecting_prior_asks"
    # A 3-cent fall vs. the two *previous* asks qualifies at equality.
    client.price = "0.45"
    clock.ms += 5
    third = check("third")
    assert third["last_decision"]["status"] == "waiting"
    assert len(third["ask_history"]) == 2
    clock.ms += 5
    assert check("later")["last_decision"]["status"] == "filled"
