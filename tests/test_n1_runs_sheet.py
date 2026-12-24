"""Exercise the three paper scenarios from the December Runs sheet."""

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


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_frozen_entry_prevented(workstation, tmp_path, provider):
    outcome = probe_frozen_entry(workstation, tmp_path, provider)
    assert outcome["frozen"]
    assert outcome["arm_status"] == 409
    assert outcome["arm_response"]["error"]["code"] == "kill_switch_engaged"
    assert not outcome["armed"]
    assert outcome["fills"] == []
    assert outcome["cash"] is None and outcome["intent"] is None
