"""Timer and scorer for the owner's ten-person first-use study (plan item C-09).

A study tool, not a Krellbot feature: standard library only, never imported by the package.
docs/n1/studies/comprehension.md is the moderator's guide and answer key.

    python scripts/comprehension.py collect P01 FOLDER   time and grade one person, save only on request
    python scripts/comprehension.py report FOLDER        score P01.json to P10.json once all ten exist
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from itertools import permutations
from pathlib import Path
from time import monotonic_ns as clock

VERSION = "comprehension-v1"
CODES = tuple(f"P{i:02}" for i in range(1, 11))
PATHS = ("spot", "kalshi", "polymarket")
TITLES = {
    "spot": "Spot (stop example)",
    "kalshi": "Kalshi (waiting example)",
    "polymarket": "Polymarket (waiting example)",
}
ORDERS = tuple(permutations(PATHS))
LIMIT_MS = 300_000  # a success needs strictly less than five minutes
NEEDED = 8  # of ten, on each path
CHECKOUT = Path(__file__).resolve().parents[1]


def order(code):
    """All six orders for P01 to P06, then four more: each path first 3 or 4 times, each venue first 5 times."""
    return ORDERS[(0, 3, 4, 1, 2, 5, 0, 3, 4, 1)[CODES.index(code)]]


def start(path):
    """What the moderator opens before showing the task. Plain ASCII, for any terminal."""
    if path == "spot":
        return "Open Workspace. The stop example must be closed."
    return "Open Run. Prediction paper runs must be closed."


def card(path):
    """The task the participant reads. Plain ASCII, for any terminal."""
    if path == "spot":
        return (
            "On this page, press 'Try a stop example'. Use only the screen and answer aloud.\n"
            "1. What happened? At the original stop distance, on which bar did each stop sell, and at what price?\n"
            "2. Why? Which prices made each stop sell when it did?\n"
            "3. Would the same inputs do it again? Choose 7 x ATR under 'Stop distance', then press\n"
            "   'Reset stop distance'. What changed, and what came back?"
        )
    return (
        "On this page, press 'Prediction paper runs', then 'Why is the paper run waiting?'.\n"
        f"Choose {path.title()} as the 'Example venue'. Press 'Replay the repeated book', then\n"
        "'Replay a later book'. Use only the screen and answer aloud.\n"
        "1. What happened after each replay? Give the remaining cash and fees.\n"
        "2. Why? Why did the first replay not fill, and why did the second one fill?\n"
        "3. Would the same inputs do it again? Press 'Restart the example' and replay both steps.\n"
        "   What came back?"
    )


def digest(row):
    body = {key: value for key, value in row.items() if key != "digest"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def validate(row, code):
    """Refuse anything but a complete, consented, unchanged session for this code and protocol."""
    if (
        not isinstance(row, dict)
        or row.keys() != {"protocol", "code", "consented", "attempts", "digest"}
        or row["protocol"] != VERSION
        or row["code"] != code
        or row["consented"] is not True
        or row["digest"] != digest(row)
        or not isinstance(row["attempts"], list)
        or [attempt.get("path") if isinstance(attempt, dict) else None for attempt in row["attempts"]]
        != list(order(code))
    ):
        raise ValueError("it is not a complete, consented and unchanged session for this code")
    for attempt in row["attempts"]:
        elapsed = attempt.get("elapsed_ms")
        if (
            attempt.keys() != {"path", "elapsed_ms", "unaided", "parts"}
            or not (elapsed is None or (type(elapsed) is int and elapsed > 0))
            or type(attempt["unaided"]) is not bool
            or not isinstance(attempt["parts"], list)
            or len(attempt["parts"]) != 3
            or not all(type(part) is bool for part in attempt["parts"])
        ):
            raise ValueError("a task has a missing or malformed time, help or grade")


def succeeded(attempt):
    elapsed = attempt["elapsed_ms"]
    return elapsed is not None and elapsed < LIMIT_MS and attempt["unaided"] and all(attempt["parts"])


def read(file):
    def unique(pairs):
        fields = dict(pairs)
        if len(fields) != len(pairs):
            raise ValueError("it repeats a field")
        return fields

    return json.loads(file.read_text(encoding="utf-8"), object_pairs_hook=unique)


def score(folder):
    """Successes per path, and how many did each venue first, once all ten sessions are saved and valid."""
    missing = [code for code in CODES if not (folder / f"{code}.json").is_file()]
    if missing:
        raise ValueError(
            f"{len(CODES) - len(missing)} of 10 sessions saved (missing {', '.join(missing)}). "
            "No result until all ten people have finished."
        )
    counts = dict.fromkeys(PATHS, 0)
    first = dict.fromkeys(PATHS, 0)
    for code in CODES:
        try:
            row = read(folder / f"{code}.json")
            validate(row, code)
        except (OSError, UnicodeDecodeError, ValueError) as err:
            raise ValueError(f"{code}.json cannot be used: {err}. No result.") from None
        for attempt in row["attempts"]:
            counts[attempt["path"]] += succeeded(attempt)
        venues = [path for path in order(code) if path != "spot"]
        first[venues[0]] += 1
    return counts, first


def confirm(question):
    while True:
        answer = input(f"{question} [yes/no] ").strip().lower()
        if answer in ("yes", "no"):
            return answer == "yes"


def clear_screen():
    """Wipe the terminal and its scrollback once a task is graded, so no grade shows above the next task.

    Grades stay visible while they are typed, so the moderator can still see and correct each answer
    before Enter. Piped or redirected sessions print exactly what they always did.
    """
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return
    sys.stdout.flush()
    if os.name == "nt":
        if os.system("cls") != 0:
            print("The screen was not cleared. Clear it before the next task.", flush=True)
    else:
        # Home, erase the screen, then erase the scrollback (some terminals keep an erased screen there).
        print("\x1b[H\x1b[2J\x1b[3J", end="", flush=True)


def attempt(path):
    input(f"\n{start(path)}\nPress Enter to show the task and start the timer. ")
    began = clock()
    print("\n" + card(path) + "\n", flush=True)
    input("Press Enter at the first final answer or give-up, or at 5 minutes. ")
    elapsed_ms = max(1, (clock() - began + 999_999) // 1_000_000)
    on_time = confirm("Did the timer stop at that moment, not early by mistake?")
    graded = {
        "path": path,
        "elapsed_ms": elapsed_ms if on_time else None,
        "unaided": confirm("Unaided: no hint, no help and nothing pressed for them?"),
        "parts": [confirm(f"Part {i} fully correct by the answer key?") for i in (1, 2, 3)],
    }
    clear_screen()
    return graded


def collect(code, folder):
    folder = folder.expanduser().resolve()
    if folder == CHECKOUT or CHECKOUT in folder.parents:
        raise ValueError("Keep session files outside the Krellbot checkout.")
    destination = folder / f"{code}.json"
    if destination.exists():
        raise ValueError(f"{destination} already exists. Each code is used once.")
    answer = input("Read the consent statement. Type consent only if they agree. Ctrl-C withdraws. ")
    if answer.strip() != "consent":
        print("No consent. Nothing was timed or saved.")
        return
    attempts = [attempt(path) for path in order(code)]
    row = {"protocol": VERSION, "code": code, "consented": True, "attempts": attempts}
    row["digest"] = digest(row)
    if input("Ask again. Type save only if they agree to keep this session. ").strip() != "save":
        print("Not saved.")
        return
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with destination.open("x", encoding="utf-8") as file:
        json.dump(row, file, indent=2)
    print(f"Saved {destination}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Time and score the C-09 first-use study.")
    commands = parser.add_subparsers(required=True, dest="command")
    session = commands.add_parser("collect", help="time and grade one person")
    session.add_argument("code", choices=CODES)
    session.add_argument("folder", type=Path)
    report = commands.add_parser("report", help="score all ten sessions")
    report.add_argument("folder", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "collect":
            try:
                collect(args.code, args.folder)
            except (KeyboardInterrupt, EOFError):
                print("\nStopped. Nothing was saved.", file=sys.stderr)
                return 1
            return 0
        counts, first = score(args.folder.expanduser())
    except (OSError, ValueError) as err:
        print(err, file=sys.stderr)
        return 1
    for path in PATHS:
        other = {"kalshi": "Polymarket", "polymarket": "Kalshi"}.get(path)
        practice = f"; {first[path]} of 10 did it before the {other} task" if other else ""
        print(f"{TITLES[path]}: {counts[path]} of 10 succeeded{practice}")
    met = all(count >= NEEDED for count in counts.values())
    print(f"{'Met' if met else 'Not met'}: each path needs at least {NEEDED} of 10.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
