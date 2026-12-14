"""An instruction change can reach a review through several parents."""

from dataclasses import replace

import pytest

from scripts.n1_owner_review import CHOICES, NOTES, affected, check_patch, inventory


def pr(n, base="main", tip=None):
    return {
        "number": n,
        "headRefName": f"n1/F-01-review-{n}",
        "headRefOid": tip or f"{n:040x}",
        "baseRefName": base,
        "state": "OPEN",
    }


def test_old_parent_extra_parent_and_a_stale_branch_base_are_all_affected():
    # 2 contains only the first of two upstream commits. 3 is based on 2,
    # but has not yet picked up its head. 4 carries 3 as a secondary parent.
    rows = [pr(1), pr(2), pr(3, pr(2)["headRefName"]), pr(4), pr(5)]
    first = "a" * 40
    git_parents = {
        first: [],
        rows[0]["headRefOid"]: [first],
        rows[1]["headRefOid"]: [first],
        rows[3]["headRefOid"]: [rows[4]["headRefOid"], rows[2]["headRefOid"]],
    }
    assert affected(inventory(rows), git_parents, 1, first) == [2, 3, 4]


def test_replaced_decision_or_incomplete_graph_cannot_claim_an_empty_impact_list():
    with pytest.raises(ValueError, match="revision"):
        affected(inventory([pr(1)]), {}, 1, "f" * 40)
    with pytest.raises(ValueError, match="base"):
        inventory([pr(1, "n1/missing-base")])
    with pytest.raises(ValueError):
        inventory([pr(1, tip="HEAD")])
    with pytest.raises(ValueError):
        inventory([pr(1), pr(1)])


def test_review_names_every_exact_default_and_decision_path():
    text = NOTES.read_text(encoding="utf-8")
    assert set(CHOICES) == {896, 933, 900, 903}
    for number, choice in CHOICES.items():
        assert f"/compare/{choice.base}...{choice.head}" in text
        assert f"rebase.md#{number}" in text
        assert f"+++ b/{choice.path}\n" in text


def test_alternate_diff_must_apply_to_the_named_revision_and_stay_in_one_file():
    choice = replace(CHOICES[896], path="note.md")
    patch = "--- a/note.md\n+++ b/note.md\n@@ -1,2 +1,3 @@\n first\n+new\n last\n"
    check_patch(choice, patch, "first\nlast\n")
    for bad in (
        patch.replace("first", "replaced"),
        patch.replace("b/note", "b/other"),
        patch.replace("+1,3", "+1,4"),
        patch + "--- a/second\n+++ b/second\n",
    ):
        with pytest.raises(ValueError):
            check_patch(choice, bad, "first\nlast\n")
