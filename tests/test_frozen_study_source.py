"""Skipping execution cannot loosen the identity and resolution requirements of a frozen study."""

from copy import deepcopy

import pytest

from krellbot.application import joint_paper, study_transfer
from krellbot.application.cross_market_study import study
from tests.test_cross_market_study import case
from tests.test_joint_pack import example


@pytest.mark.parametrize("bad", ["missing_source", "unknown_source", "extra_key", "changed_series"])
def test_v3_skipped_execution_still_requires_the_recording_envelope_and_identity(tmp_path, bad):
    pack, data = example()
    tape = data["recording"]
    tape["observations"][1]["book"] = None
    assert joint_paper.replay(tmp_path, pack, data)["paper"]["skip"] == "missing_later_depth"
    if bad == "missing_source":
        del tape["source"]
    elif bad == "unknown_source":
        tape["source"] = "Other public data"
    elif bad == "extra_key":
        tape["unverified"] = True
    else:
        tape["observations"][1]["market"]["series_ticker"] = "UNRELATED"
    with pytest.raises(ValueError):
        joint_paper.replay(tmp_path, pack, data)
    assert not (tmp_path / "ops.sqlite").exists()


def _repeated():
    item = case()
    rows = item["recording"]["observations"]
    duplicate = deepcopy(rows[-1])
    duplicate["captured_at_ms"] += 100
    duplicate["market"]["observed_at_ms"] += 100
    duplicate["market"]["settlement_value"] = "1"
    rows.append(duplicate)
    return item


@pytest.mark.parametrize("position", [-2, -1])
def test_a_consistent_label_cannot_overrule_a_disputed_payout(tmp_path, position):
    item = _repeated()
    item["recording"]["observations"][position]["market"]["settlement_value"] = "0"
    with pytest.raises(ValueError):
        study(tmp_path, [item])
    with pytest.raises(ValueError):
        study_transfer.export(tmp_path, [item])


def test_repeated_equivalent_final_observations_preserve_one_settlement(tmp_path):
    item = _repeated()
    row = study(tmp_path, [item])["decisions"][0]
    assert row["target_yes"] == "1"
    path = row["executions"]["spot"]["sequence"]
    assert [event["status"] for event in path] == ["waiting", "filled", "settled"]
    assert path[-1]["payout"] == "2"
    original = study_transfer.export(tmp_path, [item])
    assert study_transfer.verify(tmp_path / "other", original, [item])["status"] == "verified"
    item["recording"]["observations"][-2]["market"]["settlement_value"] = "0"
    for result in (
        study_transfer.verify(tmp_path / "other", original, [item]),
        study_transfer.rerun(tmp_path / "other", original, [item], 0),
    ):
        assert (result["status"], result["reason"]) == ("mismatch", "input")


@pytest.mark.parametrize("later", [{"settlement_value": "0"}, {"rules_primary": "Alternate rules."}])
def test_an_invalid_final_clock_cannot_hide_a_later_dispute(tmp_path, later):
    item = _repeated()
    rows = item["recording"]["observations"]
    rows[-2]["market"]["settled_ts_ms"] = item["decision_ms"]
    rows[-1]["market"].update(later)
    with pytest.raises(ValueError):
        study(tmp_path, [item])


def test_a_second_clock_cannot_lift_an_earlier_timing_dispute(tmp_path):
    item = _repeated()
    item["recording"]["observations"][-2]["market"]["settled_ts_ms"] = item["decision_ms"]
    row = study(tmp_path, [item])["decisions"][0]
    assert row["target_yes"] is None and row["effect"] == "unknown"
    assert all(step["status"] != "settled" for step in row["executions"]["spot"]["sequence"])
