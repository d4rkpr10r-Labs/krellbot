"""Read the latest recorded spot protection check for each current paper arm.

A check counts only when its tick record names this run and the rules it
checked (``run.protections.protection_ref``), so a new run never shows an
earlier run's lock. Only a version 1 receipt of the exact shape
``domain.protections`` writes is read. Anything else, and a journal month
that cannot be read (a later check may be in it), leaves the run unknown.
The read never runs a check and never writes.
"""

import json
from pathlib import Path

from krellbot.application import paper
from krellbot.domain.protections import UNAVAILABLE, UNREADABLE, UNVERIFIED
from krellbot.run import armed_pack_dict
from krellbot.run.protections import protection_ref

_RULES = {"cooldown", "stoploss_guard", "drawdown_lock", "low_profit_lock"}
_LOCK_KEYS = {"rule", "resume_ms", "reason"}
_RECEIPT_KEYS = {"version", "status", "reason", "locks"}


def _locks(locks, rules, bar):
    """The receipt's locks as rows, or None when any lock is not one the rules it checked can make."""
    rows = []
    for lock in locks:
        if not isinstance(lock, dict) or not set(lock) <= _LOCK_KEYS:
            return None
        name = lock.get("rule")
        until = lock.get("resume_ms")
        if (
            not isinstance(name, str)
            or name not in _RULES
            or name not in rules
            or type(until) is not int
            or until <= bar
        ):
            return None
        row = {"rule": name, "resume_ms": until}
        if "reason" in lock:
            # Only a close whose result cannot be established locks under a reason of its own.
            if lock["reason"] != UNVERIFIED:
                return None
            row["reason"] = UNVERIFIED
        rows.append(row)
    return rows


def _check(row, rules, record):
    if record is None:
        return
    bar, status = record
    if (
        type(bar) is not int
        or bar < 0
        or not isinstance(status, dict)
        or set(status) != _RECEIPT_KEYS
        or type(status.get("version")) is not int
        or status.get("version") != 1
    ):
        return
    locks = status.get("locks")
    state = status.get("status")
    reason = status.get("reason")
    if not isinstance(locks, list):
        return
    if state == "unknown":
        # The tick could not evaluate the rules and held new buys under this reason.
        if not locks and reason in (UNAVAILABLE, UNREADABLE):
            row.update(bar_ms=bar, reason=reason)
        return
    if state not in ("locked", "clear") or bool(locks) != (state == "locked"):
        return
    rows = _locks(locks, rules, bar)
    if rows is None or reason != (rows[0].get("reason", rows[0]["rule"]) if rows else None):
        return
    row.update(status=state, bar_ms=bar, reason=reason, locks=rows)


def _latest_checks(home, refs):
    """The last recorded check of each run in ``refs``, in journal order; None when a month cannot be read.

    The journal is read as the tick reads it for these rules
    (``run.protections``): a line that is not JSON (a torn write) is skipped,
    and a file that cannot be read or decoded makes every check unknown.
    """
    directory = Path(home) / "journal"
    latest = {}
    for path in sorted(directory.glob("*.jsonl")) if directory.is_dir() else []:
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, ValueError):
            return None
        for line in lines:
            try:
                record = json.loads(line)
            except (ValueError, RecursionError):
                continue
            if not isinstance(record, dict) or record.get("kind") != "tick":
                continue
            detail = record.get("detail")
            if not isinstance(detail, dict) or detail.get("mode") != "paper":
                continue
            ref = detail.get("protection_ref")
            if isinstance(ref, str) and ref in refs:
                latest[ref] = record.get("bar_ts"), detail.get("protections")
    return latest


def protection_report(home):
    status, arms, dropped = paper._capital_config(home)
    if status == paper.CAPITAL_CONFIG_UNREADABLE or dropped:
        raise ValueError("unavailable_config")
    rows, active = [], {}
    for arm in arms:
        if arm.mode != "paper":
            continue
        row = {
            "venue": arm.venue,
            "pair": arm.pair,
            "pack": arm.pack_id,
            "status": "unknown",
            "reason": None,
            "locks": [],
            "bar_ms": None,
        }
        rows.append(row)
        try:
            risk = armed_pack_dict(home, arm).get("risk")
            if not isinstance(risk, dict):
                continue
            rules = risk.get("protections")
            if not rules:
                # As the tick reads it: an empty entry protects nothing.
                row.update(status="not_configured")
                continue
            ref = protection_ref(arm, rules) if isinstance(rules, dict) else None
            if ref is not None:
                active[ref] = row, rules
        except (OSError, ValueError, RecursionError, AttributeError):
            continue
    if active:
        latest = _latest_checks(home, active)
        if latest is not None:
            for ref, (row, rules) in active.items():
                _check(row, rules, latest.get(ref))
    return {"schema_version": 1, "runs": rows}
