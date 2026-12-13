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


def test_navigation_requires_exact_middle_row_and_unique_detail_in_timers():
    from bench.runner import ROOT, document

    source = (ROOT / "frontend/e2e/ns20-100k-rows.spec.ts").read_text()
    middle = source[source.index("const middleStart") : source.index("const middleElapsed")]
    detail = source[source.index("const detailStart") : source.index("const detailElapsed")]
    assert "waitForTimeout" not in middle and "middleButton).toBeVisible" in middle
    assert "middleButton.click()" in detail and "aria-pressed" in detail
    assert "research-bar-detail" in detail and "toHaveText" in detail and "middleClose" in detail
    rows = [dict(r, node="node", browser="chromium") for r in samples(1)]
    with pytest.raises(ValueError, match="navigation"):
        document(rows, "control")


@pytest.mark.parametrize("field", ["selected_bar_ts", "detail_close"])
def test_loaded_navigation_evidence_must_still_match(field):
    from bench.runner import document

    rows = [
        dict(row, node="node", browser="chromium", selected_bar_ts="1880000000000", detail_close="69.6489")
        for row in samples(1)
    ]
    result = document(rows, "control")
    assert result["workload"].endswith("-v2")
    tampered = deepcopy(result)
    tampered["runs"][1][field] = "unknown"
    with pytest.raises(ValueError, match="navigation"):
        verify(result, tampered, smoke=True)
    with pytest.raises(ValueError, match="navigation"):
        verify(tampered, result, smoke=True)


def test_committed_baseline_contains_all_sixty_submissions():
    import json

    from bench.runner import ROOT, matching_evidence, matching_navigation

    base = json.loads((ROOT / "bench/baseline.json").read_text())
    first_pair = json.loads((ROOT / "bench/smoke.json").read_text())
    for key in ("revision", "workload", "machine_sha256"):
        assert base[key] == first_pair[key]
    assert base["machine_sha256"] == digest(base["machine"])
    assert base["runs"][:2] == first_pair["runs"]
    assert len(base["runs"]) == 60
    assert base["summary"] == summary(base["runs"])
    matching_evidence(base["runs"])
    matching_navigation(base["runs"])
    for row in base["runs"]:
        assert row["node"] == base["machine"]["node"]
        assert row["browser"] == base["machine"]["chromium"]
        assert set(row) == set(first_pair["runs"][0])
