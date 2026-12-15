"""Local progress for operator-stepped accounts. Never submit a bar or read a provider."""

from __future__ import annotations

import re
from functools import lru_cache

from krellbot.application import forward, forward_maker
from krellbot.data.candles import TF_MS


def _version(path):
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


@lru_cache(maxsize=128)
def _account(path, maker, version):
    """Avoid decoding a long unchanged tape for every status push. Cache only the summary."""
    if not re.fullmatch("[0-9a-f]{64}", path.stem):
        raise ValueError("invalid_account_key")
    if maker:
        row = forward_maker._load(path)["steps"][-1]
        venue = row["market"]["venue"]
        pairs = (row["market"]["pair"],)
        kind, status = "maker", row["status"]
        stamp, step = row["observed_ms"], None
        checked = row["committed_ms"]
    else:
        row, receipt = forward._load(path)
        tape = row["tape"]
        venue = tape["venue"]
        kind = "margin" if "marks" in tape else "basket" if "series" in tape else "grid"
        pairs = tuple(sorted(tape["series"])) if kind == "basket" else (tape["pair"],)
        status = forward._view(row, receipt)["status"]
        stamp = checked = forward._close_ms(tape)
        step = TF_MS[tape["timeframe"]]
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


def manual_status(home, now_ms):
    rows = []
    closed = 0
    unavailable = False
    for maker, root in ((False, forward._root(home)), (True, home / "run" / "maker-v1")):
        try:
            paths = sorted(p for p in root.iterdir() if p.suffix == ".json")
        except FileNotFoundError:
            continue
        except OSError:
            unavailable = True
            continue
        for path in paths:
            try:
                kind, venue, pairs, state, stamp, step, checked = _account(path, maker, _version(path))
            except (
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
            rows.append(
                {
                    "kind": kind,
                    "venue": venue,
                    "markets": list(pairs),
                    "state": state,
                    "health": _health(now_ms, checked, step),
                    "last_ms": stamp,
                    "next_ms": stamp + step if step else None,
                    "revision": None if maker else path.stem[:12],
                }
            )
    rows.sort(key=lambda row: (row["state"] != "closing", row["last_ms"]))
    return {"accounts": rows, "unavailable": unavailable, "closed": closed}
