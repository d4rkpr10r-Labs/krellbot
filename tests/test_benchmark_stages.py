"""Benchmark phase durations form a measured partition of the same UI submission."""

import math

import pytest

from bench.stages import partition


def sample():
    return (
        {
            "submit": 1000,
            "running": 1010,
            "loaded": 1080,
            "computed": 1700,
            "stored": 1780,
            "render": 1810,
            "serialized": 1850,
        },
        {"click": 10, "received": 900, "parsed": 935, "visible": 970},
    )


def test_stages_sum_to_measured_browser_elapsed_with_separate_dispatch_cost():
    server, browser = sample()
    result = partition(server, browser)
    assert result["first_summary_ms"] == 960
    assert result["stages_ms"] == {
        "queue": 10,
        "load": 70,
        "compute": 620,
        "store": 80,
        "serialization": 40,
        "poll": 30,
        "dispatch_and_transfer": 40,
        "parse": 35,
        "summary_render": 35,
    }
    assert abs(sum(result["stages_ms"].values()) - result["first_summary_ms"]) < 0.01


@pytest.mark.parametrize("key,value", [("parsed", 899), ("visible", 935 - 1), ("received", math.nan), ("click", 70)])
def test_unordered_or_overlapping_boundaries_cannot_pass(key, value):
    server, browser = sample()
    browser[key] = value
    with pytest.raises(ValueError):
        partition(server, browser)


def test_missing_worker_event_is_not_a_zero():
    server, browser = sample()
    del server["loaded"]
    with pytest.raises(ValueError):
        partition(server, browser)


def test_real_workstation_pair_reconciles_and_preserves_simulation_evidence():
    import json

    from bench.runner import ROOT, digest, matching_evidence, summary

    staged = json.loads((ROOT / "bench/stages-smoke.json").read_text())
    control = json.loads((ROOT / "bench/smoke.json").read_text())
    assert staged["workload"] == control["workload"]
    assert digest(staged["machine"]) == staged["machine_sha256"] == control["machine_sha256"]
    assert staged["summary"] == summary(staged["runs"])
    matching_evidence(staged["runs"] + control["runs"])
    assert len(staged["runs"]) == 2
    for record in staged["runs"]:
        durations = record["stages_ms"]
        assert set(durations) == set(partition(*sample())["stages_ms"])
        assert all(value >= 0 for value in durations.values())
        assert abs(sum(durations.values()) - record["first_summary_ms"]) <= 0.01
        assert 0 < record["first_summary_ms"] <= record["run_ms"]
