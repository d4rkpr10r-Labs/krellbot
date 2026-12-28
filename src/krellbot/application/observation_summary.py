"""The last capture pass, for Operations: who ran it, when, the limits it ran with and what it found (ADR 0627).

A collector records its own pass: the terminal observation worker on the thread that runs its passes, right after
it prints a pass, and the workstation once a pass from the Markets page has answered. The record holds totals only,
counted over every watch alike: no market, title, path, run, provider message or sealed-split state. Writing it is
advisory. A write that fails, or that meets another write of it, is dropped, never retried and never waited for.
Reading it takes no lock, creates nothing, never waits and never makes it look newer. Anything missing, damaged,
inconsistent or not a plain file reads as unknown.
"""

from __future__ import annotations

import json
import math
import os
import stat
from pathlib import Path

from krellbot.application.markets import PROVIDERS
from krellbot.paths import atomic_write
from krellbot.run.lock import TickLock

NAME = "observation-summary-v1.json"
MAX_BYTES = 4096  # A whole record is a few hundred bytes. Anything longer is not read.
RECENT_MS = 30_000  # With no pass in this long, whether capture keeps up is unknown: the observation-age target.
_WRITE_LOCK = "observation-summary"  # Taken only by writers, never waited for. Readers take nothing.
_BASE = frozenset({"version", "at_ms", "source", "once", "result", "limits", "budget", "spot_budget"})
_COUNTS = frozenset({"checked", "captured", "gaps", "due"})
_AGE = ("watched", "closed", "unknown", "shortfall", "p95_ms")
_RESULTS = ("captured", "busy", "failed", "offline")
# Sanity bounds for a damaged file, wider than any setting the collectors accept.
_MAX_COUNT, _MAX_SETTING, _LATEST_MS = 1_000_000, 1_000, 253_402_300_799_999


def _whole(value, high, low=0):
    return type(value) is int and low <= value <= high


def _per_venue(value, low):
    return (
        isinstance(value, dict)
        and set(value) == set(PROVIDERS)
        and all(_whole(n, _MAX_SETTING, low) for n in value.values())
    )


def _age_valid(age, at_ms):
    """The worker's observation age (``capture.observation_age``): a 95th percentile only over complete coverage."""
    if not isinstance(age, dict) or set(age) != set(_AGE) or not all(_whole(age[k], _MAX_COUNT) for k in _AGE[:4]):
        return False
    watched, closed, unknown, shortfall, p95 = (age[k] for k in _AGE)
    known = watched - closed - unknown  # The open markets whose observation has an age.
    if known < 0 or not unknown <= shortfall <= unknown + known:
        return False
    if unknown or not known:
        return p95 is None
    # Nearest rank, as the worker computes it: the age at rank ceil(0.95 n) reaches 30 s exactly when more than
    # n - ceil(0.95 n) of the n ages do.
    return _whole(p95, at_ms) and (p95 >= 30_000) == (shortfall > known - math.ceil(0.95 * known))


def valid(row):
    """Whether this is a whole, consistent record of one pass."""
    if not isinstance(row, dict) or not _BASE <= row.keys():
        return False
    if (
        type(row["version"]) is not int
        or row["version"] != 1
        or not _whole(row["at_ms"], _LATEST_MS, 1)
        or row["source"] not in ("terminal", "page")
        or type(row["once"]) is not bool
        or row["result"] not in _RESULTS
        or not _per_venue(row["limits"], 1)
        or not _per_venue(row["budget"], 0)
        or not _whole(row["spot_budget"], _MAX_SETTING)
    ):
        return False
    # A page pass is never a single terminal pass, reads no spot book and works out no observation age (ADR 0918).
    page = row["source"] == "page"
    if page and (row["once"] or row["spot_budget"]):
        return False
    if row["result"] != "captured":
        return row.keys() == _BASE
    extra = row.keys() - _BASE - _COUNTS - {"paused"}
    if not _COUNTS | {"paused"} <= row.keys() or extra not in (set(), {"age"}) or (page and extra):
        return False
    if not all(_whole(row[k], _MAX_COUNT) for k in _COUNTS):
        return False
    paused = row["paused"]
    if not isinstance(paused, list) or len(set(paused)) != len(paused) or not set(paused) <= set(PROVIDERS):
        return False
    # Each check is an attempt on an unpaused venue, within its budget. A paused venue is asked nothing.
    allowed = sum(n for p, n in row["budget"].items() if p not in paused)
    if not row["captured"] <= row["checked"] <= allowed or row["gaps"] > row["checked"]:
        return False
    return "age" not in row or _age_valid(row["age"], row["at_ms"])


def record(report, *, source, at_ms, limits, budget, once=False, spot_budget=0):
    """The record of one pass from what the pass reported, or None. Never raises.

    ``report`` is a terminal pass's report (``ObservationScheduler.step``) or a page pass's answer (``page_pass``).
    Counts come from its capture totals, so a market's name or the sealed split never enters them.
    """
    try:
        row = {
            "version": 1,
            "at_ms": at_ms,
            "source": source,
            "once": once,
            "limits": dict(limits),
            "budget": dict(budget),
            "spot_budget": spot_budget,
        }
        capture = report.get("capture") if source == "terminal" else report
        if report.get("offline") is True:
            row["result"] = "offline"
        elif isinstance(capture, dict) and "attempts" in capture:
            row.update(
                result="captured",
                checked=sum(capture["attempts"].values()),
                captured=capture["captured"],
                gaps=capture["gaps"],
                due=sum(capture["backlog"].values()),
                paused=list(report["paused"]),
            )
            age = report.get("age") if source == "terminal" else None
            if age is not None:
                row["age"] = {key: age[key] for key in _AGE}  # Never the list of ages.
        elif source == "terminal" and "capture_error" in report:
            # Another capture held the capture lock, or the archive or the watchlist could not be read.
            row["result"] = "busy" if report["capture_error"] == "BlockingIOError" else "failed"
        else:
            return None
        return row if valid(row) else None
    except Exception:  # noqa: BLE001 - advisory: an unexpected report records nothing
        return None


def publish(home, row):
    """Replace the record with this one in one small atomic write, or drop it. Never raises, prints or logs.

    Another write under way holds the write lock, so this one is dropped at once, never waiting for it, and the next
    pass writes. On Windows a replace that meets a reader fails, and is dropped the same way.
    """
    try:
        if row is None or not valid(row):
            return
        data = json.dumps(row, sort_keys=True, separators=(",", ":")).encode("ascii")
        with TickLock(home, _WRITE_LOCK) as acquired:
            if acquired:
                atomic_write(Path(home) / "run" / NAME, data)
    except Exception:  # noqa: BLE001 - advisory: a full disk or a held file never reaches a pass
        return


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate field.")
    return data


def _plain(path):
    """At most MAX_BYTES + 1 bytes of a regular file, or None. A named pipe or a device is never waited on."""
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOCTTY", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags)
    try:
        return os.read(fd, MAX_BYTES + 1) if stat.S_ISREG(os.fstat(fd).st_mode) else None
    finally:
        os.close(fd)


def read(home, *, clock_ms):
    """What Operations shows of the last pass, or None when it is unknown. Never raises, writes, locks or waits.

    ``recent``: the whole record, without its version. ``quiet``: only who ran it and when, once no pass has been
    recorded for RECENT_MS. ``clock_error``: nothing, for a pass dated after now.
    """
    try:
        raw = _plain(Path(home) / "run" / NAME)
        # After the read, so a pass that ended just before it is never in the future.
        now = clock_ms()
        if raw is None or len(raw) > MAX_BYTES:
            return None
        row = json.loads(raw, object_pairs_hook=_unique)
        if not valid(row):
            return None
    except Exception:  # noqa: BLE001 - missing, unreadable or damaged: unknown, and the rest of Operations goes on
        return None
    if row["at_ms"] > now:
        return {"state": "clock_error"}
    if now - row["at_ms"] >= RECENT_MS:
        return {"state": "quiet", "source": row["source"], "once": row["once"], "at_ms": row["at_ms"]}
    return {"state": "recent", **{key: value for key, value in row.items() if key != "version"}}
