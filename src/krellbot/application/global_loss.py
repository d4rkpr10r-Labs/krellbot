"""Paper-only local loss budgets. Never pool unlike settlement currencies."""

from __future__ import annotations

import hashlib
import json
import re
import time
from decimal import Decimal, Inexact, localcontext

from krellbot.config import home_file_lock
from krellbot.domain.event_prices import parse_fixed_point
from krellbot.paths import atomic_write


def _policy_path(home):
    return home / "run" / "paper-loss-v1.json"


def enabled(home):
    try:
        return bool(_policy(home)["limits"])
    except (OSError, ValueError):
        return True


def _validate(data):
    if not isinstance(data, dict) or set(data) != {"revision", "limits", "max_age_seconds"}:
        raise ValueError("invalid_policy")
    limits = data["limits"]
    age = data["max_age_seconds"]
    if (
        type(data["revision"]) is not int
        or data["revision"] < 0
        or type(age) is not int
        or not 1 <= age <= 604800
        or not isinstance(limits, dict)
        or len(limits) > 32
    ):
        raise ValueError("invalid_policy")
    for unit, limit in limits.items():
        if not re.fullmatch("pUSD|[A-Z][A-Z0-9]{1,11}", unit) or parse_fixed_point("loss", limit, max_places=12) <= 0:
            raise ValueError("invalid_policy")


def _policy(home):
    try:
        data = json.loads(_policy_path(home).read_bytes())
        _validate(data)
        return data
    except FileNotFoundError:
        return {"revision": 0, "limits": {}, "max_age_seconds": 300}
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError("loss_policy_unknown") from exc


def save(home, data):
    """Called with the entry lock held, including the subsequent breach check."""
    _validate(data)
    if data["revision"] != _policy(home)["revision"]:
        raise ValueError("loss_policy_changed")
    path = _policy_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {**data, "revision": data["revision"] + 1}
    atomic_write(path, json.dumps(body, sort_keys=True).encode(), mode=0o600)


def _mark_path(home, key):
    digest = hashlib.sha256(json.dumps(key).encode()).hexdigest()
    return home / "run" / "observed-marks-v1" / (digest + ".json")


def record_mark(home, venue, market, side, price, stamp):
    """Only validated book bids or closed spot candles enter this cache."""
    key = [venue, market, side]
    path = _mark_path(home, key)
    with home_file_lock(home, ".observed-marks.lock") as acquired:
        if not acquired:
            raise ValueError("mark_lock_busy")
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            old = json.loads(path.read_bytes())
            if old["key"] == key and stamp < old["at_ms"] <= time.time_ns() // 1_000_000:
                return
        except (FileNotFoundError, KeyError, ValueError, TypeError, RecursionError):
            pass
        row = {"key": key, "price": None if price is None else format(price, "f"), "at_ms": stamp}
        atomic_write(path, json.dumps(row, sort_keys=True).encode(), mode=0o600)


def read_mark(home, venue, market, side, *, now_ms, age):
    key = [venue, market, side]
    try:
        row = json.loads(_mark_path(home, key).read_bytes())
        price = Decimal(row["price"])
        stamp = row["at_ms"]
        if (
            row["key"] != key
            or type(stamp) is not int
            or stamp <= 0
            or stamp > now_ms
            or not price.is_finite()
            or price <= 0
            or (side != "spot" and price > 1)
        ):
            raise ValueError
        if now_ms - stamp > age * 1000:
            return "stale", None, stamp
        return "fresh", price, stamp
    except (KeyError, ValueError, ArithmeticError, TypeError, OSError, RecursionError):
        return "unknown", None, None


def _usage(home, pools, unit, limit, now_ms, age):
    pnl = Decimal(0)
    status = "clear"
    for pool in pools:
        if pool["currency"] != unit:
            continue
        if pool["status"] not in ("recorded", "matches") or pool["realized_after_fees"] is None:
            return {"state": "unknown", "loss": None}
        pnl += Decimal(pool["realized_after_fees"])
        for position in pool["positions"]:
            side = "spot" if pool["pool_id"].startswith("spot:") else position["side"]
            state, price, _ = read_mark(home, pool["venue"], position["market"], side, now_ms=now_ms, age=age)
            if state == "unknown" or position["cost_basis"] is None or position["quantity"] is None:
                return {"state": "unknown", "loss": None}
            if state == "stale":
                status = "stale"
            else:
                pnl += Decimal(position["quantity"]) * price - Decimal(position["cost_basis"])
    if status != "clear":
        return {"state": status, "loss": None}
    loss = max(Decimal(0), -pnl)
    return {"state": "breach" if loss >= Decimal(limit) else "clear", "loss": format(loss, "f")}


def report(home):
    from krellbot.application.exposure import paper_exposure

    policy = _policy(home)
    usage = {}
    if policy["limits"]:
        with localcontext() as ctx:
            ctx.prec = 128
            ctx.traps[Inexact] = True
            snapshot = paper_exposure(home)
            now_ms = time.time_ns() // 1_000_000
            for unit, limit in policy["limits"].items():
                if "unavailable" in snapshot["sources"].values():
                    usage[unit] = {"state": "unknown", "loss": None}
                else:
                    usage[unit] = _usage(home, snapshot["pools"], unit, limit, now_ms, policy["max_age_seconds"])
    return {"schema_version": 1, **policy, "usage": usage}


def refusal(home):
    reasons = {r["state"] for r in report(home)["usage"].values()}
    for state in ("breach", "unknown", "stale"):
        if state in reasons:
            return "paper_loss_" + state
    return None


def record_close(home, venue, pair, pack, bar):
    from krellbot.data.candles import TF_MS

    try:
        closed = int(bar.ts_ms) + TF_MS[pack["timeframe"]]
        if closed <= time.time_ns() // 1_000_000:
            record_mark(home, venue, pair, "spot", Decimal(str(bar.close)), closed)
    except (KeyError, TypeError, ArithmeticError, ValueError, OSError):
        # An unavailable price cannot interrupt an exit. The last good price ages out.
        return
