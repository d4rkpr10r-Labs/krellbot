"""Generate small review pages from full Git history and the current owner inventory."""

import argparse
import json
import re
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

from scripts.n1_owner_review import git, inventory, pause_copies
from scripts.n1_waves import N1, REPO, backlog, item_for_branch

OUTPUT = N1 / "reviews"
# The private files prepared on C-11b cross a process boundary. They
# never enter the history branch as executable code or Git ancestors.
CASE_INPUTS = {"C-11c": ("C-11b",)}
CHOICES = {
    896: "896-workflow-authority",
    933: "933-guided-run",
    900: "900-research-smoke",
    903: "903-pr-template",
}
MILESTONES = {
    1003: "Joe runs the ten-person comprehension study.",
    1014: "Joe runs the matched trials with real participants.",
    1015: "Joe chooses provider access and redistribution terms.",
    1075: (
        "Decide on [#1075](../decisions/1075.md) whether to authorize "
        "the shared command to compare the reviewed generation under the freeze lock."
    ),
    1119: "Joe designates the benchmark machine.",
    1154: "Joe reviews the separate AGENTS.md clarification.",
    1120: "Joe chooses offline, private measurement or cleared aggregates.",
    1121: "Joe verifies consent and retains the private scoring records.",
}


def code(row):
    item = item_for_branch(row["headRefName"])
    if not item:
        raise ValueError("Invalid review branch")
    return item


def dependency_map(rows, parents, requires, landed=(), pause_copies=()):
    heads = inventory(rows)
    codes = {code(row): row["number"] for row in rows if row["state"] == "OPEN"}
    by_sha = {sha: n for n, (sha, _) in heads.items()}
    if len(heads) != len(codes) or len(heads) != len(by_sha) or not by_sha.keys() <= parents.keys():
        raise ValueError("Missing Git history or duplicate item identity")
    result = {}
    consumed = {}
    for item, n in codes.items():
        sha, base = heads[n]
        needed = set() if base is None else {base}
        if n in pause_copies:
            needed.add(933)
        for name in (*requires.get(item, ()), *CASE_INPUTS.get(item, ())):
            if name in landed:
                continue
            if name not in codes:
                raise ValueError(f"Missing dependency {name} for {item}")
            needed.add(codes[name])
        # Every side parent matters. Stop each traversal at the first
        # open head. Its dependencies are ordered by the same rule.
        stack = parents[sha].copy()
        seen = set()
        while stack:
            h = stack.pop()
            if h in by_sha:
                needed.add(by_sha[h])
            elif h not in seen:
                seen.add(h)
                if h in parents and len(parents[h]) < 2:
                    consumed.setdefault(h, set()).add(n)
                stack.extend(parents.get(h, ()))
        result[n] = needed
    # An older side tip can be reachable from two current tips without
    # either containing the other. A merge-only checkpoint adds no lane.
    for sha, users in consumed.items():
        if len(users) < 2:
            continue
        roots = set(users)
        for n in users:
            stack = list(result[n])
            seen = set()
            while stack:
                ancestor = stack.pop()
                if ancestor in users:
                    roots.discard(n)
                    break
                if ancestor not in seen:
                    seen.add(ancestor)
                    stack.extend(result[ancestor])
        if len(roots) != 1:
            raise ValueError(f"Resolve stale shared revision {sha} across {sorted(roots)}")
    return result


def batches(deps):
    if any(not parents <= deps.keys() for parents in deps.values()):
        raise ValueError("missing prerequisite")
    try:
        chain = list(TopologicalSorter(deps).static_order())
    except CycleError as error:
        raise ValueError("cycle in review dependencies") from error
    depth = dict.fromkeys(deps, 1)
    for n in reversed(chain):
        for earlier in deps[n]:
            depth[earlier] = max(depth[earlier], depth[n] + 1)
    done = set()
    order = []
    while len(done) < len(deps):
        ready = sorted(
            (n for n, parents in deps.items() if n not in done and parents <= done),
            key=lambda n: (n != 896, n != 933, n != 1154, -depth[n], n),
        )[:10]
        order.append(ready)
        done.update(ready)
    return order


def owner_paths(paths, rules):
    # This repository currently lists only rooted literals. Accepting a
    # wildcard as a literal could silently hide a required review.
    patterns = []
    for line in rules.splitlines():
        fields = line.split("#", 1)[0].split()
        if not fields:
            continue
        if len(fields) < 2 or not re.fullmatch(r"/[A-Za-z0-9_./-]+", fields[0]):
            raise ValueError("Unsupported CODEOWNERS pattern")
        patterns.append(fields[0][1:])
    return any(p == item or (item.endswith("/") and p.startswith(item)) for item in patterns for p in paths)


def digest(index, group, cards, owners=(), heads=None):
    if not 1 <= len(group) <= 10 or len(set(group)) != len(group):
        raise ValueError("Expected one to ten distinct PRs")
    decisions = [f"[Choose scope on #{n}](../decisions/README.md#{CHOICES[n]})." for n in group if n in CHOICES]
    decisions.extend(MILESTONES[n] for n in group if n in MILESTONES)
    routed = ", ".join(f"#{n}" for n in group if n in owners)
    if routed:
        decisions.append(f"Code Owner review applies to {routed}.")
    lead = " ".join(decisions) or "No separate owner decision. Apply the usual review and ownership rules."
    lines = [
        f"# Review batch {index:02}",
        "",
        f"**Joe** · {lead}",
        "",
        "| PR | Change | Review risk | Test evidence |",
        "| --- | --- | --- | --- |",
    ]
    if heads:
        lines[-2] += " Current head |"
        lines[-1] += " --- |"
    for n in group:
        fields = cards.get(n)
        if (
            not isinstance(fields, list)
            or len(fields) != 3
            or any(
                not isinstance(s, str) or not s.strip() or len(s) > limit or re.search(r"[|\n\r<>]", s)
                for s, limit in zip(fields, (67, 43, 55), strict=True)
            )
        ):
            raise ValueError(f"Missing, unsafe or oversized review note for #{n}")
        change, risk, proof = fields
        link = f"{REPO}/pull/{n}"
        head = f" `{heads[n][0]}` |" if heads else ""
        lines.append(f"| [#{n}]({link}) | {change} | {risk} | {proof} · [CI]({link}/checks) |{head}")
    lines.extend(
        [
            "",
            (
                "[Order and prerequisites](README.md) · Evidence describes the cited experiment. "
                "Recheck the current head after any rebase. Hex sign-off and required reviews still apply."
            ),
        ]
    )
    return "\n".join(lines) + "\n"


def review_pages(deps, cards, owners=(), heads=None):
    order = batches(deps)
    rank = {n: i for i, group in enumerate(order, 1) for n in group}
    pages = {}
    index = [
        "# Review order",
        "",
        (
            f"{len(rank)} PRs in {len(order)} batches. Start at the first linked page. "
            "Each row lists batches containing direct prerequisites. Independent rows may be reviewed in parallel."
        ),
        "",
        (
            "These pages grant no merge approval. Rebase descendants on changed parents, rerun checks and "
            "renew exact-head review. Only main-targeting PRs can enter the protected queue. "
            "Joe retains the instruction and workflow decisions. Hex verifies scope and the current revision."
        ),
        "",
        (
            "[Owner choices](../decisions/README.md) · [Rebase lists](../decisions/rebase.md) · "
            "[Current status](../STATUS.md)"
        ),
        "",
        "| Batch | PRs in order | Earlier batches needed |",
        "| --- | --- | --- |",
    ]
    for i, group in enumerate(order, 1):
        pages[f"{i:02}.md"] = digest(i, group, cards, owners, heads)
        prior = sorted({rank[parent] for n in group for parent in deps[n]})
        ids = ", ".join(f"#{n}" for n in group)
        need = ", ".join(f"{j:02}" for j in prior) or "None"
        index.append(f"| [{i:02}]({i:02}.md) | {ids} | {need} |")
    pages["README.md"] = "\n".join(index) + "\n"
    return pages


def build(rows, notes):
    if git("rev-parse", "--is-shallow-repository") != "false":
        raise ValueError("Fetch full history before computing cross-branch order")
    tip = git("rev-parse", "refs/remotes/origin/main")
    landed = set()
    for row in rows:
        if row["state"] == "OPEN":
            continue
        oid = (row.get("mergeCommit") or {}).get("oid", "")
        if row["state"] != "MERGED" or not re.fullmatch("[0-9a-f]{40}", oid) or git("merge-base", tip, oid) != oid:
            raise ValueError(f"Verify off-main item {code(row)} before removing it from review")
        landed.add(code(row))
    heads = inventory(rows)
    if not notes.keys() <= ({code(row) for row in rows}):
        raise ValueError("Inventory omits a recorded review")
    lines = git("rev-list", "--parents", *(h for h, _ in heads.values()), "^" + tip) if heads else ""
    parents = {h: ps for h, *ps in (line.split() for line in lines.splitlines())}
    plan = (N1 / "PLAN.md").read_text(encoding="utf-8").splitlines()
    required = {}
    for wave in backlog().values():
        for item, _, i in wave:
            required[item] = re.findall(r"[A-Z]-\d\d[a-z]?", plan[i - 1].strip("| ").split(" | ")[-1])
    if required.keys() - {code(r) for r in rows}:
        raise ValueError("Incomplete plan inventory")
    deps = dependency_map(rows, parents, required, landed, pause_copies(heads))
    cards = {p["number"]: notes.get(code(p)) for p in rows if p["state"] == "OPEN"}
    rules = git("show", tip + ":.github/CODEOWNERS")
    owners = set()
    for n, (sha, base) in heads.items():
        before = heads[base][0] if base else tip
        if git("merge-base", before, sha) != before:
            raise ValueError(f"Refresh the base of #{n} before routing reviews")
        paths = git("diff", "--no-renames", "--name-only", before, sha).splitlines()
        if owner_paths(paths, rules):
            owners.add(n)
    return review_pages(deps, cards, owners, heads)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inventory", type=Path)
    args = parser.parse_args()
    results = build(
        json.loads(args.inventory.read_text(encoding="utf-8")),
        json.loads((OUTPUT / "evidence.json").read_text(encoding="utf-8")),
    )
    for name, content in results.items():
        (OUTPUT / name).write_text(content, encoding="utf-8")
    for old in OUTPUT.glob("[0-9][0-9].md"):
        if old.name not in results and old.read_text(encoding="utf-8").startswith("# Review batch "):
            old.unlink()
