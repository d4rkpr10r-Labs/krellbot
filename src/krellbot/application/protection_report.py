"""Read the latest recorded spot protection check for each current paper arm."""

from krellbot import journal
from krellbot.application import paper
from krellbot.run import armed_pack_dict
from krellbot.run.protections import protection_ref

_RULES = {"cooldown", "stoploss_guard", "drawdown_lock", "low_profit_lock"}


def _check(row, rules, record):
    if record is None:
        return
    bar, status = record
    if (
        type(bar) is not int
        or bar < 0
        or not isinstance(status, dict)
        or type(status.get("version")) is not int
        or status.get("version") != 1
    ):
        return
    locks = status.get("locks")
    state = status.get("status")
    if not isinstance(locks, list) or state not in ("locked", "clear") or bool(locks) != (state == "locked"):
        return
    rows = []
    for lock in locks:
        if not isinstance(lock, dict):
            return
        name = lock.get("rule")
        until = lock.get("resume_ms")
        if (
            not isinstance(name, str)
            or name not in _RULES
            or name not in rules
            or type(until) is not int
            or until <= bar
        ):
            return
        rows.append({"rule": name, "resume_ms": until})
    if status.get("reason") != (rows[0]["rule"] if rows else None):
        return
    row.update(status=state, bar_ms=bar, locks=rows)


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
            "locks": [],
            "bar_ms": None,
        }
        rows.append(row)
        try:
            risk = armed_pack_dict(home, arm).get("risk")
            if not isinstance(risk, dict):
                continue
            if "protections" not in risk:
                row.update(status="not_configured")
                continue
            rules = risk["protections"]
            if isinstance(rules, dict):
                active[protection_ref(arm, rules)] = row, rules
        except (OSError, ValueError, RecursionError, AttributeError):
            continue
    if active:
        latest = {}
        for record in journal.read_records_lenient(home):
            detail = record.get("detail")
            if record.get("kind") != "tick" or not isinstance(detail, dict) or detail.get("mode") != "paper":
                continue
            ref = detail.get("protection_ref")
            if isinstance(ref, str) and ref in active:
                latest[ref] = record.get("bar_ts"), detail.get("protections")
        for ref, (row, rules) in active.items():
            _check(row, rules, latest.get(ref))
    return {"schema_version": 1, "runs": rows}
