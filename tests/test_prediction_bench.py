"""Mocked market data, real replay and persisted 10-market rotation."""

import json
from copy import deepcopy

import pytest

from bench.prediction import FIXTURES, document, observe_loop, observe_replay, replay_inputs, validate


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_each_native_side_is_twenty_levels_for_all_hundred_frames(provider):
    recording, _ = replay_inputs(provider)
    assert len(recording["observations"]) == 100
    for index, frame in enumerate(recording["observations"]):
        for leg in ("yes", "no"):
            for side in ("asks", "bids"):
                assert len(frame["book"][leg + "_" + side]) == 20
        assert frame["captured_at_ms"] == recording["observations"][0]["captured_at_ms"] + index * 1000
    row = observe_replay(provider, clock=iter([1, 13]).__next__)
    assert row["elapsed_ns"] == 12
    assert row["events"] == 100 and row["filled"] == ("5" if provider == "polymarket" else "2")
    assert row["fees"] != "0"
    for key in ("workload_sha256", "ordered_event_sha256", "final_ledger_sha256"):
        assert len(row[key]) == 64


def test_all_ten_markets_have_persisted_evidence_without_network(monkeypatch):
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    monkeypatch.setattr("urllib.request.build_opener", lambda *a, **k: pytest.fail("unexpected network"))
    loop = observe_loop(clock=iter([0, 12]).__next__)
    assert loop["elapsed_ns"] == 12
    assert loop["markets"] == 10 and loop["passes"] == 90
    assert loop["request_count"] > loop["captures"] >= 60
    assert loop["age_count"] == 810 and loop["age_p95_ms"] < 30_000
    assert loop["shortfall"] == 0 and loop["gaps"] == 0
    assert loop["order_count"] == 10
    for key in ("workload_sha256", "ordered_event_sha256", "final_ledger_sha256"):
        assert len(loop[key]) == 64


def test_timing_without_full_workload_and_digests_is_rejected(monkeypatch):
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    result = document("fixture", clock=iter(range(6)).__next__)
    validate(result)
    for key in ("workload_sha256", "ordered_event_sha256", "final_ledger_sha256", "elapsed_ns"):
        broken = deepcopy(result)
        del broken["runs"][0][key]
        with pytest.raises(ValueError):
            validate(broken)
    broken = deepcopy(result)
    broken["runs"][0]["elapsed_ns"] = True
    with pytest.raises(ValueError):
        validate(broken)
    with pytest.raises(ValueError):
        validate(dict(result, runs=result["runs"][:2]))

    for key in ("ordered_event_sha256", "final_ledger_sha256", "workload_sha256"):
        altered = deepcopy(result)
        altered["runs"][2][key] = "0" * 64
        with pytest.raises(ValueError):
            validate(altered)


def test_measured_prediction_report_matches_published_workloads():
    measured = json.loads((FIXTURES / "report.json").read_bytes())
    validate(measured)
    assert len(measured["revision"]) == 40
