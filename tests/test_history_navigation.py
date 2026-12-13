"""Repeated navigation is a distinct workload from NS20 cold/warm submission."""

import json
from copy import deepcopy

import pytest

from bench.navigation import report
from bench.runner import ROOT


def samples():
    control = json.loads((ROOT / "bench/smoke.json").read_bytes())
    records = [
        {
            "index": i,
            "bar_ts": str(1_700_000_000_000 + 3600000 * i),
            "detail_ms": n + 1,
            "mounted": 36,
            "close": "65.726",
            "expected": "65.726",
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
    with pytest.raises(ValueError):
        report(control, records[:-1])
    control["runs"][1]["fills_sha256"] = "0" * 64
    with pytest.raises(ValueError):
        report(control, records)
