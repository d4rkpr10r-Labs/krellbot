"""Compare the paper-only boundary in fetched Git objects without importing application code."""

import argparse
import ast
import hashlib
import json
import re
import subprocess
from functools import lru_cache
from pathlib import Path

BASE = "19cf7caeca5fe41788a93a7069b1444061490a49"
GATE = "src/krellbot/application/live_gate.py"
PROTECTED = (
    "docs/milestones/M46.md",
    "src/krellbot/release_policy.py",
    "src/krellbot/application/live_preflight.py",
    "tests/test_v096_paper_only_policy.py",
)
ROOT = Path(__file__).resolve().parents[1]
REPO = "https://github.com/d4rkpr10r-Labs/krellbot"
SHARED = {"kill_state", "engage_kill", "release_kill"}


def revision(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{40}", value):
        raise ValueError("Expected a full commit ID")
    return value


def structure(source):
    """Include definition defaults, decorators, type annotations, bodies and top-level setup."""
    names = {}
    rest = []
    for node in ast.parse(source).body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)):
            if node.name in names:
                raise ValueError(f"Duplicate definition {node.name}")
            names[node.name] = ast.dump(node)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            rest.extend(
                ("." * getattr(node, "level", 0) + (getattr(node, "module", "") or ""), item.name, item.asname)
                for item in node.names
            )
        else:
            rest.append(ast.dump(node))
    return names, rest


@lru_cache(maxsize=64)
def inspect_release(original, candidate):
    before, prior = structure(original)
    after, current = structure(candidate)
    if not before.keys() <= after.keys():
        raise ValueError("Missing original gate definition")
    extra = []
    original_items = iter(prior)
    item = next(original_items, None)
    for candidate_item in current:
        if candidate_item == item:
            item = next(original_items, None)
        else:
            extra.append(candidate_item)
    if item is not None:
        raise ValueError("Changed live gate initialization")
    if any(
        item
        not in {
            ast.dump(ast.parse("_ENTRY_LOCK = '.entry-freeze.lock'").body[0]),
            ast.dump(ast.parse("_entry_holders = threading.local()").body[0]),
            ("", "threading", None),
            ("collections.abc", "Iterator", None),
            ("contextlib", "contextmanager", None),
            ("krellbot.config", "home_file_lock", None),
        }
        for item in extra
    ):
        raise ValueError("Unhandled change at module scope")
    changes = {name for name in after if after[name] != before.get(name)}
    if changes & (before.keys() - SHARED):
        raise ValueError("Changed owner-controlled definition")
    return sorted(changes)


def snapshot_heads(rows, *, allow_closed=False):
    if not isinstance(rows, list) or not rows:
        raise ValueError("Missing PR snapshot")
    heads = {}
    seen = set()
    for row in rows:
        number = row["number"]
        if type(number) is not int or number <= 0 or number in seen:
            raise ValueError("Invalid PR number")
        seen.add(number)
        if not re.fullmatch(r"n1/[A-Z]-\d\d[a-z]?-.+", row["headRefName"]):
            raise ValueError("Unexpected branch")
        if row["state"] == "MERGED" or (allow_closed and row["state"] == "CLOSED"):
            continue
        if row["state"] != "OPEN":
            raise ValueError("Unresolved PR state")
        heads[number] = revision(row["headRefOid"])
    return heads


def report(rows, main, read):
    main = revision(main)
    heads = snapshot_heads(rows)
    ref = {path: read(BASE, path) for path in (*PROTECTED, GATE)}
    text = [
        "# Paper-only boundary at the checked revisions",
        "",
        f"[Control]({REPO}/commit/{BASE}) · [main]({REPO}/commit/{main}) · {len(heads)} open PRs.",
        "",
        (
            "Regenerate in a trusted reporting checkout. Fetch main and the PR heads, then run "
            "`python scripts/n1_release.py snapshot.json` with the same GitHub PR metadata as n1_waves.py."
        ),
        "",
        "Each listed revision has the same bytes as the control for the following files.",
        "",
        "| Path | SHA-256 |",
        "| --- | --- |",
        *(f"| [{path}]({REPO}/blob/{BASE}/{path}) | `{hashlib.sha256(ref[path]).hexdigest()}` |" for path in PROTECTED),
        "",
        (
            "The shared live_gate.py also contains paper freeze logic. Every original class and function outside "
            "kill_state, engage_kill and release_kill retains its original syntax tree. The table below identifies "
            "all new and changed definitions in each variant, including paper entry locks. These need review. "
            "This source comparison cannot qualify real trading or establish runtime behavior."
        ),
        "",
        "| Revision | Gate variant |",
        "| --- | --- |",
    ]
    variants = {}
    for number, sha in [(None, main), *sorted(heads.items())]:
        for path in PROTECTED:
            if read(sha, path) != ref[path]:
                raise ValueError(f"{path} differs on {sha}")
        data = read(sha, GATE)
        changes = inspect_release(ref[GATE], data)
        identifier = hashlib.sha256(data).hexdigest()
        variants.setdefault(identifier, (sha, changes))
        label = f"#{number}" if number else "main"
        text.append(f"| [{label} · {sha[:10]}]({REPO}/commit/{sha}) | {identifier[:12]} |")
    text.extend(["", "## Gate variants", ""])
    for digest, (sha, changes) in variants.items():
        text.append(
            f"- [{digest[:12]}]({REPO}/blob/{sha}/{GATE}) · " + (", ".join(changes) or "No changed definitions.")
        )
    return "\n".join(text) + "\n"


def current_report(rows, main, read):
    """Check the pinned release flag and record exact source variants after reviewed M46 changes."""
    main = revision(main)
    heads = snapshot_heads(rows, allow_closed=True)
    policy = "src/krellbot/release_policy.py"
    control = read(BASE, policy)
    assignments = [
        node.value
        for node in ast.parse(control).body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "PAPER_ONLY_RELEASE" for target in node.targets)
    ]
    if len(assignments) != 1 or not isinstance(assignments[0], ast.Constant) or assignments[0].value is not True:
        raise ValueError("The pinned release policy must set PAPER_ONLY_RELEASE to True")
    reference = {path: read(main, path) for path in (*PROTECTED, GATE)}
    lines = [
        "# Paper-only boundary at the checked revisions",
        "",
        f"[Historical control]({REPO}/commit/{BASE}) · [Observed main]({REPO}/commit/{main}) · {len(heads)} open PRs.",
        "",
        (
            "The release-policy file is identical to the historical control, with `PAPER_ONLY_RELEASE = True` "
            "on main and every listed head. The M46 checklist, live preflight, shared live gate and its tests "
            "have reviewed development changes since the historical control. Variants below are source "
            "differences against observed main. The table does not certify their runtime behavior or authorize trading."
        ),
        "",
        "| Revision | Changes relative to observed main |",
        "| --- | --- |",
    ]
    for number, sha in [(None, main), *sorted(heads.items())]:
        if read(sha, policy) != control:
            raise ValueError(f"{policy} differs on {sha}")
        changed = [
            f"[{path}]({REPO}/blob/{sha}/{path})"
            for path, expected in reference.items()
            if path != policy and read(sha, path) != expected
        ]
        label = f"#{number}" if number else "main"
        lines.append(f"| [{label} · {sha[:10]}]({REPO}/commit/{sha}) | {', '.join(changed) or 'Same files'} |")
    lines.extend(["", "## Observed main source digests", "", "| Path | SHA-256 |", "| --- | --- |"])
    for path, data in reference.items():
        lines.append(f"| [{path}]({REPO}/blob/{main}/{path}) | `{hashlib.sha256(data).hexdigest()}` |")
    return "\n".join(lines) + "\n"


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--current", action="store_true", help="Audit the fixed policy and inventory current variants")
    args = parser.parse_args()
    rows = json.loads(args.snapshot.read_text(encoding="utf-8"))
    tip = git("rev-parse", "--verify", "refs/remotes/origin/main^{commit}").decode().strip()

    @lru_cache(maxsize=1024)
    def read(ref, path):
        return git("cat-file", "blob", f"{ref}:{path}")

    render = current_report if args.current else report
    result = render(rows, tip, read)
    (ROOT / "docs/n1/PAPER_BOUNDARY.md").write_text(result, encoding="utf-8")


if __name__ == "__main__":
    main()
