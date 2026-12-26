"""Independent dimensions of observed paper vs replay differences, for paged reads."""

from __future__ import annotations

from collections import Counter
from decimal import Decimal
from itertools import pairwise

CATEGORIES = ("data", "gate", "decision", "size", "price", "unobserved_state")
# The status that ``first_difference`` indexes per category. Unobserved state is never
# "different", so its first difference is the first row with missing or ambiguous evidence.
_FIRST_STATUS = {**dict.fromkeys(CATEGORIES, "different"), "unobserved_state": "unknown"}


def _fills(row: dict, field: str) -> str:
    """Compare every paired leg without inventing a missing side, quote or quantity."""
    paper, replay = row["paper"], row["replay"]
    paper_legs = len(paper["stops"]) + int(paper["fill"] is not None)
    replay_legs = int(replay["stop"] is not None) + int(replay["fill"] is not None)
    pairs = row["fill_comparisons"]
    if paper_legs != len(pairs) or replay_legs != len(pairs):
        return "unknown"
    if not pairs:
        return "not_applicable"
    different = False
    for pair in pairs:
        observed, modeled = pair["paper_" + field], pair["modelled_" + field]
        if observed is None or modeled is None:
            return "unknown"
        left, right = Decimal(observed), Decimal(modeled)
        if left <= 0 or right <= 0:
            return "unknown"
        different |= left != right
    return "different" if different else "same"


def _categories(row: dict) -> dict[str, str]:
    cls = row["class"]
    if cls in ("bar_missing", "unknown"):
        evidence = dict.fromkeys(CATEGORIES, "unknown")
        if cls == "bar_missing":
            evidence["data"] = "different"
        elif row["reason_code"] not in ("duplicate_ticks", "tick_unreadable", "run_identity_unknown"):
            evidence["data"] = "paired"
        return evidence
    evidence = {
        # Paired refers only to the timestamp. Legacy ticks did not preserve full input candles.
        "data": "paired",
        "gate": "not_applicable" if row["gate"] is None else "same" if cls == "match" else "different",
        "decision": "same" if cls == "match" else "different",
        "size": _fills(row, "qty"),
        "price": _fills(row, "price"),
    }
    evidence["unobserved_state"] = "unknown" if "unknown" in evidence.values() else "none"
    return evidence


def attribute(rows: list[dict], period_ms: int, window_from_ms: int) -> dict:
    """Attach evidence to each row before slicing. Include holes absent from both sources.

    A hole is a bar the window was due to evaluate, from its first due bar
    ``window_from_ms`` on, that no row covers. The window ends on the last
    paper tick, which is always a row, so no hole can follow the last row.
    """
    counts = {key: Counter() for key in CATEGORIES}
    first: dict[str, int | None] = dict.fromkeys(CATEGORIES)
    missing = 0
    missing_from = None
    if rows:
        # The window can start before the first row: the bar forming at the arm precedes the first tick.
        missing = max(0, rows[0]["bar_ts"] - window_from_ms) // period_ms
        if missing:
            missing_from = window_from_ms
    for previous, current in pairwise(rows):
        gap = current["bar_ts"] - previous["bar_ts"]
        if gap > period_ms:
            missing += (gap - 1) // period_ms
            if missing_from is None:
                missing_from = previous["bar_ts"] + period_ms
    for index, row in enumerate(rows):
        row["attribution"] = evidence = _categories(row)
        for key, status in evidence.items():
            counts[key][status] += 1
            if status == _FIRST_STATUS[key] and first[key] is None:
                first[key] = index
    unobserved = counts["unobserved_state"]["unknown"]
    return {
        "version": "1",
        "counts": {key: dict(bucket) for key, bucket in counts.items()},
        "first_difference": first,
        "coverage": {
            "status": "unknown" if missing or unobserved else "observed",
            "unobserved_rows": unobserved,
            "missing_both": missing,
            "first_missing_both_ms": missing_from,
        },
    }
