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
# The instruction supplement still needs the owner root even when
# its Git base moves onto the GuidedWatch correction.
# The freeze stack owns the first-commit reset. The reporting stack
# contributes separate tests and must consume that implementation once.
EXTRA_INPUTS = {"C-11c": ("C-11b",), "F-01b": ("F-01",), "F-04d": ("R-04a",)}
CHOICES = {
    896: "896-workflow-authority",
    933: "933-guided-run",
    900: "900-research-smoke",
    903: "903-pr-template",
}
DELEGATED = {
    1000: "D-06 private book trial B, offline until designation",
    1015: "D-10 private book trial B, offline until designation",
    1154: "F-01b instruction review on the corrected #933 base",
    1075: "B for R-04a and R-11a, comparing the shared writer’s generation under the paper freeze lock",
    1119: "One Linux host for F-02, P-02, P-04, X-07 and the separate private book trial",
    1120: "B for D-06 and D-10, bounded private public-book access after host designation",
    1003: "C-09 study run by Joe independently of merging",
    1014: "C-11 study run by Joe independently of merging",
    1122: "Pack execution first, then agent controls, competitive gaps and remaining work",
}


def delegate_note(number, sha):
    if number == 1122:
        return (
            f"{DELEGATED[number]} chosen by Joe's delegate. "
            f"Joe must confirm the full SHA of the [current PR revision]({REPO}/pull/1122). "
            "The table records a pre-publication snapshot."
        )
    return f"{DELEGATED[number]} chosen by Joe's delegate, awaiting Joe's confirmation on head `{sha}`."


MILESTONES = {
    1003: "Joe runs the ten-person study separately from merge review.",
    1014: "Joe runs the matched trials separately from merge review.",
    1015: "Joe names the Linux host before the bounded private trial.",
    1075: (
        "Review [#1075](../decisions/1075.md) for the change to "
        "the shared command that compares the reviewed generation under the freeze lock."
    ),
    1119: "Joe designates the benchmark machine.",
    1154: "Joe reviews the separate AGENTS.md clarification.",
    1120: "Keep collection offline until Joe names the private trial host.",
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
        for name in (*requires.get(item, ()), *EXTRA_INPUTS.get(item, ())):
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


# Reasons follow the PR even if a parent lands and the batches shift.
REASONS = {
    896: "Set the review rules and correct GuidedWatch before dependent work.",
    1154: "Review the instruction change alongside the freeze gate and pack schema.",
    925: "Check recurring buys against the pack contract before more complex orders.",
    935: "Build scaled orders on recurring execution and establish the spot freeze.",
    945: "Check grid sizing and managed stops before the workstation exposes them.",
    949: "Pair grid controls with the limits and loss checks users will encounter.",
    961: "Reach basket rebalancing once order controls and exposure checks exist.",
    966: "Expose the basket workflow after its rebalance rules are reviewable.",
    973: "Verify margin replay and risk reporting before users select a margin pack.",
    985: "Check TradingView inputs before a sender can deliver them.",
    1036: "Establish execution labels before routing a saved pack to a venue.",
    1037: "Join venue accounting to execution and verify available book depth.",
    1013: "Check joint pack rules and maker orders before exposing both workflows.",
    1029: "Review joint and maker controls before the shared pack router uses them.",
    1047: "Route validated packs first and then check remote status access.",
    1056: "Start forward grids and review the local MCP tools their users can call.",
    1057: "Add forward baskets and check what agents may put in a draft.",
    1059: "Extend forward execution to margin and check integrated agent drafts.",
    1062: "Review the editor after its execution modes and before maker setup.",
    1064: "Add forward maker orders alongside cross-venue matching and replay.",
    1070: "Check quoting and price depth before guiding users through setup.",
    1075: "Verify freeze generation and outstanding commitments before resumption.",
    1078: "Bind submitted inputs to the risk evidence a user reviews.",
    1081: "Check setup and balances before examples can reach a paper run.",
    1089: "Keep example drafts identifiable through the operations handoff.",
    1091: "Check resumption and basket preflight after the balance and status reads.",
    1107: "Pin exits and check maker continuity before scheduled handoff.",
    1110: "Carry exit rules and portable metadata into the saved review.",
    1113: "Trace refusals to their source after exit and draft handoffs.",
    1128: "Verify comparison identity before relying on journal evidence.",
    1130: "Handle missing prices before tightening the observation boundary.",
    1132: "Check closed candles before comparing replay results across machines.",
    1137: "Isolate replay arithmetic before the final evidence review.",
    1139: "Close the execution review by preserving unknown paper outcomes.",
}


def priority(item):
    if item.startswith(("T-", "R-", "C-05", "C-08", "C-06", "C-07", "C-02", "Q-05", "V-09", "V-10", "C-04a")):
        return 0
    if item.startswith(("O-", "C-10", "C-12")):
        return 1
    if item.startswith(("D-", "E-", "M-", "S-", "X-", "V-", "Q-", "P-")):
        return 2
    return 3


def batches(deps, items=None):
    if any(not parents <= deps.keys() for parents in deps.values()):
        raise ValueError("missing prerequisite")
    try:
        chain = list(TopologicalSorter(deps).static_order())
    except CycleError as error:
        raise ValueError("cycle in review dependencies") from error
    value = {n: priority(items[n]) if items else 3 for n in deps}
    inherited = value.copy()
    depth = dict.fromkeys(deps, 1)
    for n in reversed(chain):
        for earlier in deps[n]:
            inherited[earlier] = min(inherited[earlier], inherited[n])
            depth[earlier] = max(depth[earlier], depth[n] + 1)
    horizon = max(depth.values(), default=0)
    done = set()
    order = []
    while len(done) < len(deps):
        eligible = [n for n, parents in deps.items() if n not in done and parents <= done]
        if len(order) < 2:
            ready = sorted(eligible, key=lambda n: (n != 896, n != 933, n != 1154, -depth[n], n))[:10]
        else:
            # Preserve a slot for each chain that must advance this round.
            # Fill the remaining seats in product order, including prerequisites.
            critical = {n for n in eligible if depth[n] >= horizon - len(order)}
            limit = min(10, max(8, len(critical)))
            ready = sorted(
                eligible,
                key=lambda n: (n not in critical, inherited[n], -depth[n], value[n], n),
            )[:limit]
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
    if heads:
        decisions = []
        for n in group:
            if n in CHOICES:
                option = "B" if n == 933 else "A"
                decisions.append(
                    f"[{option} on #{n}](../decisions/README.md#{CHOICES[n]}) chosen, "
                    f"awaiting Joe's confirmation on head `{heads[n][0]}`."
                )
            if n in DELEGATED:
                decisions.append(f"[#{n}](../decisions/README.md#delegated-choices) · {delegate_note(n, heads[n][0])}")
    decisions.extend(MILESTONES[n] for n in group if n in MILESTONES and (not heads or n not in DELEGATED))
    routed = ", ".join(f"#{n}" for n in group if n in owners)
    if routed:
        decisions.append(f"Code Owner review applies to {routed}.")
    lead = " ".join(decisions) or "No separate owner decision. Apply the usual review and ownership rules."
    lines = [
        f"# Review batch {index:02}",
        "",
        "SHA snapshot before publication. See each PR for live CI and #1122 for the report commit.",
        "",
        f"**Joe** · {lead}",
        "",
        "| PR | Change | Review risk | Recorded test evidence |",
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


def review_pages(deps, cards, owners=(), heads=None, items=None):
    order = batches(deps, items)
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
        (
            "After 01 and 02, the first priority is the path from the pack store to execution. "
            "The 1.0 goal is for a new customer to run a paid pack live. Joe controls paid access, "
            "signing and M46 live qualification. This stack is paper-only. Next come Krell’s local "
            "agent controls, gaps with OctoBot and other peers, then supporting work. Prerequisites "
            "inherit the priority of what they unlock. The longest chain advances each round, "
            "so independent work can proceed alongside it. Human studies do not gate merges."
        ),
        "",
        "| Batch | PRs in order | Earlier batches needed | Why this batch comes here |",
        "| --- | --- | --- | --- |",
    ]
    for i, group in enumerate(order, 1):
        pages[f"{i:02}.md"] = digest(i, group, cards, owners, heads)
        prior = sorted({rank[parent] for n in group for parent in deps[n]})
        ids = ", ".join(f"#{n}" for n in group)
        need = ", ".join(f"{j:02}" for j in prior) or "None"
        reason = next((note for n, note in REASONS.items() if n in group), None)
        if reason is None:
            reason = f"Review {cards[group[0]][0]} once its prerequisites are met."
        index.append(f"| [{i:02}]({i:02}.md) | {ids} | {need} | {reason} |")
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
    return review_pages(deps, cards, owners, heads, {r["number"]: code(r) for r in rows})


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
