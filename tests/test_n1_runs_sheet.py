"""Exercise the three paper scenarios from the December Runs sheet."""

from decimal import Decimal

import pytest

from tests import test_paper_vs_replay_attribution as spot
from tests import test_prediction_market_workflow as workflow
from tests.fakes.runs_sheet import probe_frozen_entry

workstation = workflow.workstation


def test_eth_first_difference_is_the_raised_stop(home):
    spot._eth_engine_run(home)
    spot._store_dataset(home, spot.J10_ROWS)
    result = spot._compare(home)
    assert len(result["bars"]) == 24
    assert result["counts"]["match"] == 23
    differences = [(i, b["reason_code"]) for i, b in enumerate(result["bars"]) if b["class"] != "match"]
    assert differences == [(10, "positions_differ")]
    bar = result["bars"][10]
    assert (bar["paper"]["position"], bar["replay"]["position"]) == ("flat", "long")
    assert bar["paper"]["stops"][0]["trigger"] == "3403.11"


@pytest.mark.parametrize(
    ("provider", "leg", "price", "cash"),
    [("kalshi", "yes", "0.50", "7.4125"), ("polymarket", "no", "0.40", "7.94")],
)
def test_frozen_entry_baseline(workstation, tmp_path, provider, leg, price, cash):
    outcome = probe_frozen_entry(workstation, tmp_path, provider)
    assert outcome["frozen"]
    assert outcome["armed"]
    (fill,) = outcome["fills"]
    assert outcome["intent"] == "buy_" + leg
    assert Decimal(fill["quantity"]) == 5
    assert Decimal(fill["price"]) == Decimal(price)
    assert Decimal(outcome["cash"]) == Decimal(cash)
