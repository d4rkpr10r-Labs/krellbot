"""Local moderator utilities for the two explanation studies. See docs/n1/studies/README.md."""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path
from statistics import median

from scripts import competitive_trial, comprehension

KITS = {"comprehension": comprehension, "competitive": competitive_trial}
SCORES = ("protocol", "code", "step", "task", "elapsed_ms", "unaided", "part1", "part2", "part3")
KEYS = (
    "protocol",
    "task",
    "version",
    "start",
    "result_sha256",
    "decision",
    "execution",
    "consequence",
    "lawful",
    "checked",
)


def task_name(kit, task):
    return "/".join(task) if kit is competitive_trial else task


def tasks(kit):
    names = {task_name(kit, task) for code in kit.CODES for task in kit.order(code)}
    if kit is competitive_trial:
        return sorted(f"{name}/{form}" for name in names for form in ("A", "B"))
    return sorted(names)


def sheet(output, kit, rows=()):
    grades = {
        (row["code"], task_name(kit, task)): grade
        for row in rows
        for task, grade in zip(kit.order(row["code"]), row["attempts"], strict=True)
    }
    writer = csv.writer(output)
    writer.writerow(SCORES)
    for code in kit.CODES:
        for step, task in enumerate(kit.order(code), start=1):
            name = task_name(kit, task)
            grade = grades.get((code, name))
            marks = [""] * 5
            if grade:
                marks = [grade["elapsed_ms"], *("yes" if v else "no" for v in [grade["unaided"], *grade["parts"]])]
            writer.writerow([kit.VERSION, code, step, name, *marks])


def prepare(root, kit):
    root.mkdir(mode=0o700)
    with (root / "scores.csv").open("x", newline="", encoding="utf-8") as out:
        sheet(out, kit)
    if kit is competitive_trial:
        kit.start_setup(root)
    with (root / "keys.csv").open("x", newline="", encoding="utf-8") as out:
        writer = csv.writer(out)
        writer.writerow(KEYS)
        for task in tasks(kit):
            writer.writerow([kit.VERSION, task, *([""] * (len(KEYS) - 2))])


def check_keys(root, kit):
    path = root / "keys.csv"
    if path.is_symlink() or not path.is_file():
        raise ValueError("Expected a local key sheet.")
    with path.open(newline="", encoding="utf-8-sig") as source:
        data = csv.reader(source, strict=True)
        if next(data, None) != list(KEYS):
            raise ValueError("Restore the original key columns.")
        digests = {}
        for expected in tasks(kit):
            row = next(data, [])
            if (
                len(row) != len(KEYS)
                or row[:2] != [kit.VERSION, expected]
                or any(not value.strip() for value in row)
                or not re.fullmatch("[a-fA-F0-9]{64}", row[4])
                or row[-2:] != ["yes", "yes"]
            ):
                raise ValueError(f"Check the case, version, evidence hash, permissions and key for {expected}.")
            digests[expected] = row[4].lower()
        if next(data, None) is not None:
            raise ValueError("Unexpected key rows.")
        if kit is competitive_trial:
            for key, digest in digests.items():
                if key.endswith("/A") and digest == digests[key[:-1] + "B"]:
                    raise ValueError("Use distinct native results for forms A and B.")


def setup_fingerprint(root):
    path = root / competitive_trial.SETUP
    if path.is_symlink() or not path.is_file():
        raise ValueError("Expected a local competitive study setup.")
    return comprehension.digest(competitive_trial.load_setup(root))


def load(root, kit):
    names = {f"{code}.json" for code in kit.CODES}
    setup_digest = None
    if kit is competitive_trial:
        names.add(kit.SETUP)
        setup_digest = setup_fingerprint(root)
    if {p.name for p in root.glob("*.json")} != names:
        raise ValueError(f"Require exactly {len(kit.CODES)} session files. Missing sessions prevent a result.")
    rows = []
    for code in kit.CODES:
        path = root / f"{code}.json"
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Expected a local file for {code}.")
        row = comprehension.read(path)
        if kit is competitive_trial:
            kit.validate(row, code, setup_digest)
        else:
            kit.validate(row, code)
        rows.append(row)
    return rows


def analyse(kit, rows):
    result = {"protocol": kit.VERSION, "n": len(rows)}
    if kit is comprehension:
        result["paths"] = {}
        result["counts"] = {}
        result["venue_first"] = dict.fromkeys(kit.PATHS, 0)
        for row in rows:
            first = next(path for path in kit.order(row["code"]) if path != "spot")
            result["venue_first"][first] += 1
        for path in kit.PATHS:
            group = [a for row in rows for a in row["attempts"] if a["path"] == path]
            result["counts"][path] = sum(kit.succeeded(a) for a in group)
            observed = [a["elapsed_ms"] for a in group if a["elapsed_ms"] is not None]
            result["paths"][path] = {
                "observed_median_ms": median(observed) if observed else None,
                "at_or_over_5_minutes": sum(elapsed >= 300_000 for elapsed in observed),
                "mistimed": len(group) - len(observed),
                "assisted": sum(not a["unaided"] for a in group),
                "unaided_correct_parts": [sum(a["unaided"] and a["parts"][i] for a in group) for i in range(3)],
            }
        result["passed"] = all(value >= 8 for value in result["counts"].values())
        return result

    result["comparisons"] = {}
    for slot in kit.SLOTS:
        pairs = [
            tuple(
                next(a for a in row["attempts"] if (a["slot"], a["tool"]) == (slot, tool))
                for tool in ("krellbot", "competitor")
            )
            for row in rows
        ]
        our, their = zip(*pairs, strict=True)
        pair = kit.compare(our, their)
        both = [(k, c) for k, c in pairs if kit.correct(k) and kit.correct(c)]
        full = pair["medians"]
        matched = tuple(kit.twice_median(kit.counted_ms(row[i]) for row in both) for i in (0, 1)) if both else None
        result["comparisons"][slot] = {
            "full_medians_ms": [value / 2 for value in full],
            "full_reduction_pct": 100 * (1 - full[0] / full[1]),
            "both_correct": len(both),
            "both_correct_medians_ms": [value / 2 for value in matched] if matched else None,
            "both_correct_reduction_pct": 100 * (1 - matched[0] / matched[1]) if matched else None,
            "correct": pair["correct"],
            "parts": pair["parts"],
            "protocol_passed": pair["met"],
            "passed": bool(pair["met"] and matched and 4 * matched[0] <= 3 * matched[1]),
        }
    result["protocol_passed"] = all(pair["protocol_passed"] for pair in result["comparisons"].values())
    result["passed"] = all(pair["passed"] for pair in result["comparisons"].values())
    return result


def rehearse():
    # Exercise both v1 scorers in memory, without emitting sessions or an observed verdict.
    for kit in KITS.values():
        rows = []
        for code in kit.CODES:
            attempts = []
            for task in kit.order(code):
                attempt = {"elapsed_ms": 1000, "unaided": True, "parts": [True] * 3}
                if kit is competitive_trial:
                    attempt["slot"], attempt["tool"] = task
                    if attempt["tool"] == "krellbot":
                        attempt["elapsed_ms"] = 750
                else:
                    attempt["path"] = task
                attempts.append(attempt)
            rows.append({"code": code, "attempts": attempts})
        if not analyse(kit, rows)["passed"]:
            raise ValueError("Unexpected synthetic result at full accuracy.")
        for row in rows:
            for attempt in row["attempts"]:
                if kit is comprehension:
                    attempt["elapsed_ms"] = 300_000
                elif attempt["tool"] == "krellbot":
                    attempt["elapsed_ms"] = 751
        if analyse(kit, rows)["passed"]:
            raise ValueError("Unexpected synthetic result outside the timing threshold.")
    print("Checked both schedules and timing boundaries with synthetic data. 0 participants. No study result.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("dry-run")
    for name in ("prepare", "check", "collect", "report"):
        cmd = commands.add_parser(name, allow_abbrev=False)
        cmd.add_argument("study", choices=KITS)
        cmd.add_argument("directory", type=Path)
        if name == "collect":
            cmd.add_argument("code", choices=competitive_trial.CODES)
        if name == "report":
            cmd.add_argument(
                "--verified", action="store_true", required=True, help="I verified real consented sessions"
            )
            cmd.add_argument("--sheet", action="store_true", help="Print the private scoring CSV instead of aggregates")
    args = parser.parse_args(argv)
    try:
        if args.action == "dry-run":
            return rehearse()
        kit = KITS[args.study]
        root = args.directory.resolve()
        if root.is_relative_to(Path(__file__).resolve().parents[1]):
            raise ValueError("Keep study files outside the checkout.")
        if args.action == "prepare":
            return prepare(root, kit)
        check_keys(root, kit)
        if args.action == "check":
            if kit is competitive_trial:
                setup_fingerprint(root)
            print("Key sheet complete. Verify the native evidence and permissions in person.")
        elif args.action == "collect":
            if args.code not in kit.CODES:
                raise ValueError("Choose a participant code from this study's private sheet.")
            dest = root / f"{args.code}.json"
            if dest.exists() or dest.is_symlink():
                raise ValueError("This session already exists. Do not repeat or replace an attempt.")
            kit.collect(args.code, root)
        else:
            rows = load(root, kit)
            result = analyse(kit, rows)
            if args.sheet:
                sheet(sys.stdout, kit, rows)
            else:
                print(json.dumps(result, indent=2, allow_nan=False))
    except (KeyboardInterrupt, EOFError):
        parser.exit(1, "Interrupted. Remove any partial local output. Do not repeat a timed attempt.\n")
    except (OSError, csv.Error, UnicodeError, json.JSONDecodeError, OverflowError, RecursionError):
        parser.exit(1, "Check the private directory, encoding, session data and key format.\n")
    except ValueError as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
