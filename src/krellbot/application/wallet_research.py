"""Explicit, keyless Polymarket trade snapshots. No account or execution interfaces."""

from __future__ import annotations

import hashlib
import http.client
import json
import re
from decimal import Decimal, localcontext

from krellbot import paths
from krellbot.application.markets import prediction_offline
from krellbot.domain.replay_arithmetic import replay_context
from krellbot.run.lock import TickLock
from krellbot.tls import ssl_context

_ADDRESS = re.compile(r"0x[0-9a-fA-F]{40}")
_ID = re.compile(r"0x[0-9a-fA-F]{64}")
_MAX_BYTES = 1024 * 1024
_MAX_FILE = 4 * _MAX_BYTES
_FIELDS = ("asset", "side", "conditionId", "transactionHash", "size", "price", "timestamp")


class Conflict(ValueError):
    """Untracked wallet, busy writer, stale history, or refresh too soon."""


def _bytes(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(data):
    return hashlib.sha256(_bytes(data)).hexdigest()


def address(raw):
    if not isinstance(raw, str) or not _ADDRESS.fullmatch(raw):
        raise ValueError
    return raw.lower()


def _unique(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError
    return obj


def _invalid(_):
    raise ValueError


def _read(key):
    """Fixed host, no redirects or ambient authentication. Discard all public prose."""
    conn = http.client.HTTPSConnection("data-api.polymarket.com", timeout=5, context=ssl_context())
    try:
        conn.request("GET", f"/trades?user={address(key)}&limit=100&takerOnly=false")
        response = conn.getresponse()
        if response.status != 200:
            raise OSError
        raw = response.read(_MAX_BYTES + 1)
        if len(raw) > _MAX_BYTES:
            raise ValueError
        rows = json.loads(raw, object_pairs_hook=_unique, parse_float=Decimal, parse_constant=_invalid)
        if not isinstance(rows, list) or len(rows) > 100:
            raise ValueError
        return rows
    finally:
        conn.close()


def _amount(raw, upper):
    if type(raw) not in (str, Decimal, int) or len(str(raw)) > 48:
        raise ValueError
    if isinstance(raw, str) and not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", raw):
        raise ValueError
    arithmetic = replay_context()
    arithmetic.prec = 48  # Keep the canonical wallet history representation.
    with localcontext(arithmetic):
        n = Decimal(raw)
        if not n.is_finite() or not 0 < n < upper or n.as_tuple().exponent < -18:
            raise ValueError
        return format(n.normalize(), "f")


def _trade(key, row, seen):
    if not isinstance(row, dict) or address(row["proxyWallet"]) != key:
        raise ValueError
    asset = row["asset"]
    if (
        type(seen) is not int
        or not isinstance(asset, str)
        or not re.fullmatch(r"[1-9][0-9]{0,77}", asset)
        or int(asset) >= 2**256
        or row["side"] not in ("BUY", "SELL")
        or type(row["timestamp"]) is not int
        or not 0 < row["timestamp"] <= seen // 1000
    ):
        raise ValueError
    item = {k: row[k] for k in _FIELDS}
    for field in ("conditionId", "transactionHash"):
        if not _ID.fullmatch(item[field]):
            raise ValueError
        item[field] = item[field].lower()
    item.update(size=_amount(item["size"], 10**15), price=_amount(item["price"], 1))
    return {**item, "first_seen_ms": seen, "sha256": digest([key, item])}


def _wallet(key, rows, stamp, count):
    ordered = sorted(rows, key=lambda leg: (-leg["timestamp"], leg["sha256"]))[:500]
    return {
        "address": key,
        "last_read_ms": stamp,
        "received": count,
        "trades": ordered,
        "history_sha256": digest([key, ordered]),
    }


def _restore(item):
    key = address(item["address"])
    stamp, count, rows = item["last_read_ms"], item["received"], item["trades"]
    if (
        type(count) is not int
        or not 0 <= count <= 100
        or not isinstance(rows, list)
        or len(rows) > 500
        or (stamp is None and (rows or count))
        or (stamp is not None and (type(stamp) is not int or not 0 < stamp <= 253402300799999))
    ):
        raise ValueError
    unique = {}
    for row in rows:
        leg = _trade(key, {**row, "proxyWallet": key}, row["first_seen_ms"])
        if leg["first_seen_ms"] > stamp:
            raise ValueError
        unique[leg["sha256"]] = leg
    return _wallet(key, unique.values(), stamp, count)


def _pack(wallets):
    data = {"version": 1, "wallets": sorted(wallets, key=lambda item: item["address"])}
    return _bytes({**data, "sha256": digest(data)})


def _path(home):
    return home / "markets" / "polymarket-wallets-v1.json"


def snapshot(home):
    try:
        with _path(home).open("rb") as source:
            raw = source.read(_MAX_FILE + 1)
    except FileNotFoundError:
        return {"version": 1, "wallets": []}
    try:
        if len(raw) > _MAX_FILE:
            raise ValueError
        items = json.loads(raw)["wallets"]
        if not isinstance(items, list) or len(items) > 8:
            raise ValueError
        wallets = [_restore(item) for item in items]
        if len({w["address"] for w in wallets}) != len(wallets) or raw != _pack(wallets):
            raise ValueError
        return {"version": 1, "wallets": wallets}
    except (ValueError, TypeError, KeyError, ArithmeticError, RecursionError):
        raise OSError("Invalid wallet history") from None


def change(home, body, clock_ms):
    if set(body) != {"action", "address"}:
        raise ValueError
    action, key = body["action"], address(body["address"])
    if action not in ("track", "remove", "refresh"):
        raise ValueError
    with TickLock(home, "wallet-research") as locked:
        if not locked:
            raise Conflict
        items = {item["address"]: item for item in snapshot(home)["wallets"]}
        if action == "track":
            if key not in items and len(items) >= 8:
                raise Conflict
            items.setdefault(key, _wallet(key, [], None, 0))
        elif key not in items:
            raise Conflict
        elif action == "remove":
            del items[key]
        else:
            if prediction_offline():
                raise PermissionError
            previous = items[key]["last_read_ms"]
            if previous is not None and clock_ms() - previous < 15000:
                raise Conflict
            legs = {leg["sha256"]: leg for leg in items[key]["trades"]}
            try:
                incoming = _read(key)
                seen = clock_ms()
                if not 0 < seen <= 253402300799999 or (previous is not None and seen <= previous):
                    raise ValueError
                for row in incoming:
                    leg = _trade(key, row, seen)
                    legs.setdefault(leg["sha256"], leg)
            except (
                ValueError,
                TypeError,
                KeyError,
                ArithmeticError,
                RecursionError,
                http.client.HTTPException,
                OSError,
            ):
                raise OSError("Wallet observation failed") from None
            items[key] = _wallet(key, legs.values(), seen, len(incoming))
        path = _path(home)
        path.parent.mkdir(parents=True, exist_ok=True)
        paths.atomic_write(path, _pack(items.values()))
        return {"version": 1, "wallets": [items[key] for key in sorted(items)]}
