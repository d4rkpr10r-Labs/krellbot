"""Timer and scorer for the owner's counterbalanced trial against competing tools (plan item C-11).

A study tool, not a Krellbot feature: standard library only, never imported by the package.
docs/n1/studies/competitive-trial.md is the moderator's guide. The Krellbot tasks and their
answer key are the C-09 ones in scripts/comprehension.py and docs/n1/studies/comprehension.md.

    python scripts/competitive_trial.py setup FOLDER         write setup.json for the owner to fill in
    python scripts/competitive_trial.py collect P01 FOLDER   time and grade one person, save only on request
    python scripts/competitive_trial.py report FOLDER        score P01.json to P12.json once all twelve exist
"""

from __future__ import annotations

import argparse
import json
import sys
from itertools import permutations
from pathlib import Path

if __package__:
    from . import comprehension as c09
else:  # run as python scripts/competitive_trial.py
    import comprehension as c09

VERSION = "competitive-v1"
CODES = tuple(f"P{i:02}" for i in range(1, 13))
# Each slot is compared on its own, against the Krellbot path whose C-09 task it uses.
PATHS = {"jesse-or-freqtrade": "spot", "bot-for-kalshi": "kalshi", "homerun": "polymarket"}
SLOTS = tuple(PATHS)
TOOLS = {"jesse-or-freqtrade": ("Jesse", "Freqtrade"), "bot-for-kalshi": ("Bot for Kalshi",), "homerun": ("Homerun",)}
ORDERS = tuple(permutations(SLOTS))
LIMIT_MS = 600_000  # unfinished, wrong or helped tasks count as this time
SETUP = "setup.json"
FIELDS = {"tool", "version", "start", "card", "key"}


def order(code):
    """Six tasks: each slot order twice across twelve people, Krellbot first for six people in every slot."""
    index = CODES.index(code)
    tasks = []
    for slot in ORDERS[index % 6]:
        krellbot_first = (index < 6) != (slot == "bot-for-kalshi")
        tools = ("krellbot", "competitor") if krellbot_first else ("competitor", "krellbot")
        tasks += [(slot, tool) for tool in tools]
    return tasks


def template():
    """The blank setup. Only the slots with one possible tool come named."""
    slots = {
        slot: {"tool": names[0] if len(names) == 1 else "", "version": "", "start": "", "card": "", "key": [""] * 3}
        for slot, names in TOOLS.items()
    }
    return {"protocol": VERSION, "krellbot_build": "", "slots": slots}


def check_setup(setup):
    """Refuse a setup until every tool, version, task and answer key is filled in."""
    if (
        not isinstance(setup, dict)
        or setup.keys() != {"protocol", "krellbot_build", "slots"}
        or setup["protocol"] != VERSION
        or not isinstance(setup["slots"], dict)
        or setup["slots"].keys() != set(SLOTS)
        or not all(isinstance(entry, dict) and entry.keys() == FIELDS for entry in setup["slots"].values())
    ):
        raise ValueError(f"{SETUP} is not a {VERSION} setup. Write a new one with the setup command.")

    def filled(value):
        return isinstance(value, str) and value.strip() != ""

    blank = [] if filled(setup["krellbot_build"]) else ["krellbot_build"]
    for slot in SLOTS:
        entry = setup["slots"][slot]
        if entry["tool"] not in TOOLS[slot]:
            blank.append(f"{slot} tool ({' or '.join(TOOLS[slot])})")
        blank += [f"{slot} {field}" for field in ("version", "start", "card") if not filled(entry[field])]
        key = entry["key"]
        if not isinstance(key, list) or len(key) != 3:
            raise ValueError(f"{SETUP}: the {slot} key must list three parts.")
        blank += [f"{slot} key part {part}" for part, text in enumerate(key, 1) if not filled(text)]
    if blank:
        raise ValueError(f"Fill in {SETUP} before any session or score: {', '.join(blank)}.")


def load_setup(folder):
    try:
        setup = c09.read(folder / SETUP)
    except FileNotFoundError:
        raise ValueError(f"No {SETUP} in {folder}. Write one with the setup command and fill it in.") from None
    except (OSError, UnicodeDecodeError, ValueError) as err:
        raise ValueError(f"{SETUP} cannot be used: {err}.") from None
    check_setup(setup)
    return setup


def private(folder):
    folder = folder.expanduser().resolve()
    if folder == c09.CHECKOUT or c09.CHECKOUT in folder.parents:
        raise ValueError("Keep trial files outside the Krellbot checkout.")
    return folder


def validate(row, code, setup_digest):
    """Refuse anything but a complete, consented, unchanged session for this code, protocol and setup."""
    if (
        not isinstance(row, dict)
        or row.keys() != {"protocol", "code", "setup", "consented", "attempts", "digest"}
        or row["protocol"] != VERSION
        or row["code"] != code
        or row["consented"] is not True
        or row["digest"] != c09.digest(row)
        or not isinstance(row["attempts"], list)
        or [(a.get("slot"), a.get("tool")) if isinstance(a, dict) else None for a in row["attempts"]] != order(code)
    ):
        raise ValueError("it is not a complete, consented and unchanged session for this code")
    if row["setup"] != setup_digest:
        raise ValueError(f"it was timed under a different {SETUP}")
    for attempt in row["attempts"]:
        elapsed = attempt.get("elapsed_ms")
        if (
            attempt.keys() != {"slot", "tool", "elapsed_ms", "unaided", "parts"}
            or not (elapsed is None or (type(elapsed) is int and elapsed > 0))
            or type(attempt["unaided"]) is not bool
            or not isinstance(attempt["parts"], list)
            or len(attempt["parts"]) != 3
            or not all(type(part) is bool for part in attempt["parts"])
        ):
            raise ValueError("a task has a missing or malformed time, help or grade")


def correct(attempt):
    return attempt["unaided"] and all(attempt["parts"])


def counted_ms(attempt):
    """The time to a correct, unaided answer. Anything else counts as the full limit."""
    elapsed = attempt["elapsed_ms"]
    return elapsed if correct(attempt) and elapsed is not None and elapsed < LIMIT_MS else LIMIT_MS


def twice_median(values):
    """Twice the median, so an even count keeps its half millisecond without rounding."""
    values = sorted(values)
    middle = len(values) // 2
    return 2 * values[middle] if len(values) % 2 else values[middle - 1] + values[middle]


def compare(krellbot, competitor):
    """One slot's numbers. Met needs a median at least 25% lower and no lower count, overall or per part."""
    k, c = twice_median(map(counted_ms, krellbot)), twice_median(map(counted_ms, competitor))
    k_correct, c_correct = sum(map(correct, krellbot)), sum(map(correct, competitor))
    k_parts = [sum(a["unaided"] and a["parts"][i] for a in krellbot) for i in range(3)]
    c_parts = [sum(a["unaided"] and a["parts"][i] for a in competitor) for i in range(3)]
    accurate = k_correct >= c_correct and all(x >= y for x, y in zip(k_parts, c_parts))
    return {
        "medians": (k, c),
        "correct": (k_correct, c_correct),
        "parts": (k_parts, c_parts),
        "met": 4 * k <= 3 * c and accurate,
    }


def score(folder):
    """Each slot's comparison, once the setup is complete and all twelve sessions are saved and valid."""
    setup = load_setup(folder)
    missing = [code for code in CODES if not (folder / f"{code}.json").is_file()]
    if missing:
        raise ValueError(
            f"{len(CODES) - len(missing)} of 12 sessions saved (missing {', '.join(missing)}). "
            "No result until all twelve people have finished."
        )
    rows = []
    for code in CODES:
        try:
            row = c09.read(folder / f"{code}.json")
            validate(row, code, c09.digest(setup))
        except (OSError, UnicodeDecodeError, ValueError) as err:
            raise ValueError(f"{code}.json cannot be used: {err}. No result.") from None
        rows.append(row)
    results = {}
    for slot in SLOTS:
        tries = {
            tool: [a for row in rows for a in row["attempts"] if (a["slot"], a["tool"]) == (slot, tool)]
            for tool in ("krellbot", "competitor")
        }
        results[slot] = compare(tries["krellbot"], tries["competitor"])
    return setup, results


def attempt(slot, tool, start, card):
    input(f"\n{start}\nPress Enter to show the task and start the timer. ")
    began = c09.clock()
    print("\n" + card + "\n", flush=True)
    input("Press Enter at the first final answer or give-up, or at 10 minutes. ")
    elapsed_ms = max(1, (c09.clock() - began + 999_999) // 1_000_000)
    on_time = c09.confirm("Did the timer stop at that moment, not early by mistake?")
    graded = {
        "slot": slot,
        "tool": tool,
        "elapsed_ms": elapsed_ms if on_time else None,
        "unaided": c09.confirm("Unaided: no hint, no help and nothing pressed for them?"),
        "parts": [c09.confirm(f"Part {i} fully correct by the answer key?") for i in (1, 2, 3)],
    }
    c09.clear_screen()
    return graded


def collect(code, folder):
    folder = private(folder)
    setup = load_setup(folder)
    destination = folder / f"{code}.json"
    if destination.exists():
        raise ValueError(f"{destination} already exists. Each code is used once.")
    answer = input("Read the consent statement. Type consent only if they agree. Ctrl-C withdraws. ")
    if answer.strip() != "consent":
        print("No consent. Nothing was timed or saved.")
        return
    attempts = []
    for slot, tool in order(code):
        if tool == "krellbot":
            path = PATHS[slot]
            attempts.append(attempt(slot, tool, f"Krellbot. {c09.start(path)}", c09.card(path)))
        else:
            entry = setup["slots"][slot]
            attempts.append(attempt(slot, tool, f"{entry['tool']}. {entry['start']}", entry["card"]))
    row = {"protocol": VERSION, "code": code, "setup": c09.digest(setup), "consented": True, "attempts": attempts}
    row["digest"] = c09.digest(row)
    if input("Ask again. Type save only if they agree to keep this session. ").strip() != "save":
        print("Not saved.")
        return
    with destination.open("x", encoding="utf-8") as file:
        json.dump(row, file, indent=2)
    print(f"Saved {destination}")


def start_setup(folder):
    folder = private(folder)
    destination = folder / SETUP
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with destination.open("x", encoding="utf-8") as file:
        json.dump(template(), file, indent=2)
    print(f"Wrote {destination}. Fill in every empty field before the first session.")


def tenths(number, whole):
    """number / whole as a percentage cut down to one decimal, never rounded up."""
    n = 1000 * number // whole
    return f"{n // 10}.{n % 10}%"


def ms(twice):
    return f"{twice // 2}{'.5' if twice % 2 else ''} ms"


def main(argv=None):
    parser = argparse.ArgumentParser(description="Time and score the C-11 trial against competing tools.")
    commands = parser.add_subparsers(required=True, dest="command")
    commands.add_parser("setup", help="write setup.json to fill in").add_argument("folder", type=Path)
    session = commands.add_parser("collect", help="time and grade one person")
    session.add_argument("code", choices=CODES)
    session.add_argument("folder", type=Path)
    commands.add_parser("report", help="score all twelve sessions").add_argument("folder", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "setup":
            start_setup(args.folder)
            return 0
        if args.command == "collect":
            try:
                collect(args.code, args.folder)
            except (KeyboardInterrupt, EOFError):
                print("\nStopped. Nothing was saved.", file=sys.stderr)
                return 1
            return 0
        setup, results = score(args.folder.expanduser())
    except (OSError, ValueError) as err:
        print(err, file=sys.stderr)
        return 1
    for slot in SLOTS:
        entry, result = setup["slots"][slot], results[slot]
        name = f"{entry['tool']} {entry['version']}"
        (k, c), (k_correct, c_correct), (k_parts, c_parts) = result["medians"], result["correct"], result["parts"]
        change = f"{tenths(c - k, c)} lower" if k <= c else f"{tenths(k - c, c)} higher"
        print(f"Krellbot {PATHS[slot]} task vs {name}:")
        print(f"  median {ms(k)} vs {ms(c)}, Krellbot {change}")
        print(f"  fully correct {k_correct} vs {c_correct} of 12; parts 1-3 {k_parts} vs {c_parts}")
        print(f"  {'Met' if result['met'] else 'Not met'}: needs at least 25% lower and no count lower.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
