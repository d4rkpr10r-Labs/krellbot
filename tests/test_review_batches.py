"""A review order must expose late bases, side parents, and the evidence behind each change."""

import pytest

from scripts.n1_batches import batches, dependency_map, digest, review_pages


def row(n, code, base="main", **extra):
    return dict(
        number=n,
        headRefName="n1/" + code + "-work",
        headRefOid=f"{n:040x}",
        baseRefName=base,
        state="OPEN",
        isDraft=False,
        **extra,
    )


def test_side_parents_declared_bases_and_plan_edges_land_strictly_earlier():
    rows = [
        row(896, "F-01"),
        row(933, "F-02a"),
        row(900, "F-02", "n1/F-02a-work"),
        row(903, "F-04", "n1/F-01-work"),
        row(980, "X-05"),
    ]
    links = {p["headRefOid"]: [] for p in rows}
    links[rows[3]["headRefOid"]] = ["a" * 40, rows[1]["headRefOid"]]
    links["a" * 40] = [rows[0]["headRefOid"]]
    deps = dependency_map(rows, links, {"X-05": ["F-02"]})
    assert deps[903] == {896, 933}
    assert batches(deps) == [[896, 933], [900, 903], [980]]
    assert batches(deps) == batches(dict(reversed(list(deps.items()))))


def test_batches_never_repeat_a_pr_or_put_its_parent_in_the_same_batch():
    deps = {n: set() for n in range(880, 907)}
    deps[902] = {896, 883}
    result = batches(deps)
    assert result[0][0] == 896
    assert max(map(len, result)) == 10
    assert sorted(n for group in result for n in group) == sorted(deps)
    assert 902 not in result[0]
    with pytest.raises(ValueError, match="cycle"):
        batches({1: {2}, 2: {1}})
    with pytest.raises(ValueError, match="missing"):
        batches({1: {2}})


def test_missing_approval_scope_and_ambiguous_history_stop_generation():
    a = row(896, "F-01")
    for rows in ([a, a], [a, row(898, "D-01", "n1/X-01-missing")], [a, row(907, "F-01")]):
        with pytest.raises(ValueError):
            dependency_map(rows, {a["headRefOid"]: []}, {})
    with pytest.raises(ValueError):
        dependency_map([a], {a["headRefOid"]: []}, {"F-01": ["M-06"]})
    with pytest.raises(ValueError):
        dependency_map([a], {}, {})


def test_every_digest_is_one_page_and_preserves_decisions_and_live_check_links():
    note = ["Verify the scope", "Timing", "One replay"]
    cards = {n: note for n in range(896, 906)}
    page = digest(1, list(cards), cards)
    assert page.count("/checks)") == 10 and len(page.splitlines()) < 30
    assert "896-workflow-authority" in page and "900-research-smoke" in page
    assert "903-pr-template" in page and "One replay" in page
    assert "approved" not in page.lower()
    for item in (["x"] * 2, ["", "Risk", "Gate"], ["X" * 120, "Risk", "Gate"], ["ok", "risk | split", "Gate"]):
        with pytest.raises(ValueError):
            digest(1, [896], {896: item})
    with pytest.raises(ValueError):
        digest(1, list(range(11)), cards)


def test_reports_fail_closed_on_incomplete_evidence_and_do_not_promote_a_draft():
    deps = {896: set(), 900: {896}}
    cards = {896: ["Instructions", "Scope", "41 checks"], 900: ["Measure", "Timing", "Hash check"]}
    files = review_pages(deps, cards)
    assert set(files) == {"README.md", "01.md", "02.md"}
    assert "[01](01.md)" in files["README.md"]
    assert "approval" in files["README.md"].lower()
    with pytest.raises(ValueError):
        review_pages(deps, {896: cards[896]})


def test_ready_chain_precedes_independent_work_to_reduce_owner_reading_rounds():
    deps = {n: set() for n in list(range(1, 12)) + [896, 933]}
    deps.update({100: {11}, 101: {100}})
    groups = batches(deps)
    assert len(groups) == 3 and groups[0][:2] == [896, 933] and 11 in groups[0]


def test_code_owner_routing_matches_literal_repository_paths_and_directory_boundaries():
    from scripts.n1_batches import owner_paths

    rules = "/AGENTS.md @owner\n/src/krellbot/run/ @owner\n/.github/ @owner"
    assert owner_paths(["src/krellbot/run/actions.py"], rules)
    assert owner_paths([".github/workflows/ci.yml"], rules)
    assert owner_paths(["AGENTS.md"], rules)
    assert not owner_paths(["src/krellbot/runtime.py", "docs/AGENTS.md"], rules)
    with pytest.raises(ValueError):
        owner_paths(["notes.py"], "*.py @owner")
    assert "Code Owner" in digest(1, [910], {910: ["Freeze", "Late arm", "No fill"]}, {910})


def test_rejects_a_stale_secondary_parent_even_when_both_bases_are_main():
    rows = [row(896, "F-01"), row(901, "E-05")]
    old = "f" * 40
    parents = {rows[0]["headRefOid"]: [old], rows[1]["headRefOid"]: ["a" * 40, old], old: []}
    with pytest.raises(ValueError, match="stale"):
        dependency_map(rows, parents, {})


def test_puts_owner_actions_and_live_batch_links_before_the_long_inventory():
    from scripts.n1_snapshot import issue_body, review_navigation
    from scripts.n1_waves import REPO

    status = "# Status\n\n## Pull requests\n\nPRs\n\n## Waiting on Joe\n\nDecide\n\n## Deferred ledger\n"
    with_links = review_navigation(status, 3)
    assert with_links.index("Decide") < with_links.index("## Pull requests")
    assert with_links.count("Decide") == 1
    assert with_links.count("reviews/") == 4
    issue = issue_body(with_links, "n1/F-04d-review-batches")
    for name in ("README", "01", "02", "03"):
        assert f"{REPO}/blob/n1/F-04d-review-batches/docs/n1/reviews/{name}.md" in issue
    with pytest.raises(ValueError):
        review_navigation(status, -1)


def test_mirrored_pause_correction_is_in_the_owner_rebase_set_and_review_order():
    from scripts.n1_owner_review import affected, inventory

    rows = [row(933, "F-02a"), row(897, "R-01"), row(956, "S-01", "n1/R-01-work")]
    heads = inventory(rows)
    parents = {sha: [] for sha, _ in heads.values()}
    parents[heads[956][0]] = [heads[897][0]]
    assert affected(heads, parents, 933, heads[933][0], mirrors={897}) == [897, 956]
    deps = dependency_map(rows, parents, {}, pause_copies={897})
    assert batches(deps) == [[933], [897], [956]]


def test_saved_study_cases_precede_history_preflight_on_a_separate_stack():
    rows = [row(1124, "C-11b"), row(1126, "E-02a"), row(1128, "C-11c", "n1/E-02a-work")]
    heads = {p["headRefOid"]: [] for p in rows}
    assert dependency_map(rows, heads, {})[1128] == {1124, 1126}
    with pytest.raises(ValueError, match="Missing dependency C-11b"):
        dependency_map(rows[1:], heads, {})
    assert dependency_map(rows[1:], heads, {}, landed={"C-11b"})[1128] == {1126}


def test_preflight_needs_both_the_participant_screen_and_portable_case_files():
    rows = [
        row(1124, "C-11b"),
        row(1126, "E-02a"),
        row(1127, "E-02b", "n1/E-02a-work"),
        row(1129, "C-11c", "n1/E-02b-work"),
    ]
    parents = {p["headRefOid"]: [] for p in rows}
    deps = dependency_map(rows, parents, {})
    assert deps[1129] == {1124, 1127}
    assert batches(deps) == [[1126, 1124], [1127], [1129]]


def test_shared_freeze_writer_decision_stays_with_the_commitment_review():
    page = digest(22, [1075], {1075: ["Review", "Race", "Current read"]})
    assert "No separate owner decision" not in page
    assert "#1075" in page and "freeze lock" in page and "shared" in page
    assert "approved" not in page.lower()


def test_owner_instruction_supplement_routes_after_root_and_shows_head():
    root = row(896, "F-01")
    followup = row(1154, "F-01b", root["headRefName"])
    followup["headRefName"] = "n1/F-01-extent-followup"
    parents = {root["headRefOid"]: [], followup["headRefOid"]: [root["headRefOid"]]}
    deps = dependency_map([root, followup], parents, {"F-01": ()})
    assert batches(deps) == [[896], [1154]]
    cards = {n: ["Change", "Risk", "Evidence"] for n in deps}
    page = digest(2, [1154], cards, heads={1154: (followup["headRefOid"], 896)})
    assert "Current head" in page and followup["headRefOid"] in page


def test_review_priority_reaches_pack_prerequisites_and_preserves_the_long_chain():
    deps = {896: set(), 933: set(), 1154: {896, 933}}
    deps.update({n: {1154} for n in range(1, 13)})
    deps[101] = {12}
    deps[102] = {1}
    items = dict.fromkeys(deps, "F-04")
    items.update({101: "T-10b", 11: "O-04", 10: "D-06", 9: "C-11"})
    groups = batches(deps, items)
    assert groups[:2] == [[896, 933], [1154]]
    assert groups[2][:4] == [12, 1, 11, 10]
    assert len(groups[2]) == 8
    assert groups[3][0] == 101
    assert len(groups) == 4


def test_instruction_dependency_preserves_owner_root_after_guided_rebase():
    root = row(896, "F-01")
    guided = row(933, "F-02a")
    child = row(1154, "F-01b", guided["headRefName"])
    rows = [root, guided, child]
    parents = {p["headRefOid"]: [] for p in rows}
    parents[child["headRefOid"]] = [guided["headRefOid"]]
    deps = dependency_map(rows, parents, {})
    assert deps[1154] == {896, 933}
    cards = {n: ["Change", "Risk", "Evidence"] for n in deps}
    index = review_pages(deps, cards)["README.md"]
    assert "Why this batch comes here" in index
    assert "M46" in index and "paid pack" in index


def test_delegate_choice_uses_the_input_revision_and_preserves_owner_confirmation():
    cards = {1075: ["Review writer", "Race", "Paper release checks"]}
    for sha in ("a" * 40, "b" * 40):
        page = digest(22, [1075], cards, heads={1075: (sha, 1070)})
        assert f"chosen by Joe's delegate, awaiting Joe's confirmation on head `{sha}`" in page
        assert "approved" not in page.lower()
