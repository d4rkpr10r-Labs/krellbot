"""Paper-only local loss budgets. Never pool unlike settlement currencies."""

from __future__ import annotations

import hashlib
import json
import re
import time
from contextlib import ExitStack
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


def _proof(path, data, window):
    # A changed cutoff can accompany a byte-identical mark. Bind this local replacement too.
    stat = path.stat()
    terms = json.dumps([stat.st_ino, stat.st_mtime_ns, window]).encode()
    digest = hashlib.sha256(data + b"\0" + terms).hexdigest()
    return json.dumps({"window": window, "sha256": digest}, sort_keys=True).encode()


def _load_mark(path, key):
    side = key[-1]
    if side != "spot":
        try:
            data = path.with_suffix(".pending-v1").read_bytes()
        except FileNotFoundError:
            pass
        else:
            # Even a first write may have stopped before the quote existed.
            if not data.isdigit() or len(data) > 20:
                raise OSError("invalid_pending_mark_clock")
            floor = int(data)
            # An interrupted fallback may have replaced the quote with
            # a newer failed check but left an earlier pending file.
            try:
                failed = json.loads(path.read_bytes())
            except FileNotFoundError:
                pass
            except (ValueError, RecursionError) as exc:
                raise OSError("invalid_pending_mark") from exc
            else:
                if isinstance(failed, dict) and failed.get("price") is None and type(failed.get("at_ms")) is int:
                    floor = max(floor, failed["at_ms"])
            return {"key": key, "price": None, "at_ms": floor}
    data = path.read_bytes()
    row = json.loads(data)
    if side != "spot":
        try:
            proof = path.with_suffix(".window-v1").read_bytes()
            window = json.loads(proof)["window"]
            if proof != _proof(path, data, window):
                raise ValueError
            row["trading_window_ms"] = window
        except (KeyError, TypeError, ValueError, OSError, RecursionError):
            # Retain the clock floor even if publication stopped between replacements.
            return {"key": row["key"], "price": None, "at_ms": row["at_ms"]}
    return row


def _merge_mark(old, row):
    """Keep depth and market clocks monotone independently across runs."""
    if old["key"] != row["key"] or old["at_ms"] > time.time_ns() // 1_000_000:
        return row
    delayed = row["at_ms"] < old["at_ms"]
    window, prior = row.get("trading_window_ms"), old.get("trading_window_ms")
    if window is not None:
        # A failed lookup may itself have seen a revised cutoff. Require a new market read.
        if old["price"] is None and window[2] <= old["at_ms"]:
            return None
        if isinstance(prior, list) and len(prior) == 3:
            if prior[:2] != list(window[:2]):
                if delayed or window[2] <= prior[2]:
                    # Conflicting hours require both a newer market and non-regressing depth.
                    return {
                        "key": row["key"],
                        "price": None,
                        "at_ms": max(row["at_ms"], old["at_ms"], window[2], prior[2]),
                    }
            elif delayed and window[2] > prior[2]:
                return {**old, "trading_window_ms": window}
            elif window[2] <= prior[2]:
                row["trading_window_ms"] = prior
    return None if delayed else row


def record_mark(home, venue, market, side, price, stamp, *, window=None):
    """Only validated book bids or closed spot candles enter this cache."""
    key = [venue, market, side]
    path = _mark_path(home, key)
    row = {"key": key, "price": None if price is None else format(price, "f"), "at_ms": stamp}
    if window is not None:
        row["trading_window_ms"] = window
    with home_file_lock(home, ".observed-marks.lock") as acquired:
        if not acquired:
            raise ValueError("mark_lock_busy")
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            old = _load_mark(path, key)
            row = _merge_mark(old, row)
        except (FileNotFoundError, KeyError, ValueError, TypeError, RecursionError):
            pass
        if row is not None:
            window = row.pop("trading_window_ms", None)
            data = json.dumps(row, sort_keys=True).encode()
            if side != "spot":
                # A revised cutoff can be newer than the depth timestamp.
                # Keep both clocks covered until the pair is fully published.
                pending = path.with_suffix(".pending-v1")
                floor = row["at_ms"] if window is None else max(row["at_ms"], window[2])
                # Publishing the floor *is* the invalidation: readers consult
                # it before the quote. Never retire the old proof first.
                try:
                    atomic_write(pending, str(floor).encode(), mode=0o600)
                except OSError:
                    # If the sidecar cannot be staged, atomically publish a
                    # failed check instead. Do not expose a price or silently
                    # continue the interrupted write.
                    failed = {"key": key, "price": None, "at_ms": floor}
                    atomic_write(path, json.dumps(failed, sort_keys=True).encode(), mode=0o600)
                    pending.unlink(missing_ok=True)
                    raise
                path.with_suffix(".window-v1").unlink(missing_ok=True)
            atomic_write(path, data, mode=0o600)
            if side != "spot" and window is not None and row["price"] is not None:
                atomic_write(path.with_suffix(".window-v1"), _proof(path, data, window), mode=0o600)
            if side != "spot":
                pending.unlink()


def read_mark(home, venue, market, side, *, now_ms, age):
    return _mark_with_close(home, venue, market, side, now_ms=now_ms, age=age)[0]


def _mark_with_close(home, venue, market, side, *, now_ms, age):
    """Read price and trading cutoff from the same snapshot, including on an idle workstation."""
    key = [venue, market, side]
    try:
        row = _load_mark(_mark_path(home, key), key)
        close = None
        if side != "spot":
            opened, close, observed = row["trading_window_ms"]
            if (
                any(type(t) is not int for t in (opened, close, observed))
                or not 0 <= opened <= observed <= now_ms < close
                or row["at_ms"] < opened
            ):
                raise ValueError
        return _mark_value(row, key, side, now_ms, age), close
    except (KeyError, ValueError, TypeError, OSError, RecursionError):
        return ("unknown", None, None), None


def _mark_value(row, key, side, now_ms, age):
    try:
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
        price = stamp = close = None
        mark = "unknown"
        if complete and position["quantity"] is not None and position["status"] == "open":
            (mark, price, stamp), close = _mark_with_close(
                home, pool["venue"], position["market"], "spot" if spot else position["side"], now_ms=now_ms, age=age
            )
        lifetime = stamp + age * 1000 - now_ms if price is not None else 0
        position["valuation"] = {
            "source": "closed_candle" if spot else "held_bid",
            "state": mark,
            "observed_ms": stamp,
            "price": format(price, "f") if price is not None else None,
            "fresh_for_ms": min(lifetime, close - now_ms) if close is not None else lifetime,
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
            pnl += Decimal(valuation["net_after_fees"])
    if status != "clear":
        return {"state": status, "loss": None}
    loss = max(Decimal(0), -pnl)
    return {"state": "breach" if loss >= Decimal(limit) else "clear", "loss": format(loss, "f")}


def report(home, *, admission=False):
    from krellbot.application.exposure import paper_exposure

    policy = _policy(home)
    usage = {}
    if policy["limits"]:
        with localcontext() as ctx, ExitStack() as locks:
            ctx.prec = 128
            ctx.traps[Inexact] = True
            snapshot = paper_exposure(home, observed=False)
            # Wait for publication before sampling the admission clock. Never lock a status read.
            if (
                admission
                and any(
                    p["currency"] in policy["limits"] and p["pool_id"].startswith("event:") and p["positions"]
                    for p in snapshot["pools"]
                )
                and not locks.enter_context(home_file_lock(home, ".observed-marks.lock"))
            ):
                raise ValueError("mark_lock_busy")
            now_ms = time.time_ns() // 1_000_000
            for unit, limit in policy["limits"].items():
                if "unavailable" in snapshot["sources"].values():
                    usage[unit] = {"state": "unknown", "loss": None}
                else:
                    usage[unit] = _usage(home, snapshot["pools"], unit, limit, now_ms, policy["max_age_seconds"])
    return {"schema_version": 1, **policy, "usage": usage}


def refusal(home):
    reasons = {r["state"] for r in report(home, admission=True)["usage"].values()}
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
