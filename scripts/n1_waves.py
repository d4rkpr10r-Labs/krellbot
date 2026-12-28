"""Build per-item wave reports from GitHub metadata, fetched commits and reviewed observations."""

import argparse
import datetime
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
N1 = ROOT / "docs/n1"
REPO = "https://github.com/d4rkpr10r-Labs/krellbot"


def backlog():
    result = {}
    wave = None
    for line, row in enumerate((N1 / "PLAN.md").read_text(encoding="utf-8").splitlines(), 1):
        if match := re.match(r"^### Wave (\d+):", row):
            wave = int(match[1])
            result[wave] = []
        elif wave is not None and re.match(r"^\| [A-Z]-\d\d[a-z]? \|", row):
            item, title = row.strip("| ").split(" | ")[:2]
            result[wave].append((item, title, line))
    ids = [row[0] for rows in result.values() for row in rows]
    if len(ids) != 107 or len(set(ids)) != 107:
        raise ValueError("Backlog mismatch")
    return result


def item_for_branch(name):
    # This owner-requested supplement was opened under its descriptive branch name.
    if name == "n1/F-01-extent-followup":
        return "F-01b"
    match = re.fullmatch(r"n1/([A-Z]-\d\d[a-z]?)-[a-z0-9-]+", name)
    return match.group(1) if match else None


def routing(item, ids):
    if item in ids:
        return item
    if item[-1].islower() and item[:-1] in ids:
        return item[:-1]
    raise ValueError(f"Unmapped item {item}")


def revision(sha):
    if not isinstance(sha, str) or not re.fullmatch("[0-9a-f]{40}", sha):
        raise ValueError("Invalid Git object ID")
    return sha


def classify(pr, on_main):
    if pr["state"] == "MERGED":
        merged = (pr.get("mergeCommit") or {}).get("oid")
        return "Landed" if merged and on_main(revision(merged)) else "Off main"
    if pr["state"] == "OPEN":
        return "In flight"
    if pr["state"] == "CLOSED":
        return "Closed unmerged"
    raise ValueError("Invalid PR state")


def render(waves, pulls, observations, main, date, on_main, present, changed):
    groups = {row[0]: [] for rows in waves.values() for row in rows}
    if groups.keys() != observations.keys():
        raise ValueError("One observation required per plan item")
    delivered = {}
    seen = set()
    for pr in sorted(pulls, key=lambda p: p["number"]):
        item = item_for_branch(pr["headRefName"])
        if not item:
            raise ValueError("Unexpected branch in n+1 snapshot")
        number = pr["number"]
        if type(number) is not int or number < 1 or number in seen:
            raise ValueError("Invalid or duplicate PR number")
        seen.add(number)
        state = classify(pr, on_main)
        groups[routing(item, groups)].append((item, number, revision(pr["headRefOid"]), state))
        if state == "Landed":
            delivered[number] = revision(pr["mergeCommit"]["oid"])
    reports = {}
    for wave, rows in waves.items():
        lines = [
            f"# Wave {wave} delivery check",
            "",
            f"{date} · [main at {revision(main)[:8]}]({REPO}/commit/{main}) · [Acceptance ledger](../TRACEABILITY.md)",
            "",
            (
                "Landed requires the GitHub merge commit on main. A merge into a stack can remain off main. "
                "A linked probe identifies branch evidence. A probe alone cannot close a gate. "
                "Open supplements keep their parent in flight. See the PRs for commands, results and review status."
            ),
            "",
            "| Plan | Delivery | PRs | Evidence | Remaining verification |",
            "| --- | --- | --- | --- | --- |",
        ]
        for item, title, line in rows:
            entries = groups[item]
            data = observations[item]
            path = data["path"]
            if (
                not re.fullmatch(r"[A-Za-z0-9_./-]+", path)
                or any(part in ("", ".", "..") for part in path.split("/"))
                or not data["evidence"].strip()
                or any("|" in value or "\n" in value for value in data.values())
            ):
                raise ValueError(f"Invalid evidence for {item}")
            active = [(label, sha, state) for label, _, sha, state in entries if state != "Closed unmerged"]
            replacement = data.get("replacement")
            replacement_link = None
            if replacement is not None:
                if re.fullmatch(r"[1-9][0-9]{0,6}", replacement) is None:
                    raise ValueError(f"Invalid replacement for {item}")
                if any(label == item and state == "Closed unmerged" for label, _, _, state in entries):
                    number = int(replacement)
                    landed = delivered.get(number)
                    if landed is not None and present(landed, path) and changed(landed, path):
                        active.append((item, landed, "Landed"))
                        replacement_link = f"[Replacement #{number}]({REPO}/commit/{landed}) · Landed"
            if not any(label == item for label, _, _ in active):
                delivery = "Missing primary"
            elif any(state == "In flight" for _, _, state in active):
                delivery = "In flight"
            elif any(state == "Off main" for _, _, state in active):
                delivery = "Off main"
            else:
                delivery = "Landed"
            links = [f"[{label} #{n}]({REPO}/pull/{n}) · {state}" for label, n, _, state in entries]
            if replacement_link is not None:
                links.append(replacement_link)
            detail = data["evidence"]
            if active:
                # A later slice may still contain an older version of a primary check.
                sources = list(reversed(active))
                sources.sort(key=lambda row: row[0] != item)
                proof = next((sha for _, sha, _ in sources if present(sha, path)), None)
                if proof is None:
                    raise ValueError(f"Missing probe {item} {path}")
                if delivery == "Landed":
                    if present(main, path):
                        proof = main
                    else:
                        delivery = "Probe absent on main"
                detail = f"[Probe]({REPO}/blob/{proof}/{path}) · {detail}"
            else:
                detail = "No active branch evidence"
            gap = data["gap"] or "Verify on main"
            lines.append(
                f"| [{item}](../PLAN.md#L{line}) · {title} | {delivery} | {'<br>'.join(links)} | {detail} | {gap} |"
            )
        reports[wave] = "\n".join(lines) + "\n"
    return reports


def git(*args):
    return subprocess.run(["git", *args], check=False, cwd=ROOT, capture_output=True, text=True)


def changed(sha, path):
    result = git("diff", "--name-only", sha + "^", sha, "--", path)
    result.check_returncode()
    return path in result.stdout.splitlines()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--date", required=True, type=datetime.date.fromisoformat)
    args = parser.parse_args()
    commits = git("rev-parse", "--verify", "refs/remotes/origin/main^{commit}")
    commits.check_returncode()
    tip = revision(commits.stdout.strip())

    def on_main(sha):
        result = git("merge-base", "--is-ancestor", sha, tip)
        if result.returncode not in (0, 1):
            result.check_returncode()
        return result.returncode == 0

    def present(sha, path):
        return git("cat-file", "-t", f"{sha}:{path}").stdout.strip() == "blob"

    reports = render(
        backlog(),
        json.loads(args.snapshot.read_text(encoding="utf-8")),
        json.loads((N1 / "waves/evidence.json").read_text(encoding="utf-8")),
        tip,
        args.date,
        on_main,
        present,
        changed,
    )
    for wave, report in reports.items():
        (N1 / f"waves/{wave}.md").write_text(report, encoding="utf-8")


if __name__ == "__main__":
    main()
