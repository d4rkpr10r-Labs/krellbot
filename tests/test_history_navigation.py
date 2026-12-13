"""Repeated navigation is a distinct workload from NS20 cold/warm submission."""

import json
from copy import deepcopy

import pytest

from bench.navigation import report
from bench.runner import ROOT


def samples():
    control = json.loads((ROOT / "bench/smoke.json").read_bytes())
    csv_closes = (
        "117.2058",
        "165.298",
        "186.7836",
        "183.5194",
        "175.3748",
        "166.7966",
        "111.1177",
        "77.2823",
        "74.2779",
        "65.3524",
        "73.291",
        "67.1928",
        "67.0473",
        "77.0632",
        "107.8796",
        "68.0871",
        "78.6597",
        "96.3284",
        "107.1187",
        "91.0705",
        "69.8421",
        "54.5548",
        "51.7232",
        "51.8346",
        "61.4404",
        "81.7108",
        "58.8403",
        "100.1879",
        "51.6845",
        "65.5748",
    )
    records = [
        {
            "index": i,
            "bar_ts": str(1_700_000_000_000 + 3600000 * i),
            "detail_ms": n + 1,
            "mounted": 36,
            "close": csv_closes[n],
            "expected": csv_closes[n],
        }
        for n, i in enumerate(range(1000, 100000, 3300))
    ]
    return control, records


def test_history_p95_carries_every_proof_and_rejects_mistargeted_clicks():
    control, records = samples()
    result = report(control, records)
    assert result["workload"] != control["workload"]
    assert result["p95_detail_ms"] == 29
    for row in result["runs"]:
        assert row["machine_sha256"] == control["machine_sha256"]
        for key in ("ordered_event_sha256", "final_ledger_sha256", "fills_sha256", "receipt_sha256"):
            assert row[key] == control["runs"][1][key]
    for key, value in (("bar_ts", "0"), ("index", 3), ("mounted", 500), ("close", "old"), ("detail_ms", -1)):
        bad = deepcopy(records)
        bad[1][key] = value
        with pytest.raises(ValueError):
            report(control, bad)
    bad = deepcopy(records)
    bad[0]["close"] = bad[0]["expected"] = "999"
    with pytest.raises(ValueError):
        report(control, bad)
    with pytest.raises(ValueError):
        report(control, records[:-1])
    control["runs"][1]["fills_sha256"] = "0" * 64
    with pytest.raises(ValueError):
        report(control, records)


def test_measured_history_navigation_is_complete_and_within_target():
    from bench.navigation import EVIDENCE

    measured = json.loads((ROOT / "bench/navigation.json").read_bytes())
    control = json.loads((ROOT / "bench/smoke.json").read_bytes())
    assert measured["machine_sha256"] == control["machine_sha256"]
    assert measured["machine"] == control["machine"]
    assert measured["source_workload"] == control["workload"]
    assert len(measured["revision"]) == 40
    control["revision"] = measured["revision"]
    readings = [
        {k: v for k, v in row.items() if k not in EVIDENCE and k != "machine_sha256"} for row in measured["runs"]
    ]
    assert measured == report(control, readings)
    assert measured["p95_detail_ms"] < 250
