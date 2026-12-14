"""Read the open stacks and print who needs a rebase after each owner edit."""

import argparse
import hashlib
import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
NOTES = ROOT / "docs/n1/decisions/README.md"
MAIN = "19cf7caeca5fe41788a93a7069b1444061490a49"


@dataclass(frozen=True)
class Choice:
    base: str
    first: str
    head: str
    path: str


CHOICES = {
    896: Choice(
        MAIN,
        "d2c27fe9671f82a5b8817edbd1c8adfcf44344b2",
        "ea8682af267875b9714c228b4846ae74bddaa636",
        "AGENTS.md",
    ),
    933: Choice(
        MAIN,
        "aca80abbeea527bf3777dd4d3e0a17a428ea8b62",
        "02f17fa52c7ab260da8dae5c5aa442ad27a17aff",
        "frontend/src/features/run-guided/GuidedRun.pauseNewBuys.test.tsx",
    ),
    900: Choice(
        "02f17fa52c7ab260da8dae5c5aa442ad27a17aff",
        "fd63c150fef8d330f9aea28a40141693056d9bc9",
        "5197a53aec1db6ea4d348ba6f0ef2153fecb31a3",
        ".github/workflows/ci.yml",
    ),
    903: Choice(
        "ea8682af267875b9714c228b4846ae74bddaa636",
        "d1a72978c634f450b92daef0744753ec6bcca075",
        "8460f6879d6da608038099123e47bdd08b8b58ba",
        ".github/pull_request_template.md",
    ),
}


def inventory(rows):
    branches = {}
    heads = {}
    for row in rows:
        if row["state"] != "OPEN" or not row["headRefName"].startswith("n1/"):
            continue
        n, name, oid = row["number"], row["headRefName"], row["headRefOid"]
        if type(n) is not int or n < 1 or n in heads or name in branches or not re.fullmatch("[0-9a-f]{40}", oid):
            raise ValueError("Invalid or duplicate PR identity")
        branches[name] = n
        heads[n] = oid, row["baseRefName"]
    if any(base != "main" and base not in branches for _, base in heads.values()):
        raise ValueError("Missing stack base")
    return {n: (oid, branches.get(base)) for n, (oid, base) in heads.items()}


def pause_copies(heads):
    """Include identical corrective patches carried across independently failing stacks."""
    if 933 not in heads:
        return set()
    path = CHOICES[933].path
    canonical = git("rev-parse", f"{heads[933][0]}:{path}")
    return {n for n, (sha, _) in heads.items() if n != 933 and git("rev-parse", f"{sha}:{path}") == canonical}


def affected(heads, parents, number, first, mirrors=()):
    # Propagate both historical Git edges and declared PR bases. A lower
    # branch can move before a child picks up its new head.
    reached = {first, *(heads[n][0] for n in mirrors)}
    changed = set()
    while True:
        before = len(reached), len(changed)
        for sha, ancestors in parents.items():
            if reached.intersection(ancestors):
                reached.add(sha)
        for n, (sha, base) in heads.items():
            if sha in reached or base in changed:
                reached.add(sha)
                changed.add(n)
        if before == (len(reached), len(changed)):
            break
    if number not in changed:
        raise ValueError("First decision revision is missing")
    return sorted(changed - {number})


def check_patch(choice, patch, source):
    lines = patch.splitlines()
    if lines[:2] != ["--- a/" + choice.path, "+++ b/" + choice.path] or len(lines) < 4:
        raise ValueError("Unexpected decision path")
    header = re.fullmatch(r"@@ -(\d+),(\d+) \+(\d+),(\d+) @@", lines[2])
    if not header or any(not line.startswith((" ", "+")) for line in lines[3:]):
        raise ValueError("Expected one additive hunk")
    start, count, new_start, new_count = map(int, header.groups())
    context = [line[1:] for line in lines[3:] if line.startswith(" ")]
    if (
        start != new_start
        or start < 1
        or count != len(context)
        or not count
        or new_count != len(lines[3:])
        or new_count <= count
        or context != source.splitlines()[start - 1 : start - 1 + count]
    ):
        raise ValueError("Hunk disagrees with its source revision")


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, encoding="utf-8").strip()


def render(rows):
    heads = inventory(rows)
    if git("rev-parse", "--is-shallow-repository") != "false":
        raise ValueError("Refresh from a full clone")
    graph = git("rev-list", "--parents", "--reverse", "--topo-order", *(oid for oid, _ in heads.values()), "^" + MAIN)
    parents = {sha: rest for sha, *rest in (line.split() for line in graph.splitlines())}
    text = NOTES.read_text(encoding="utf-8")
    patches = re.findall(r"^```diff\n(.*?)^```$", text, re.DOTALL | re.MULTILINE)
    digest = hashlib.sha256(json.dumps(heads, sort_keys=True).encode()).hexdigest()
    result = [
        "# Rebase impact by owner decision",
        "",
        f"Snapshot of {len(heads)} open PRs. The SHA-256 of the numbers, heads and bases is `{digest}`.",
        "",
        "Each list excludes the edited PR itself. It follows current PR bases, earlier revisions and secondary Git",
        "parents. #933 includes copies of its exact regression on independent stacks. Use batch order for landing. Combine lists for simultaneous edits and recheck each",
        "new head once. Refresh before acting on a newer stack. [Options and reproduction](README.md).",
    ]
    for (number, choice), patch in zip(CHOICES.items(), patches, strict=True):
        sha, base = heads[number]
        if sha != choice.head or (heads[base][0] if base else MAIN) != choice.base:
            raise ValueError(f"Refresh the decision and diff for #{number}")
        check_patch(choice, patch, git("show", f"{choice.head}:{choice.path}"))
        copies = pause_copies(heads) if number == 933 else ()
        ids = affected(heads, parents, number, choice.first, copies)
        result.extend(["", f"## {number}", "", f"{len(ids)} downstream PRs", "", "```text"])
        for offset in range(0, len(ids), 10):
            result.append(" ".join(f"#{n}" for n in ids[offset : offset + 10]))
        result.append("```")
    return "\n".join(result) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inventory", type=Path)
    args = parser.parse_args()
    print(render(json.loads(args.inventory.read_text(encoding="utf-8"))), end="")
