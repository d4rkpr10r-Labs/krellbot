"""Daily publication must not lose evidence or silently treat a merged slice as a delivered item."""

import re
from pathlib import Path

import pytest

from scripts.n1_snapshot import compose, issue_body, revision_links
from scripts.n1_waves import REPO

ROOT = Path(__file__).resolve().parents[1]
REF = "n1/F-04c-snapshot"
TIP = "a" * 40
HEAD = "b" * 40


def row(key, number, state="OPEN", draft=False):
    return {
        "headRefName": f"n1/{key}-work",
        "number": number,
        "headRefOid": HEAD,
        "state": state,
        "isDraft": draft,
        "mergeCommit": {"oid": TIP} if state == "MERGED" else None,
    }


def complete():
    plan = (ROOT / "docs/n1/PLAN.md").read_text(encoding="utf-8")
    return [row(key, i) for i, key in enumerate(re.findall(r"^\| ([A-Z]-\d\d[a-z]?) \|", plan, re.MULTILINE), 6000)]


def generate(rows, boundary=True, landed=True):
    def compare(pulls, main):
        assert pulls == rows and main == TIP
        if not boundary:
            raise ValueError("release policy differs")
        return "Verified revisions"

    return compose(
        rows,
        TIP,
        "2026-12-13",
        {"waiting": ["Human study."], "benchmark": ["30 pairs."], "blocker": ["Installer."]},
        compare,
        lambda sha: landed,
        lambda sha, path: True,
        lambda sha: ["docs/adr/9981-coverage.md"],
    )


def test_snapshot_carries_counts_decisions_dated_evidence_and_no_automatic_parent_acceptance():
    rows = complete()
    rows[0]["isDraft"] = True
    rows[3] = row("F-04", 6003, "MERGED")
    rows.append(row("F-04c", 9000))
    docs = generate(rows)
    status = docs["STATUS.md"]
    assert "108 PRs opened · 1 merged · 106 in review · 1 draft." in status
    assert "107 in flight" in status
    assert status.count("9981-coverage]") == 1 and f"/blob/{HEAD}/docs/adr/9981-coverage.md" in status
    assert all(part in status for part in ("Human study.", "30 pairs.", "Installer."))
    assert "met with evidence" in next(line for line in status.splitlines() if "Funded operations" in line)
    assert status.count("met with evidence") == 1
    assert "Verified revisions" == docs["PAPER_BOUNDARY.md"]
    assert len([p for p in docs if p.startswith("waves/")]) == 4
    primary = next(line for line in docs["TRACEABILITY.md"].splitlines() if line.startswith("| F-04 |"))
    assert "#6003" in primary and "#9000" in primary and "in flight" in primary.lower()
    assert "DEFERRED.md" not in docs and "PLAN.md" not in docs


def test_partial_or_failed_release_snapshot_does_not_generate_a_success_report():
    with pytest.raises(ValueError, match="release policy"):
        generate(complete(), boundary=False)
    with pytest.raises(ValueError, match="Missing primary"):
        generate(complete()[:-1])
    with pytest.raises(ValueError, match="duplicate"):
        generate(complete() + [row("F-01", 6000)])


def test_stack_only_merges_report_separately_and_cannot_certify_approval():
    rows = complete()
    rows[-1] = row("P-05", 6106, "MERGED")
    docs = generate(rows, landed=False)
    assert "1 off main" in docs["STATUS.md"]
    assert "Off main" in docs["waves/3.md"]
    assert "Off main" in next(line for line in docs["TRACEABILITY.md"].splitlines() if line.startswith("| P-05 |"))


def test_issue_keeps_all_pr_links_and_reports_at_an_explicit_revision_including_when_large():
    docs = generate(complete())
    source = docs["STATUS.md"] + ("\n- extra " * 9000)
    issue = issue_body(source, REF)
    assert len(issue) < 65536
    assert f"{REPO}/blob/{REF}/docs/n1/STATUS.md" in issue
    assert f"{REPO}/blob/{REF}/docs/n1/waves/0.md" in issue
    assert f"{REPO}/blob/{REF}/docs/n1/PAPER_BOUNDARY.md" in issue
    assert "Human study." in issue and "30 pairs." in issue and "Installer." in issue
    assert all(f"#{i}" in issue for i in range(6000, 6107))
    assert "9981-coverage" in issue and "No entries awaiting Joe." in issue


def test_pinned_issue_rejects_bad_refs_and_never_rewrites_absolute_or_ledger_links():
    sample = "[here](../adr/0090-choices.md) [ledger](DEFERRED.md) [PR](https://example.com)"
    assert revision_links(sample, TIP) == (
        f"[here]({REPO}/blob/{TIP}/docs/adr/0090-choices.md) "
        f"[ledger]({REPO}/blob/{TIP}/docs/n1/DEFERRED.md) [PR](https://example.com)"
    )
    for bad in ("../other", "main) bad", "x#hash", "", "-bad"):
        with pytest.raises(ValueError):
            revision_links(sample, bad)


def test_replaced_pull_stays_visible_without_certifying_a_closed_head_or_overwriting_the_active_primary():
    rows = complete()
    rows.insert(0, row("C-04", 2900, "CLOSED"))
    rows.append(row("C-04", 9222, "CLOSED"))

    def compare(pulls, main):
        assert all(pr["state"] == "OPEN" for pr in pulls)
        assert len(pulls) == 107
        return "Current heads only"

    docs = compose(
        rows,
        TIP,
        "2026-12-13",
        {"waiting": [], "benchmark": [], "blocker": []},
        compare,
        lambda sha: True,
        lambda sha, path: True,
        lambda sha: [],
    )
    status = docs["STATUS.md"]
    assert "2 closed unmerged" in status
    assert status.count("| Closed unmerged |") == 2
    line = next(line for line in docs["TRACEABILITY.md"].splitlines() if line.startswith("| C-04 |"))
    assert "#2900" in line and "#9222" in line and "| In review |" in line
