"""Local progress for operator-stepped accounts. Never submit a bar or read a provider."""

from __future__ import annotations

import re
import stat
from functools import lru_cache

from krellbot.application import forward, forward_maker
from krellbot.data.candles import TF_MS


def _version(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_size > forward.MAX_FILE_BYTES:
        raise ValueError("not a bounded account file")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@lru_cache(maxsize=128)
def _account(home, path, version):
    """Cache only the verified summary for an unchanged account file."""
    if not re.fullmatch("[0-9a-f]{64}", path.stem):
        raise ValueError("invalid_account_key")
    kind = forward._head(path)["kind"]
    if kind == "maker":
        _, body = forward_maker._load(home, path.stem)
        market = body["market"]
        venue, pairs = market["venue"], (market["pair"],)
        status = forward_maker._status(body)
        stamp = body["history"]["books"][-1]["observed_ms"]
        checked = max(stamp, body["snapshots"][-1][0], body["close_ms"] or 0)
        step = None
    else:
        head, body = forward._load(home, path.stem)
        tape = body["tape"]
        venue = tape["venue"]
        markets = forward._markets(tape)
        declared = {market["pair"] for market in body["pack"]["markets"] if market["venue"] == venue}
        if (
            head["pool"]["venue"] != venue
            or tape["timeframe"] != body["pack"]["timeframe"]
            or not markets.keys() <= declared
            or (kind == "basket" and markets.keys() != declared)
        ):
            raise ValueError("unverified account market")
        openings = {frames[-1]["ts_ms"] for frames in markets.values()}
        if len(openings) != 1:
            raise ValueError("unverified account close")
        (opening,) = openings
        if type(opening) is not int or not 0 <= opening < 10**15:
            raise ValueError("unverified account close")
        pairs = tuple(sorted(markets))
        status = forward._status(body, head["pool"])
        step = TF_MS[tape["timeframe"]]
        stamp = checked = opening + step
    if (
        status not in ("active", "closing", "closed")
        or not re.fullmatch("[a-z0-9_-]{1,48}", venue)
        or not 1 <= len(pairs) <= 4
        or not all(re.fullmatch("[A-Z0-9./_-]{1,48}", pair) for pair in pairs)
        or not all(type(ms) is int and 0 < ms < 8_640_000_000_000_000 for ms in (stamp, checked))
        or checked < stamp
        or _version(path) != version
    ):
        raise ValueError("unverified_manual_account")
    return kind, venue, pairs, status, stamp, step, checked


def _health(now, checked, step):
    if now < checked:
        return "clock_error"
    if step is None:
        return "new_book"
    if now < checked + step:
        return "waiting"
    return "due" if now < checked + 2 * step else "catch_up"


def manual_facts(home):
    """Collect receipts before the operations snapshot reads its clock."""
    facts = []
    closed = 0
    unavailable = False
    root = home / "run" / "forward-v1"
    try:
        paths = sorted(path for path in root.iterdir() if path.suffix == ".json")
    except FileNotFoundError:
        paths = []
    except OSError:
        paths, unavailable = [], True
    for path in paths:
        try:
            kind, venue, pairs, state, stamp, step, checked = _account(home, path, _version(path))
        except (
            forward.Refusal,
            forward_maker.Refusal,
            ValueError,
            KeyError,
            TypeError,
            IndexError,
            AttributeError,
            OSError,
            ArithmeticError,
            RecursionError,
        ):
            unavailable = True
            continue
        if state == "closed":
            closed += 1
            continue
        facts.append((kind, venue, pairs, state, stamp, step, checked, path.stem))
    return facts, unavailable, closed


def manual_status(facts, now_ms):
    accounts, unavailable, closed = facts
    rows = [
        {
            "kind": kind,
            "venue": venue,
            "markets": list(pairs),
            "state": state,
            "health": _health(now_ms, checked, step),
            "last_ms": stamp,
            "next_ms": stamp + step if step else None,
            "revision": None if kind == "maker" else revision[:12],
        }
        for kind, venue, pairs, state, stamp, step, checked, revision in accounts
    ]
    rows.sort(key=lambda row: (row["state"] != "closing", row["last_ms"]))
    return {"accounts": rows, "unavailable": unavailable, "closed": closed}
