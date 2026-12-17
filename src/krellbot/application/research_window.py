"""Exact selected bar boundaries for the workstation's versioned export."""

from datetime import date, timedelta


def exact_window(receipt, trace, coverage):
    """Require the scored trace, UTC dates and recorded coverage to agree."""
    if (
        not isinstance(trace, list)
        or not trace
        or not isinstance(coverage, dict)
        or type(coverage.get("bar_count")) is not int
        or coverage["bar_count"] != len(trace)
        or any(receipt[name] != coverage[name] for name in ("venue", "pair", "tf", "data_manifest_sha256"))
        or any(name in receipt for name in ("from_ms", "to_ms", "export_schema"))
    ):
        raise ValueError("Exact window unavailable.")
    stamps = []
    for row, key, legacy in ((trace[0], "first_bar_ms", "from"), (trace[-1], "last_bar_ms", "to")):
        stamp = coverage[key]
        if (
            type(stamp) is not int
            or not 0 <= stamp <= 253402300799999
            or not isinstance(row, dict)
            or type(row.get("bar_ts")) is not int
            or row["bar_ts"] != stamp
            or (date(1970, 1, 1) + timedelta(milliseconds=stamp)).isoformat() != receipt[legacy]
        ):
            raise ValueError("Invalid export boundary.")
        stamps.append(stamp)
    if stamps[0] > stamps[1]:
        raise ValueError("Reversed export window.")
    return {**receipt, "export_schema": "krellbot.research-window.v1", "from_ms": stamps[0], "to_ms": stamps[1]}
