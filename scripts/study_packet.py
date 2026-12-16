"""Local moderator utilities for the two explanation studies. See docs/n1/studies/README.md."""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from hashlib import sha256
from pathlib import Path
from statistics import median

from scripts import competitive_trial, comprehension

KITS = {"comprehension": comprehension, "competitive": competitive_trial}
CODES = comprehension.CODES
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


def tasks(kit):
    return sorted({path for code in CODES for path in kit.order(code)})


def sheet(output, kit, rows=()):
    grades = {(row["code"], task["path"]): task for row in rows for task in row["attempts"]}
    writer = csv.writer(output)
    writer.writerow(SCORES)
    for code in CODES:
        for step, path in enumerate(kit.order(code), start=1):
            task = grades.get((code, path))
            marks = [""] * 5
            if task:
                marks = [task["elapsed_ms"], *("yes" if v else "no" for v in [task["unaided"], *task["parts"]])]
            writer.writerow([kit.VERSION, code, step, path, *marks])


def prepare(root, kit):
    root.mkdir(mode=0o700)
    with (root / "scores.csv").open("x", newline="", encoding="utf-8") as out:
        sheet(out, kit)
    with (root / "keys.csv").open("x", newline="", encoding="utf-8") as out:
        writer = csv.writer(out)
        writer.writerow(KEYS)
        for task in tasks(kit):
            writer.writerow([kit.VERSION, task, *([""] * (len(KEYS) - 2))])


def single_file(path):
    return not path.is_symlink() and path.is_file() and path.stat().st_nlink == 1


def capture_digest(path):
    if not single_file(path) or not path.stat().st_size:
        raise ValueError("Supply an unlinked, nonempty evidence file per key row.")
    digest = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def preflight(root, kit, *, report, legacy=False):
    rows = check_keys(root, kit)
    directory = root / "evidence"
    if directory.is_symlink():
        raise ValueError("Keep evidence in a private local directory.")
    mode = "key-sheet"
    if directory.exists():
        names = [f"{i:02d}" for i in range(1, len(rows) + 1)]
        if not directory.is_dir() or {entry.name for entry in directory.iterdir()} != set(names):
            raise ValueError("Match the numbered evidence files to the original key rows.")
        for name, row in zip(names, rows, strict=True):
            if capture_digest(directory / name) != row[4].lower():
                raise ValueError(f"Evidence does not match reviewed row {name}.")
        mode = "native-files"

    protocol = {
        "format": "private-study-v1",
        "mode": mode,
        "keys": rows,
        "assignments": {code: kit.order(code) for code in CODES},
        "cards": {task: kit.card(task) for task in tasks(kit)},
    }
    identity = sha256(json.dumps(protocol, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    frozen = root / ".study-protocol"
    marker = frozen / "identity.sha256"
    receipt = root / "protocol.txt"
    summary = f"{kit.VERSION}\n{mode}\nSHA-256 {identity}\n".encode()
    if frozen.is_symlink() or receipt.is_symlink():
        raise ValueError("Keep the protocol marker in the original directory.")
    if legacy and (not report or frozen.exists() or receipt.exists() or directory.exists()):
        raise ValueError("Legacy reporting requires an original v1 cohort without protocol or evidence files.")
    if frozen.exists() or receipt.exists():
        if (
            not single_file(marker)
            or marker.read_bytes() != identity.encode()
            or not single_file(receipt)
            or receipt.read_bytes() != summary
        ):
            raise ValueError("The protocol changed or its original check is missing. Withhold this cohort.")
    elif report:
        if not legacy:
            raise ValueError("Missing the original protocol check. Withhold this cohort.")
        # Existing v1 records have no pre-session digest. Never issue one retroactively.
        return "manual-v1"
    else:
        if any(root.glob("*.json")):
            raise ValueError("Freeze the protocol before collecting any sessions.")
        frozen.mkdir(mode=0o700)
        with marker.open("xb") as dest:
            dest.write(identity.encode())
        # A visible receipt detects incomplete copies that omit hidden folders.
        with receipt.open("xb") as dest:
            dest.write(summary)
    return mode


def check_keys(root, kit):
    path = root / "keys.csv"
    if not single_file(path):
        raise ValueError("Expected a local key sheet.")
    with path.open(newline="", encoding="utf-8-sig") as source:
        data = csv.reader(source, strict=True)
        if next(data, None) != list(KEYS):
            raise ValueError("Restore the original key columns.")
        rows = []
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
            rows.append(row)
            digests[expected] = row[4].lower()
        if next(data, None) is not None:
            raise ValueError("Unexpected key rows.")
        if kit is competitive_trial:
            for key, digest in digests.items():
                if key.endswith("/A") and digest == digests[key[:-1] + "B"]:
                    raise ValueError("Use distinct native results for forms A and B.")
        return rows


def load(root, kit):
    if {p.name for p in root.glob("*.json")} != {f"{code}.json" for code in CODES}:
        raise ValueError("Require exactly P01.json through P10.json. Missing sessions prevent a result.")
    rows = []
    for code in CODES:
        path = root / f"{code}.json"
        if not single_file(path):
            raise ValueError(f"Expected a local file for {code}.")
        row = comprehension.read(path)
        comprehension.validate(row, version=kit.VERSION, sequence=kit.order)
        if row["code"] != code:
            raise ValueError(f"Session code must match {code}.")
        rows.append(row)
    return rows


def analyse(kit, rows):
    result = kit.score(rows)
    result["protocol"] = kit.VERSION
    result["n"] = len(rows)
    if kit is comprehension:
        result["paths"] = {}
        for path in comprehension.PATHS:
            group = [a for row in rows for a in row["attempts"] if a["path"] == path]
            result["paths"][path] = {
                "median_ms": median(a["elapsed_ms"] for a in group),
                "at_or_over_5_minutes": sum(a["elapsed_ms"] >= 300_000 for a in group),
                "assisted": sum(not a["unaided"] for a in group),
                "unaided_correct_parts": [sum(a["unaided"] and a["parts"][i] for a in group) for i in range(3)],
            }
    else:
        for pair in result["comparisons"].values():
            full = pair["krellbot"]["median_ms"], pair["competitor"]["median_ms"]
            paired = pair["paired_correct_medians_ms"]
            pair["full_reduction_pct"] = 100 * (1 - full[0] / full[1])
            pair["both_correct_reduction_pct"] = 100 * (1 - paired[0] / paired[1]) if paired else None
    return result


def rehearse():
    # Exercise both v1 scorers entirely in memory. Never emit attempts or an observed verdict.
    for kit in KITS.values():
        rows = [
            {
                "protocol": kit.VERSION,
                "code": code,
                "consented": True,
                "attempts": [
                    {
                        "path": path,
                        "elapsed_ms": 750 if "/krellbot/" in path else 1000,
                        "unaided": True,
                        "parts": [True] * 3,
                    }
                    for path in kit.order(code)
                ],
            }
            for code in CODES
        ]
        if not analyse(kit, rows)["passed"]:
            raise ValueError("Unexpected synthetic result at full accuracy.")
        for row in rows:
            for attempt in row["attempts"]:
                if kit is comprehension:
                    attempt["elapsed_ms"] = 300_000
                elif "/krellbot/" in attempt["path"]:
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
            cmd.add_argument("code", choices=CODES)
        if name == "report":
            cmd.add_argument(
                "--verified", action="store_true", required=True, help="I verified real consented sessions"
            )
            cmd.add_argument(
                "--legacy-v1",
                action="store_true",
                help="I verified these sessions predate protocol freezing. Never use for damaged copies.",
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
        mode = preflight(root, kit, report=args.action == "report", legacy=args.action == "report" and args.legacy_v1)
        if args.action == "check":
            print(f"Frozen protocol checked ({mode}). Verify the native evidence and permissions in person.")
        elif args.action == "collect":
            dest = root / f"{args.code}.json"
            if dest.exists() or dest.is_symlink():
                raise ValueError("This session already exists. Do not repeat or replace an attempt.")
            kit.collect(args.code, dest)
        else:
            rows = load(root, kit)
            result = analyse(kit, rows)
            result["preflight"] = mode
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
