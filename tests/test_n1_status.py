"""Daily status reports derive progress from PRs without certifying acceptance."""

from pathlib import Path

import pytest

from scripts.n1_status import ROOT, render


def pull(number, head, state="OPEN", draft=True):
    return {"number": number, "headRefName": head, "state": state, "isDraft": draft}


def test_snapshot_separates_draft_review_merge_and_unmerged_closure():
    rows = [
        pull(20, "n1/R-01-generation"),
        pull(21, "n1/C-04-freshness", draft=False),
        pull(19, "n1/F-01-plan", "MERGED", False),
        pull(22, "n1/F-02-old", "CLOSED"),
        pull(99, "other"),
        pull(23, "n1/M-04a-sensitivity"),
    ]
    report = render(rows, "2026-12-13", ["F-02 runner busy. Collecting smoke samples."], ["30 pairs pending"])
    for label in ("Draft", "In review", "Merged", "Closed unmerged", "M-04a", "runner busy", "30 pairs pending"):
        assert label in report
    assert "| Risk and portfolio | in progress |" in report
    assert "| Forecast validity | not started |" in report
    assert "#99" not in report
    assert "met with evidence" not in report
    assert report == render(
        list(reversed(rows)), "2026-12-13", ["F-02 runner busy. Collecting smoke samples."], ["30 pairs pending"]
    )


def test_reporting_carries_the_ledger_and_never_marks_a_closed_pr_done(tmp_path):
    import shutil

    shutil.copytree(ROOT / "docs", tmp_path / "docs")
    (tmp_path / "docs/n1/DEFERRED.md").write_text("Case 1 · awaiting Joe\n", encoding="utf-8")
    result = render([pull(25, "n1/R-02-old", "CLOSED")], "2026-12-13", [], [], tmp_path)
    assert "Case 1 · awaiting Joe" in result
    assert "Closed unmerged" in result
    assert "0006" in result and "0030" in result


def test_invalid_snapshot_cannot_replace_status():
    with pytest.raises(ValueError):
        render([pull(1, "n1/F-01-abc", "INVALID")], "2026-12-13", [], [])


def test_template_collects_plan_fields():
    template = (Path(__file__).resolve().parents[1] / ".github/pull_request_template.md").read_text(encoding="utf-8")
    for field in ("Backlog ID", "Delta", "Roadmap", "Acceptance", "Parent", "Benchmark", "Decisions", "DEFERRED.md"):
        assert field in template


def test_tracker_keeps_plan_links_and_parent_gates_open():
    from scripts.n1_status import update_trace

    path = ROOT / "docs/n1/TRACEABILITY.md"
    text = path.read_text(encoding="utf-8")
    inputs = [
        pull(941, "n1/M-04a-variants"),
        pull(942, "n1/R-05-exits", draft=False),
        pull(943, "n1/V-01-compare", "MERGED", False),
    ]
    result = update_trace(text, inputs)
    assert result.split("## Wave 0")[0] == text.split("## Wave 0")[0]
    assert result.count("[Acceptance]") == text.count("[Acceptance]") == 107
    for row, state, pr in [("M-04a", "Draft", 941), ("R-05", "In review", 942), ("V-01", "Merged", 943)]:
        found = next(line for line in result.splitlines() if line.startswith(f"| {row} |"))
        assert f"| {state} |" in found
        assert f"[#{pr}]" in found
    assert update_trace(result, inputs) == result
    assert "## Waiting on Joe" in render(inputs, "2026-12-13", [], [], waiting=["Owner review of AGENTS.md"])


def test_extra_slices_link_to_the_parent_without_changing_its_status():
    from scripts.n1_status import update_trace

    text = (ROOT / "docs/n1/TRACEABILITY.md").read_text(encoding="utf-8")
    inputs = [pull(2041, "n1/F-02-benchmark"), pull(2042, "n1/F-02a-guided-readiness", "MERGED", False)]
    result = update_trace(text, inputs)
    row = next(line for line in result.splitlines() if line.startswith("| F-02 |"))
    assert "| Draft |" in row and "[#2041]" in row and "[F-02a #2042]" in row
    assert result.count("[Acceptance]") == 107
    assert update_trace(result, inputs) == result


def test_landed_item_survives_a_later_abandoned_pr_with_the_same_id():
    from scripts.n1_status import update_trace

    text = (ROOT / "docs/n1/TRACEABILITY.md").read_text(encoding="utf-8")
    pulls = [pull(3002, "n1/F-02-rework", "CLOSED", False), pull(3001, "n1/F-02-original", "MERGED", False)]
    updated = update_trace(text, pulls)
    row = next(line for line in updated.splitlines() if line.startswith("| F-02 |"))
    assert "| Merged |" in row
    assert row.count("[#3001]") == row.count("[#3002]") == 1
    assert update_trace(updated, list(reversed(pulls))) == updated
    report = render(pulls, "2026-12-16", [], [])
    assert "| F-02 | [#3001](https://github.com/d4rkpr10r-Labs/krellbot/pull/3001) | Merged |" in report
    assert "| F-02 | [#3002](https://github.com/d4rkpr10r-Labs/krellbot/pull/3002) | Closed unmerged |" in report
