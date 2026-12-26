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


def record_mark(home, venue, market, side, price, stamp, *, hours=None):
    """Only validated book bids or closed spot candles enter this cache.

    An event bid comes with its market's trading hours, ``(opened, closed)`` with the close exclusive or ``math.inf``,
    and was read within them (ADR 1173). In the same lock hold, a cached bid read outside them loses its price and
    keeps its time, unless this read replaces it. With ``stamp`` None the call only withdraws, and takes the lock only
    to do so.
    """
    key = [venue, market, side]
    path = _mark_path(home, key)
    if stamp is None and not _cached_outside(path, key, hours):
        return
    with home_file_lock(home, ".observed-marks.lock") as acquired:
        if not acquired:
            raise ValueError("mark_lock_busy")
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            old = json.loads(path.read_bytes())
            if stamp is None or (old["key"] == key and stamp < old["at_ms"] <= time.time_ns() // 1_000_000):
                # The cached mark stays, unless it is a bid read outside the hours.
                if not _outside(old, key, hours):
                    return
                price, stamp = None, old["at_ms"]
        except (FileNotFoundError, KeyError, ValueError, TypeError, RecursionError):
            if stamp is None:
                return
        row = {"key": key, "price": None if price is None else format(price, "f"), "at_ms": stamp}
        atomic_write(path, json.dumps(row, sort_keys=True).encode(), mode=0o600)


def _outside(row, key, hours):
    """Whether a cached mark is a bid for ``key`` read outside the trading hours ``(opened, closed)``."""
    if hours is None or row["key"] != key or row["price"] is None:
        return False
    stamp = row["at_ms"]
    return type(stamp) is int and not hours[0] <= stamp < hours[1]


def _cached_outside(path, key, hours):
    # Without the lock, as every reader: a mark that cannot be read already reads unknown, so none is withdrawn.
    try:
        return _outside(json.loads(path.read_bytes()), key, hours)
    except (OSError, KeyError, ValueError, TypeError, RecursionError):
        return False


def read_mark(home, venue, market, side, *, now_ms, age):
    key = [venue, market, side]
    try:
        row = json.loads(_mark_path(home, key).read_bytes())
        if not isinstance(row["price"], str) or len(row["price"]) > 64:
            raise ValueError
        price = parse_fixed_point("observation", row["price"], max_places=32)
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


def _valuation(home, pool, now_ms, age):
    """One observed-price rule for the dashboard and automatic loss gate."""
    if pool["pool_id"].startswith("forward:"):
        from krellbot.application.forward import valuation

        return valuation(pool, now_ms, age)  # Its own submitted closes. They never enter or read this cache.
    spot = pool["pool_id"].startswith("spot:")
    complete = (
        age is not None
        and pool["status"] in ("recorded", "matches")
        and pool["realized_after_fees"] is not None
        and pool["open_cost"] is not None
    )
    state = "fresh" if complete else "unknown"
    total = Decimal(0)
    for position in pool["positions"]:
        price = stamp = None
        mark = "unknown"
        # A paused, closed or determined market stays pending until it settles. Its last mark ages out.
        if complete and position["quantity"] is not None and position["status"] in ("open", "pending"):
            mark, price, stamp = read_mark(
                home, pool["venue"], position["market"], "spot" if spot else position["side"], now_ms=now_ms, age=age
            )
        position["valuation"] = {
            "source": "closed_candle" if spot else "held_bid",
            "state": mark,
            "observed_ms": stamp,
            "price": format(price, "f") if price is not None else None,
            "fresh_for_ms": stamp + age * 1000 - now_ms if price is not None else 0,
        }
        if price is None:
            if state != "unknown":
                state = mark
        else:
            total += Decimal(position["quantity"]) * price
    if state != "fresh":
        return {"state": state, "open_value": None, "net_after_fees": None}
    net = Decimal(pool["realized_after_fees"]) + total - Decimal(pool["open_cost"])
    return {"state": state, "open_value": format(total, "f"), "net_after_fees": format(net, "f")}


def value_pools(home, pools):
    """Attach current observed prices to the newly projected pools. Never write on a read."""
    try:
        age = _policy(home)["max_age_seconds"]
    except (ValueError, OSError):
        age = None
    now = time.time_ns() // 1_000_000
    with localcontext() as ctx:
        ctx.prec = 128
        ctx.traps[Inexact] = True
        for pool in pools:
            try:
                pool["valuation"] = _valuation(home, pool, now, age)
            except (ArithmeticError, TypeError, ValueError):
                pool["valuation"] = _valuation(home, pool, now, None)


def _usage(home, pools, unit, limit, now_ms, age):
    pnl = Decimal(0)
    status = "clear"
    for pool in pools:
        if pool["currency"] != unit:
            continue
        valuation = _valuation(home, pool, now_ms, age)
        if valuation["state"] == "unknown":
            return {"state": "unknown", "loss": None}
        if valuation["state"] == "stale":
            status = "stale"
        else:
            net = Decimal(valuation["net_after_fees"])
            # A forward account's submitted closes can add a loss but never offset another pool's.
            pnl += min(net, Decimal(0)) if pool["pool_id"].startswith("forward:") else net
    if status != "clear":
        return {"state": status, "loss": None}
    loss = max(Decimal(0), -pnl)
    return {"state": "breach" if loss >= Decimal(limit) else "clear", "loss": format(loss, "f")}


def _fresh_for(pools, unit):
    """The figure's time left: its oldest mark's, from the pass that valued them. None without an open holding."""
    left = [
        position["valuation"]["fresh_for_ms"]
        for pool in pools
        if pool["currency"] == unit
        for position in pool["positions"]
    ]
    return min(left, default=None)


def report(home):
    from krellbot.application.exposure import paper_exposure

    policy = _policy(home)
    usage = {}
    # How long each loss figure holds, in milliseconds from now_ms. A stale or unknown loss has no figure: none.
    fresh_for_ms = {}
    if policy["limits"]:
        with localcontext() as ctx:
            ctx.prec = 128
            ctx.traps[Inexact] = True
            snapshot = paper_exposure(home, observed=False)
            now_ms = time.time_ns() // 1_000_000
            for unit, limit in policy["limits"].items():
                if "unavailable" in snapshot["sources"].values():
                    usage[unit] = {"state": "unknown", "loss": None}
                else:
                    usage[unit] = _usage(home, snapshot["pools"], unit, limit, now_ms, policy["max_age_seconds"])
                fresh_for_ms[unit] = 0 if usage[unit]["loss"] is None else _fresh_for(snapshot["pools"], unit)
    return {"schema_version": 1, **policy, "usage": usage, "fresh_for_ms": fresh_for_ms}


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
