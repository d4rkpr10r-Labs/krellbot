"""The last completed foreground observation pass, without jobs, run IDs or book contents."""

from __future__ import annotations

import json
import time

from krellbot.paths import atomic_write
from krellbot.run.lock import TickLock

_LIFETIME_MS = 30_000
_MAX_BYTES = 4096
_BASE = {"version", "at_ms", "once", "limits", "spot_budget", "status"}
_COUNTS = {"watched", "shortfall", "unknown", "checked", "backlog", "captured", "gaps"}
_PROVIDERS = {"kalshi", "polymarket"}


def _count(value, limit=1_000_000):
    return type(value) is int and 0 <= value <= limit


def _valid(row):
    if not isinstance(row, dict) or not _BASE <= row.keys():
        return False
    if type(row["version"]) is not int or row["version"] != 1 or type(row["once"]) is not bool:
        return False
    limits = row["limits"]
    if (
        not _count(row["at_ms"], 253402300799999)
        or not row["at_ms"]
        or not _count(row["spot_budget"], 10)
        or not isinstance(limits, dict)
        or set(limits) != _PROVIDERS
        or not all(_count(n, 100) and n for n in limits.values())
    ):
        return False
    if row["status"] in ("offline", "error"):
        return set(row) == _BASE
    if row["status"] != "observed" or set(row) != _BASE | _COUNTS | {"p95_ms"}:
        return False
    if not all(_count(row[key]) for key in _COUNTS):
        return False
    if not 0 <= row["unknown"] <= row["shortfall"] <= row["watched"]:
        return False
    if row["unknown"] or not row["watched"]:
        return row["p95_ms"] is None
    # Complete coverage uses the nearest rank. At most floor(N / 20)
    # observations can miss the strict target while p95 is below 30 seconds.
    return _count(row["p95_ms"], row["at_ms"]) and (row["p95_ms"] >= 30_000) == (
        row["shortfall"] > row["watched"] // 20
    )


def _path(home):
    return home / "run" / "observation-status-v1.json"


def publish(home, result, *, once, limits, spot_budget):
    """Best effort from the foreground CLI only. Never obstruct a watch, exit or delivery."""
    try:
        row = {
            "version": 1,
            "at_ms": time.time_ns() // 1_000_000,
            "once": once,
            "limits": limits,
            "spot_budget": spot_budget,
            "status": "error",
        }
        if result.get("offline") is True:
            row["status"] = "offline"
        elif "error" not in result:
            capture, age = result["capture"], result["age"]
            row.update(
                status="observed",
                checked=len(result["runs"]),
                backlog=sum(capture["backlog"].values()),
                captured=capture["captured"],
                gaps=capture["gaps"],
                watched=age["watched"],
                unknown=age["unknown"],
                shortfall=age["shortfall"],
                p95_ms=age["p95_ms"],
            )
        if _valid(row):
            with TickLock(home, "observation-status") as acquired:
                if acquired:
                    atomic_write(_path(home), json.dumps(row, sort_keys=True).encode("utf-8"))
    except (KeyError, ValueError, TypeError, AttributeError, OSError, ArithmeticError):
        return


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate fields.")
    return data


def read(home, *, now_ms):
    """A stream read must never refresh the pass, create a directory or start any work."""
    try:
        with _path(home).open("rb") as stream:
            raw = stream.read(_MAX_BYTES + 1)
        if len(raw) > _MAX_BYTES:
            return None
        row = json.loads(raw, object_pairs_hook=_unique)
        if not _valid(row) or row["at_ms"] > now_ms:
            return None
        remaining = row["at_ms"] + _LIFETIME_MS - now_ms
        if remaining <= 0:
            return {"status": "stale", "at_ms": row["at_ms"]}
        del row["version"]
        return {**row, "fresh_for_ms": remaining}
    except (OSError, ValueError, RecursionError, TypeError, ArithmeticError):
        return None
