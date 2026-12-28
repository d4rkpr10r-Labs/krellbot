"""Render a daily snapshot from GitHub PR metadata and the checked-in acceptance ledger."""

import argparse
import datetime
import json
import re
from pathlib import Path

if __package__:
    from .n1_waves import item_for_branch
else:
    from n1_waves import item_for_branch

ROOT = Path(__file__).resolve().parents[1]
REPO = "https://github.com/d4rkpr10r-Labs/krellbot"
BASELINE = (
    "19cf7ca · 29.428 s visible result, 591/313 ms bottom/middle. "
    "ETH index 10, two erroneous frozen fills. 335 Python and seven browser checks passed."
)


def update_trace(text, pulls):
    """Update only individual PR cells. Never infer parent completion or erase evidence."""
    rows = {}
    slices = {}
    planned = set(re.findall(r"^\| ([A-Z]-\d\d[a-z]?) \|", text, re.MULTILINE))
    for pr in sorted(pulls, key=lambda pr: pr["number"]):
        item = item_for_branch(pr["headRefName"])
        if not item:
            continue
        state = {"MERGED": "Merged", "CLOSED": "Closed unmerged", "OPEN": "Draft" if pr["isDraft"] else "In review"}[
            pr["state"]
        ]
        if item in planned:
            rows.setdefault(item, []).append((state, pr["number"]))
        elif item[:-1] in planned and item[-1].islower():
            slices.setdefault(item[:-1], []).append((item, pr["number"]))
    out = []
    for line in text.splitlines():
        cells = line.split(" | ")
        parent = cells[0].removeprefix("| ")
        if len(cells) == 5 and (parent in rows or parent in slices):
            items = rows.get(parent, [])
            if items:
                # A later PR cannot undo a landing. The snapshot lists each PR's own state.
                cells[3] = "Merged" if any(state == "Merged" for state, _ in items) else items[-1][0]
            evidence = cells[4].removesuffix(" |")
            for _, number in items:
                link = f"[#{number}]({REPO}/pull/{number})"
                if link not in evidence:
                    evidence += " · " + link
            for item, number in slices.get(parent, []):
                link = f"[{item} #{number}]({REPO}/pull/{number})"
                if link not in evidence:
                    evidence += " · " + link
            cells[4] = evidence + " |"
        out.append(" | ".join(cells))
    return "\n".join(out) + "\n"


def render(pulls, date, blockers, benchmarks, root=ROOT, waiting=(), decisions=(), *, deferred=None):
    folder = root / "docs/n1"
    trace = (folder / "TRACEABILITY.md").read_text(encoding="utf-8")
    ledger = ((folder / "DEFERRED.md").read_text(encoding="utf-8") if deferred is None else deferred).strip()
    if not isinstance(pulls, list):
        raise TypeError("Expected a list of pull requests")
    lines = [
        "# n+1 status",
        "",
        f"{date} · [Traceability](TRACEABILITY.md) · [Acceptance](PLAN.md)",
        "",
        "## Pull requests",
        "",
        "| Item | PR | Status |",
        "| --- | --- | --- |",
    ]
    lanes = set()
    for row in sorted(pulls, key=lambda pr: pr["number"]):
        item = item_for_branch(row["headRefName"])
        if not item:
            continue
        state = {
            "MERGED": "Merged",
            "CLOSED": "Closed unmerged",
            "OPEN": "Draft" if row["isDraft"] else "In review",
        }.get(row["state"])
        number = row["number"]
        if not state or type(number) is not int or number < 1:
            raise ValueError("Invalid PR state or number")
        lanes.add(item[0])
        lines.append(f"| {item} | [#{number}]({REPO}/pull/{number}) | {state} |")
    lines.extend(["", "## Appendix A", "", "| Dimension | Status |", "| --- | --- |"])
    table = trace.split("## Appendix A")[1].split("## Roadmap")[0]
    dimensions = [line.strip("| ").split(" | ") for line in table.splitlines() if line.startswith("| ")][2:]
    if len(dimensions) != 13:
        raise ValueError("Expected 13 Delta rows")
    for name, owners, status in dimensions:
        active = lanes.intersection(owners.split(", ")) - {"F"}
        if status.startswith("Met with evidence ") and "](" in status:
            progress = "met with evidence " + status.removeprefix("Met with evidence ")
        else:
            progress = "in progress" if active else "not started"
        lines.append(f"| {name} | {progress} |")
    lines.extend(["", "## Decision records", ""])
    for file in sorted((root / "docs/adr").glob("[0-9][0-9][0-9][0-9]-*.md")):
        if int(file.name[:4]) >= 6:
            lines.append(f"- [{file.stem}](../adr/{file.name})")
    lines.extend(f"- {decision}" for decision in decisions)
    lines.extend(["", "## Waiting on Joe", ""])
    lines.extend(f"- {note}" for note in waiting or ["None reported."])
    lines.extend(
        ["", "## Deferred ledger", "", ledger or "No entries awaiting Joe.", "", "## Appendix E", "", BASELINE, ""]
    )
    lines.extend(f"- {note}" for note in benchmarks or ["No matched delta supplied."])
    lines.extend(["", "## Blockers and parallel work", ""])
    lines.extend(f"- {note}" for note in blockers or ["None reported."])
    return "\n".join(lines) + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--date", required=True, type=datetime.date.fromisoformat)
    parser.add_argument("--blocker", action="append", default=[])
    parser.add_argument("--benchmark", action="append", default=[])
    parser.add_argument("--waiting", action="append", default=[])
    parser.add_argument("--decision", action="append", default=[])
    parser.add_argument("--update-trace", action="store_true")
    args = parser.parse_args()
    pulls = json.loads(args.snapshot.read_text(encoding="utf-8"))
    content = render(pulls, args.date, args.blocker, args.benchmark, waiting=args.waiting, decisions=args.decision)
    if args.update_trace:
        trace = ROOT / "docs/n1/TRACEABILITY.md"
        trace.write_text(update_trace(trace.read_text(encoding="utf-8"), pulls), encoding="utf-8")
    (ROOT / "docs/n1/STATUS.md").write_text(content, encoding="utf-8")


if __name__ == "__main__":
    main()
