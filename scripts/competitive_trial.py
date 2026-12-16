"""Counterbalanced, Joe-operated comparison. See docs/n1/studies/competitive-trial.md."""

from __future__ import annotations

import json
from statistics import median

from scripts.comprehension import CODES, PATHS, attempt, complete, main, validate
from scripts.comprehension import order as paths

VERSION = "competitive-v1"
PEERS = dict(zip(PATHS, ("freqtrade", "bot-for-kalshi", "homerun"), strict=True))
SPOT = (
    "Open the prepared paper result. Identify the first buy and its rule. "
    "Show the fill time, price and fee. Explain the first exit and whether its price was guaranteed."
)
EVENT = (
    "Open the prepared paper result. Which side and quantity were requested? "
    "Show how the book and limit affected execution. Account for remaining cash, fee and settlement status."
)


def order(code):
    # Product order and Krellbot form each split 5/5 within every pairing.
    # Each of the four possible crossovers occurs two or three times.
    index = CODES.index(code)
    sequence = []
    for path in paths(code):
        peer = PEERS[path]
        slot = (index + 3 * PATHS.index(path)) % 10
        k, p = ("A", "B") if slot in (0, 1, 4, 5, 8) else ("B", "A")
        pair = [f"{peer}/krellbot/{k}", f"{peer}/{peer}/{p}"]
        sequence.extend(pair if slot % 2 == 0 else pair[::-1])
    return sequence


def card(path):
    return SPOT if path.split("/")[0] == "freqtrade" else EVENT


def collect(code, destination):
    if (
        input("Opt into six anonymous local comparison timings and grades? Type consent. Ctrl-C withdraws. ")
        != "consent"
    ):
        return
    attempts = []
    for path in order(code):
        peer, tool, form = path.split("/")
        print(f"Prepare {tool}, {peer} comparison, form {form}.")
        attempts.append(attempt(path, card(path)))
    row = {"protocol": VERSION, "code": code, "consented": True, "attempts": attempts}
    validate(row, version=VERSION, sequence=order)
    if input("Keep this anonymous session? Type save to write locally. ") == "save":
        with destination.open("x", encoding="utf-8") as file:
            json.dump(row, file, indent=2)


def _correct(a):
    return a["unaided"] and all(a["parts"])


def _summary(entries):
    return {
        "median_ms": median(a["elapsed_ms"] for a in entries),
        "correct": sum(_correct(a) for a in entries),
        "parts": [sum(a["unaided"] and a["parts"][i] for a in entries) for i in range(3)],
    }


def _comparison(rows, peer):
    def attempts(product):
        return [next(a for a in row["attempts"] if a["path"].startswith(f"{peer}/{product}/")) for row in rows]

    current, other = attempts("krellbot"), attempts(peer)
    a, b = _summary(current), _summary(other)
    paired = [(x, y) for x, y in zip(current, other, strict=True) if _correct(x) and _correct(y)]
    retained = a["correct"] >= b["correct"] and all(x >= y for x, y in zip(a["parts"], b["parts"], strict=True))
    paired_medians = [median(pair[i]["elapsed_ms"] for pair in paired) for i in range(2)] if paired else None
    return {
        "krellbot": a,
        "competitor": b,
        "both_correct": len(paired),
        "paired_correct_medians_ms": paired_medians,
        "accuracy_retained": retained,
        "passed": retained
        and paired_medians is not None
        and 4 * a["median_ms"] <= 3 * b["median_ms"]
        and 4 * paired_medians[0] <= 3 * paired_medians[1],
    }


def score(rows):
    complete(rows, version=VERSION, sequence=order)
    results = {peer: _comparison(rows, peer) for peer in PEERS.values()}
    return {"passed": all(r["passed"] for r in results.values()), "comparisons": results}


if __name__ == "__main__":
    main(collect, score)
