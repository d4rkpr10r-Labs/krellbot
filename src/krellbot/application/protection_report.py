"""Read the latest recorded spot protection check for each current paper arm.

The report follows the run's latest evaluation in journal order, by venue,
pack and pair: a paper tick record that shows what the run owned after it
(``owned_qty_after``), which is each tick's own record and an operator
close. It counts only when that record carries a check that names this run
and the rules it checked (``run.protections.protection_ref``), so a new run,
changed rules, rules changed back, or a tick or close that ran without these
rules never leaves an earlier check standing. A record whose bar is lower
than the bar of one before it, or no higher than a bar in an earlier
month's file (a clock set back or ahead across a month's end), cannot show
which check is the latest, so the run stays unknown. One file holds its
records in the order they were written, so a close and then a check of the
same bar there leave the check standing. Only a version 1 receipt of the
exact shape ``domain.protections`` writes is read. Anything else, and a
journal month that cannot be read (a later check may be in it), leaves the
run unknown. The read never runs a check and never writes.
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


def _latest_evaluations(home, runs):
    """For each run in ``runs``, its last evaluation and the bars of the ones before it.

    Each is ``(highest bar in an earlier month's file, highest bar earlier in
    its own file, bar, detail, file)``. A run is its venue, pack and pair. The
    journal is read as the tick reads it for these rules
    (``run.protections``): a line that is not JSON (a torn write) is skipped,
    and a file that cannot be read or decoded makes every check unknown
    (None).
    """
    directory = Path(home) / "journal"
    latest = {}
    for index, path in enumerate(sorted(directory.glob("*.jsonl")) if directory.is_dir() else []):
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
            if not isinstance(detail, dict) or detail.get("mode") != "paper" or "owned_qty_after" not in detail:
                continue
            run = record.get("venue"), record.get("pack"), detail.get("pair")
            if not all(isinstance(part, str) for part in run) or run not in runs:
                continue
            earlier, here, bar, _, seen = latest.get(run, (-1, -1, -1, None, index))
            bar = bar if type(bar) is int else -1
            # In a later file, every record before this one is in an earlier file.
            earlier, here = (earlier, max(here, bar)) if seen == index else (max(earlier, here, bar), -1)
            latest[run] = earlier, here, record.get("bar_ts"), detail, index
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
                active[arm.venue, arm.pack_id, arm.pair] = ref, row, rules
        except (OSError, ValueError, RecursionError, AttributeError):
            continue
    latest = _latest_evaluations(home, active) if active else {}
    for run, (ref, row, rules) in active.items():
        if latest is None or run not in latest:
            continue
        earlier, here, bar, detail, _ = latest[run]
        # Only a check of this run and these rules stands for the run, and only when no record before it has a
        # later bar, nor the same bar in an earlier month's file: a clock set ahead files a check after what followed.
        if detail.get("protection_ref") == ref and not (type(bar) is int and (bar <= earlier or bar < here)):
            _check(row, rules, (bar, detail.get("protections")))
    return {"schema_version": 1, "runs": rows}
