"""Version 1 coverage policy at the reporting boundary, independent of P&L."""

from decimal import Decimal


def sparse(n, pairs, groups):
    return n < 100 or groups < 30 or 5 * pairs < 4 * n


def _report(scores, *, held_out):
    counts = {k: scores[k] for k in ("n", "paired", "unmatched", "clusters")}
    n, pairs, groups = counts["n"], counts["paired"], counts["clusters"]
    if any(type(v) is not int or v < 0 for v in counts.values()) or n != pairs + counts["unmatched"] or groups > pairs:
        raise ValueError("Inconsistent forecast coverage.")
    if sparse(n, pairs, groups):
        return {"coverage_only": True, **counts}
    report = dict(scores)
    if held_out:
        report["comparison"] = "inconclusive"
        interval = scores["interval"]
        if interval is not None:
            low, high = map(Decimal, interval)
            if not -1 <= low <= high <= 1:
                raise ValueError("Invalid forecast interval.")
            if low > 0 and Decimal(scores["difference"]) > 0:
                report["comparison"] = "lower_error"
    return report


def assess(snapshot):
    """Whitelist frozen fields. Never evaluate the test sample before reveal."""
    if snapshot["state"] == "unlocked":
        return {"state": "unlocked"}
    if snapshot["state"] not in ("locked", "revealed"):
        raise ValueError("Unknown holdout state.")
    report = {key: snapshot[key] for key in ("state", "sha256", "test_count", "purged", "cutoff_ms", "embargo_ms")}
    report["train"] = _report(snapshot["train"], held_out=False)
    if snapshot["state"] == "revealed":
        report["test"] = _report(snapshot["test"], held_out=True)
    return report
