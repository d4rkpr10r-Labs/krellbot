"""Compare the backlog to GitHub and the release branch without certifying acceptance."""

import json
import re

import pytest

from scripts.n1_waves import N1, backlog, render, routing


def pr(item, number, state="OPEN", *, merged=None, base="main"):
    return {
        "number": number,
        "headRefName": f"n1/{item}-test",
        "headRefOid": f"{number:040x}",
        "baseRefName": base,
        "state": state,
        "mergeCommit": {"oid": merged} if merged else None,
    }


def generate(pulls, *, reachable=(), observed=None, absent=()):
    results = observed or {"F-01": {"evidence": "Three probes.", "path": "tests/test_control.py", "gap": ""}}
    return render(
        {0: [("F-01", "Plan", 197)]},
        pulls,
        results,
        "a" * 40,
        "2026-12-13",
        reachable.__contains__,
        lambda sha, path: sha not in absent and path == "tests/test_control.py",
    )[0]


def test_open_base_child_merge_and_abandoned_attempt_are_distinct():
    a = pr("F-01", 1, "CLOSED")
    b = pr("F-01", 2)
    c = pr("F-01a", 3, "MERGED", merged="b" * 40, base=b["headRefName"])
    text = generate([a, b, c])
    assert "In flight" in text
    assert "Closed unmerged" in text and "Off main" in text
    assert "/pull/3" in text and "/blob/" + b["headRefOid"] in text
    assert text == generate([c, b, a])
    fallback = generate([a, b, c], absent=[b["headRefOid"]])
    assert "/blob/" + c["headRefOid"] in fallback
    assert "Shipped" not in text


def test_merged_parent_and_open_supplement_stay_in_flight():
    main = "c" * 40
    parent = pr("F-01", 1, "MERGED", merged=main)
    assert "| Landed |" in generate([parent], reachable=[main])
    assert "In flight" in generate([parent, pr("F-01a", 2)], reachable=[main])
    assert "Off main" in generate([parent])
    assert "| Probe absent on main |" in generate([parent], reachable=[main], absent=["a" * 40])


def test_missing_or_closed_primary_has_no_coverage_even_if_supplement_is_open():
    child = pr("F-01b", 2)
    for rows in ([], [child], [pr("F-01", 1, "CLOSED"), child]):
        assert "Missing primary" in generate(rows)


def test_no_fabricated_commit_or_untracked_probe():
    parent = pr("F-01", 1)
    for changes in ({"headRefOid": "local-branch"}, {"number": True}, {"state": "UNKNOWN"}):
        with pytest.raises(ValueError):
            generate([{**parent, **changes}])
    for changes in ({"path": "../test.py"}, {"path": "tests/absent.py"}, {"evidence": ""}):
        with pytest.raises(ValueError):
            generate(
                [parent],
                observed={"F-01": {"evidence": "Probe", "path": "tests/test_control.py", "gap": "", **changes}},
            )


def test_one_observation_for_every_plan_row_and_no_slice_stands_in_for_one():
    waves = backlog()
    ids = [item for rows in waves.values() for item, _, _ in rows]
    assert len(ids) == len(set(ids)) == 107
    assert list(waves) == [0, 1, 2, 3]
    assert routing("M-04a", ids) == "M-04a"
    assert routing("F-02a", ids) == "F-02"
    observations = json.loads((N1 / "waves/evidence.json").read_text(encoding="utf-8"))
    assert set(observations) == set(ids)
    for wave, rows in waves.items():
        text = (N1 / f"waves/{wave}.md").read_text(encoding="utf-8")
        assert re.findall(r"^\| \[([A-Z]-\d\d[a-z]?)\]", text, re.MULTILINE) == [r[0] for r in rows]
        for item, _, _ in rows:
            assert observations[item]["evidence"] in text
