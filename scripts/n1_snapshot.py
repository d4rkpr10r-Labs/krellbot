"""Build a coherent repo and issue snapshot from one inventory. Never publish or change a PR."""

import argparse
import datetime
import json
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

from scripts import n1_release, n1_status, n1_waves
from scripts.n1_waves import N1, REPO, ROOT, revision

ADR = re.compile(r"docs/adr/([0-9]{4}-[a-z0-9-]+)\.md")


def revision_links(text, ref):
    if not re.fullmatch(r"(?:main|[0-9a-f]{40}|n1/[A-Z]-\d\d[a-z]?-[a-z0-9-]+)", ref):
        raise ValueError("Invalid reporting revision")
    base = f"{REPO}/blob/{ref}/docs/"
    return re.sub(
        r"\]\((?:(\.\./adr/)|(?=(?:[A-Z_]+|waves/[0-3]|reviews/(?:[0-9]{2}|README))\.md\)))",
        lambda match: "](" + base + ("adr/" if match[1] else "n1/"),
        text,
    )


def review_navigation(status, count):
    if type(count) is not int or not 0 <= count < 100:
        raise ValueError("Invalid page count")
    start = status.index("## Waiting on Joe")
    end = status.index("## Deferred ledger", start)
    actions = status[start:end]
    links = " · ".join(f"[{i:02}](reviews/{i:02}.md)" for i in range(1, count + 1))
    nav = f"## [Review batches](reviews/README.md)\n\n{links}\n\n" if count else ""
    return (status[:start] + status[end:]).replace("## Pull requests", actions + nav + "## Pull requests", 1)


def issue_body(status, ref):
    """Keep PR numbers, ADR names, evidence and owner requests within the issue size limit."""
    body = revision_links("[Full snapshot](STATUS.md)\n\n" + status, ref)
    if len(body) > 64000:
        body = re.sub(rf"\[(#\d+)\]\({re.escape(REPO)}/pull/\d+\)", r"\1", body)
        body = re.sub(r"\[([0-9]{4}-[a-z0-9-]+)\]\(https://[^)]+\)", r"\1", body)
    if len(body) > 64000:
        heading = "## Blockers and parallel work\n"
        top, marker, notes = body.partition(heading)
        retained = []
        notice = "\n\nSee the full snapshot above for the remaining operational history.\n"
        budget = 64000 - len(top + marker + notice)
        for line in notes.splitlines(keepends=True):
            if len(line) > budget:
                break
            retained.append(line)
            budget -= len(line)
        body = top + marker + "".join(retained) + notice
    if len(body) > 64000:
        raise ValueError("Issue would omit required evidence")
    return body


def _decisions(rows, paths):
    known = {p.stem for p in (ROOT / "docs/adr").glob("*.md")}
    for row in sorted(rows, key=lambda p: p["number"]):
        if row["state"] == "CLOSED":
            continue
        sha = revision(row["headRefOid"])
        for path in sorted(paths(sha)):
            match = ADR.fullmatch(path)
            if match and match[1] not in known:
                known.add(match[1])
                yield f"[{match[1]}]({REPO}/blob/{sha}/{path}) · #{row['number']}"


def compose(rows, main, date, notes, compare, on_main, present, paths, *, changed=None):
    """Holding all output in memory lets checks finish before any file changes."""
    waves = n1_waves.render(
        n1_waves.backlog(),
        rows,
        json.loads((N1 / "waves/evidence.json").read_text(encoding="utf-8")),
        main,
        date,
        on_main,
        present,
        changed if changed is not None else lambda _sha, _path: False,
    )
    items = {}
    for wave in waves.values():
        for key, state in re.findall(r"^\| \[([A-Z]-\d\d[a-z]?)\].*? \| ([^|]+) \|", wave, re.MULTILINE):
            if state == "Missing primary":
                raise ValueError(f"Missing primary {key}. Check the inventory and replacement evidence.")
            items[key] = state
    if len(items) != 107:
        raise ValueError("Incomplete wave coverage")
    # Only current heads and main enter the release comparison. Keep closed
    # revisions in the historical links, never as a replacement's current status.
    current = [row for row in rows if row["state"] != "CLOSED"]
    boundary = compare(current, main)
    trace = n1_status.update_trace((N1 / "TRACEABILITY.md").read_text(encoding="utf-8"), rows)
    trace = n1_status.update_trace(trace, current)
    lines = []
    for line in trace.splitlines():
        cells = line.split(" | ")
        item = cells[0].removeprefix("| ")
        if item in items:
            if items[item] == "Off main" or items[item] == "Probe absent on main":
                cells[3] = items[item]
            elif cells[3] == "Merged" and items[item] != "Landed":
                cells[3] = "Merged · parent in flight"
            line = " | ".join(cells)
        if item == "Funded operations":
            line = " | ".join([*cells[:2], "[Checked revisions](PAPER_BOUNDARY.md) |"])
        lines.append(line)

    status = n1_status.render(
        rows,
        date,
        notes["blocker"],
        notes["benchmark"],
        waiting=notes["waiting"],
        decisions=_decisions(rows, paths),
        deferred=notes.get("deferred", ""),
    )
    summary = Counter(items.values())
    counts = Counter(("draft" if p["isDraft"] else "review") if p["state"] == "OPEN" else p["state"] for p in rows)
    intro = (
        f"{len(rows)} PRs opened · {counts['MERGED']} merged · {counts['review']} in review · "
        f"{counts['draft']} draft{'s' if counts['draft'] != 1 else ''}"
        + (f" · {counts['CLOSED']} closed unmerged" if counts["CLOSED"] else "")
        + ".\n\n"
        + " · ".join(f"{count} {key.lower()}" for key, count in sorted(summary.items()))
        + " across 107 plan items. Landing alone does not establish acceptance.\n\n"
        + " · ".join(f"[Wave {i}](waves/{i}.md)" for i in sorted(waves))
    )
    status = status.replace("## Pull requests\n", f"## Pull requests\n\n{intro}\n")
    if "review_batches" in notes:
        status = review_navigation(status, notes["review_batches"])
    count = counts["review"] + counts["draft"]
    status = re.sub(
        r"^\| Funded operations \| .* \|$",
        f"| Funded operations | met with evidence · [main and {count} open heads](PAPER_BOUNDARY.md) |",
        status,
        flags=re.MULTILINE,
    )
    return {
        "TRACEABILITY.md": "\n".join(lines) + "\n",
        "STATUS.md": status,
        "PAPER_BOUNDARY.md": boundary,
        **{f"waves/{i}.md": report for i, report in waves.items()},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--date", required=True, type=datetime.date.fromisoformat)
    parser.add_argument("--notes", type=Path, required=True)
    parser.add_argument("--ref", required=True)
    args = parser.parse_args()
    inventory = json.loads(args.snapshot.read_text(encoding="utf-8"))
    notes = json.loads(args.notes.read_text(encoding="utf-8"))
    notes.setdefault("deferred", (N1 / "DEFERRED.md").read_text(encoding="utf-8"))
    tip = revision(n1_release.git("rev-parse", "--verify", "refs/remotes/origin/main^{commit}").decode().strip())

    def on_main(sha):
        result = n1_waves.git("merge-base", "--is-ancestor", sha, tip)
        if result.returncode not in (0, 1):
            result.check_returncode()
        return result.returncode == 0

    @lru_cache(maxsize=1024)
    def read(sha, path):
        return n1_release.git("cat-file", "blob", f"{sha}:{path}")

    def present(sha, path):
        return n1_waves.git("cat-file", "-t", f"{sha}:{path}").stdout.strip() == "blob"

    def decisions(sha):
        return n1_release.git("ls-tree", "-r", "--name-only", sha, "docs/adr").decode().splitlines()

    files = compose(
        inventory,
        tip,
        args.date,
        notes,
        lambda prs, main: n1_release.current_report(prs, main, read),
        on_main,
        present,
        decisions,
        changed=n1_waves.changed,
    )
    body = issue_body(files["STATUS.md"], args.ref)
    for name, text in files.items():
        (N1 / name).write_text(text, encoding="utf-8")
    print(body, end="")


if __name__ == "__main__":
    main()
