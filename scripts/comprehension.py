"""Joe-operated local task timer. See docs/n1/studies/comprehension.md for the answer key."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
import warnings
from collections import Counter
from contextlib import contextmanager
from itertools import permutations
from pathlib import Path
from time import monotonic_ns as clock

VERSION = "comprehension-v1"
CODES = tuple(f"P{i:02}" for i in range(1, 11))
PATHS = ("spot", "kalshi", "polymarket")
ORDERS = tuple(permutations(PATHS))


def order(code):
    # All six permutations, then four starting 2/1/1 across paths.
    return ORDERS[(0, 3, 4, 1, 2, 5, 0, 3, 4, 1)[CODES.index(code)]]


def card(path):
    if path == "spot":
        return (
            "Find the ETH stop example. At the original distance, what did each rule do on bar 11? "
            "Point to the prices and trading costs that explain the result. "
            "Check what repeats after resetting and what changes at seven times ATR. What remains uncertain?"
        )
    return (
        f"Find the waiting example for {path.title()}. What does the repeated book do to the position and cash? "
        "Show what changes on the later book and account for the remaining balance. "
        "Check what repeats after a restart. What is still unknown?"
    )


def read(path):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("Duplicate fields.")
        return obj

    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)


def validate(row, *, version=VERSION, sequence=order):
    if (
        not isinstance(row, dict)
        or row.keys() != {"protocol", "code", "consented", "attempts"}
        or row["protocol"] != version
        or row["consented"] is not True
        or row["code"] not in CODES
        or not isinstance(row["attempts"], list)
        or len(row["attempts"]) != len(sequence(row["code"]))
    ):
        raise ValueError("Expected a complete, consented session for this protocol.")
    for task, attempt in zip(sequence(row["code"]), row["attempts"], strict=True):
        if (
            not isinstance(attempt, dict)
            or attempt.keys() != {"path", "elapsed_ms", "unaided", "parts"}
            or attempt["path"] != task
            or type(attempt["elapsed_ms"]) is not int
            or attempt["elapsed_ms"] <= 0
            or type(attempt["unaided"]) is not bool
            or not isinstance(attempt["parts"], list)
            or len(attempt["parts"]) != 3
            or not all(type(b) is bool for b in attempt["parts"])
        ):
            raise ValueError("Invalid order, timing or answer fields.")


def complete(rows, **protocol):
    for row in rows:
        validate(row, **protocol)
    if Counter(row["code"] for row in rows) != Counter(CODES):
        raise ValueError("Expected exactly one complete session each for P01 through P10.")


def score(rows):
    complete(rows)
    successes = Counter(
        a["path"]
        for session in rows
        for a in session["attempts"]
        if a["elapsed_ms"] < 300_000 and a["unaided"] and all(a["parts"])
    )
    counts = {path: successes[path] for path in PATHS}
    return {"passed": min(counts.values()) >= 8, "counts": counts}


def concealed_input(prompt):
    # getpass normally falls back to echoing. Never expose responses that way.
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            return getpass.getpass(prompt)
    except getpass.GetPassWarning:
        raise ValueError("Terminal unavailable for private grading. Withhold the interrupted session.") from None


@contextmanager
def grading_screen():
    if not sys.stdin.isatty():
        # The original scripted collector emits prompts only. Never echo its input.
        yield input
        return
    notice = "Timing stopped. Turn the screen away from the participant. Press Enter for private grading. "
    if not sys.stdout.isatty():
        print(notice, file=sys.stderr, end="", flush=True)
        input("")
        yield concealed_input
        return
    input(notice)
    if not (os.environ.get("TERM", "").startswith(("xterm", "screen", "tmux", "rxvt")) or os.getenv("WT_SESSION")):
        yield concealed_input
        return
    try:
        print("\x1b[?1049h\x1b[2J\x1b[H", end="", flush=True)
        yield concealed_input
    finally:
        # Wipe the private buffer even when the moderator withdraws mid-grade.
        print("\x1b[2J\x1b[H\x1b[?1049l", end="", flush=True)


def confirm(question, read_grade):
    while True:
        result = read_grade(f"{question} [yes/no] ")
        if result in ("yes", "no"):
            return result == "yes"


def attempt(path, prompt):
    input("Prepare the starting screen. Press Enter to show the task and begin timing. ")
    start = clock()
    print(prompt, flush=True)
    input("Press Enter at the first final answer or give-up. ")
    elapsed_ms = (clock() - start + 999_999) // 1_000_000
    with grading_screen() as read_grade:
        return {
            "path": path,
            "elapsed_ms": elapsed_ms,
            "unaided": confirm("Unaided?", read_grade),
            "parts": [confirm(f"Part {i} fully correct?", read_grade) for i in (1, 2, 3)],
        }


def collect(code, destination):
    if input("Opt into anonymous local timing and scoring? Type consent to agree. Ctrl-C withdraws. ") != "consent":
        return
    attempts = [attempt(task, card(task)) for task in order(code)]
    row = {"protocol": VERSION, "code": code, "consented": True, "attempts": attempts}
    validate(row)
    if input("Keep this anonymous session? Type save to write locally. ") == "save":
        with destination.open("x", encoding="utf-8") as file:
            json.dump(row, file, indent=2)


def main(collect_session=collect, report=score):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True, dest="operation")
    session = commands.add_parser("collect")
    session.add_argument("code", choices=CODES)
    session.add_argument("destination", type=Path)
    aggregate = commands.add_parser("report")
    aggregate.add_argument("files", nargs="+", type=Path)
    args = parser.parse_args()
    try:
        if args.operation == "collect":
            collect_session(args.code, args.destination)
        else:
            print(json.dumps(report([read(path) for path in args.files]), indent=2))
    except (KeyboardInterrupt, EOFError):
        parser.exit(1, "Session interrupted. Remove any partial local output.\n")
    except (OSError, ValueError) as err:
        parser.exit(1, f"Session or report unavailable. {err}\n")


if __name__ == "__main__":
    main()
