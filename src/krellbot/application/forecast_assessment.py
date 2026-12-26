"""Coverage floors for comparing forecasts with the market midpoint (ADR 1206).

The floors are checked on the scores of the sealed records, never only in a display.
A partition below any floor gives its counts and each floor it missed, never a score.
A forecast history document gets the same floors and never a verdict (ADR 1207).
No fill, order, balance or simulated return is an input.
"""

from __future__ import annotations

from decimal import Decimal

# Version 1 floors. Each is checked in whole numbers, so no rounding can meet one.
SCORED_FORECASTS = 100
EVENT_GROUPS = 30
# At least 80% of scored forecasts need a saved midpoint.
MIDPOINT_SHARE = (4, 5)

_COUNTS = ("n", "paired", "unmatched", "clusters")
_FRAME = ("state", "sha256", "cutoff_ms", "embargo_ms", "counts")
# What a history assessment keeps of the scored document. The answer's own digest covers every figure, so it goes.
_HISTORY = ("made", "registry", "basis", "input_sha256", "excluded", "readings")
# Names these floors. A later reporting policy needs a new format.
HISTORY_FORMAT = "forecast-history-assessment/v1"


def missed(n, paired, clusters):
    """Each floor these counts miss, with how many more it needs."""
    top, bottom = MIDPOINT_SHARE
    floors = (
        ("scored_forecasts", SCORED_FORECASTS, n),
        ("paired_midpoints", -(-top * n // bottom), paired),
        ("event_groups", EVENT_GROUPS, clusters),
    )
    return [{"floor": name, "required": need, "short": need - have} for name, need, have in floors if have < need]


def _verdict(scores):
    """Lower or higher error only when the estimate and its whole interval sit on one side of zero."""
    interval = scores["interval"]
    if interval is None:
        return "inconclusive"
    low, high = map(Decimal, interval)
    difference = Decimal(scores["difference"])
    if low > 0 and difference > 0:
        return "lower_error"
    if high < 0 and difference < 0:
        return "higher_error"
    return "inconclusive"


def _report(scores, *, held_out):
    counts = {key: scores[key] for key in _COUNTS}
    n, paired, unmatched, clusters = counts.values()
    if any(type(v) is not int or v < 0 for v in counts.values()) or n != paired + unmatched or clusters > paired:
        raise ValueError("Inconsistent forecast coverage.")
    short = missed(n, paired, clusters)
    if short:
        return {"coverage_only": True, **counts, "missed": short}
    interval = scores["interval"]
    if interval is not None and not -1 <= Decimal(interval[0]) <= Decimal(interval[1]) <= 1:
        raise ValueError("Invalid forecast interval.")
    report = {**scores, "coverage_only": False}
    if held_out:
        report["comparison"] = _verdict(scores)
    return report


def assess(snapshot):
    """The frozen scores with each partition checked against the floors.

    The test partition is read only after the reveal, so nothing shows whether it would meet a floor before then.
    Training never carries a verdict, because it was used for fitting.
    """
    if snapshot["state"] == "unlocked":
        return {"state": "unlocked"}
    if snapshot["state"] not in ("locked", "revealed"):
        raise ValueError("Unknown holdout state.")
    report = {key: snapshot[key] for key in _FRAME}
    report["train"] = _report(snapshot["train"], held_out=False)
    if snapshot["state"] == "revealed":
        report["test"] = _report(snapshot["test"], held_out=True)
    return report


def assess_history(answer):
    """One scored forecast history (ADR 1205) with its scores checked against the floors.

    It never carries a verdict. The document declares its own times, outcomes and readings, and nothing kept its
    forecasts from being fitted to them.
    """
    report = {"format": HISTORY_FORMAT, **{key: answer[key] for key in _HISTORY}}
    report["scores"] = _report(answer["scores"], held_out=False)
    return report
