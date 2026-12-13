"""A faster synthetic workstation benchmark still needs equivalent evidence."""

from copy import deepcopy

import pytest

from bench.runner import digest, summary, verify


def samples(n=30):
    return [
        {
            "pair": i,
            "state": state,
            "run_ms": 1000 + i,
            "bottom_ms": 600,
            "middle_ms": 300,
            "detail_ms": 100 + i,
            "ordered_event_sha256": "1" * 64,
            "final_ledger_sha256": "2" * 64,
            "receipt_sha256": "3" * 64,
            "fills_sha256": "4" * 64,
        }
        for i in range(n)
        for state in ("cold", "warm")
    ]


def test_research_benchmark_pairs_and_quantiles():
    assert summary(samples())["cold"]["median_ms"] == 1014.5
    assert summary(samples())["warm"]["p95_detail_ms"] == 128
    with pytest.raises(ValueError):
        summary(samples()[:-1])


def test_research_benchmark_detects_changed_or_reordered_results():
    assert digest([1, 2]) != digest([2, 1])
    baseline = {
        "machine": {"arch": "A"},
        "machine_sha256": digest({"arch": "A"}),
        "workload": "case",
        "runs": samples(),
    }
    for field in ("ordered_event_sha256", "final_ledger_sha256", "receipt_sha256", "fills_sha256"):
        changed = deepcopy(baseline)
        changed["runs"][0][field] = "0" * 64
        with pytest.raises(ValueError, match=field):
            verify(changed, baseline)
    with pytest.raises(ValueError, match="workload"):
        verify(dict(baseline, workload="other"), baseline)
    with pytest.raises(ValueError, match="machine"):
        verify(dict(baseline, machine_sha256="b"), baseline)
    slow = deepcopy(baseline)
    for row in slow["runs"]:
        row["run_ms"] *= 2
    with pytest.raises(ValueError, match="regression"):
        verify(slow, baseline, smoke=True)


def test_full_research_gate_both_populations_scroll_and_detail():
    base = {"machine": {"arch": "A"}, "machine_sha256": digest({"arch": "A"}), "workload": "case", "runs": samples()}
    fast = deepcopy(base)
    for row in fast["runs"]:
        row["run_ms"] = int(row["run_ms"] * 0.75)
    verify(fast, base)
    for key, message in (
        ("run_ms", "25%"),
        ("bottom_ms", "regression"),
        ("middle_ms", "regression"),
        ("detail_ms", "250 ms"),
    ):
        bad = deepcopy(fast)
        for row in bad["runs"]:
            if row["state"] == "warm":
                row[key] = 2000
        with pytest.raises(ValueError, match=message):
            verify(bad, base)
    with pytest.raises(ValueError, match="30 pairs"):
        verify(dict(fast, runs=fast["runs"][:2]), base)


def test_research_smoke_same_runner_both_sides():
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1] / ".github/workflows/ci.yml").read_text()
    assert "github.event.pull_request.base.sha" in source
    assert source.count("python -m bench.runner") == 2
    assert '--against "$RUNNER_TEMP/control.json"' in source


@pytest.mark.parametrize("invalid", [-1, float("nan"), float("inf"), True])
def test_invalid_timing_cannot_appear_faster(invalid):
    bad = samples()
    bad[4]["run_ms"] = invalid
    with pytest.raises(ValueError, match="Invalid run_ms"):
        summary(bad)


def test_rejects_mismatched_machine_metadata():
    base = {"machine": {"arch": "A"}, "machine_sha256": digest({"arch": "A"}), "workload": "case", "runs": samples()}
    with pytest.raises(ValueError, match="machine"):
        verify(dict(base, machine={"arch": "B"}), base, smoke=True)
