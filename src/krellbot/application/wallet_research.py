"""Explicit, keyless Polymarket trade snapshots. No account or execution interfaces."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from decimal import Decimal, localcontext

from krellbot import paths
from krellbot.application.markets import prediction_offline
from krellbot.domain.replay_arithmetic import replay_context
from krellbot.predictions.public_http import PredictionReadError, PublicPredictionTransport
from krellbot.run.lock import TickLock

# The shared public transport's host list for this one endpoint (ADR 0613).
SOURCE = "polymarket-trades"
TRADES = "https://data-api.polymarket.com/trades"
MAX_WALLETS = 8
MAX_LEGS = 500
PAGE = 100
REFRESH_MS = 15_000
_FIRST_S = 1_577_836_800  # 2020-01-01 UTC. Polymarket opened in 2020, so no trade or working clock reads earlier.
_FIRST_MS = _FIRST_S * 1000
_LAST_MS = 253402300799999  # The last millisecond of the year 9999.
_SKEW_S = 60  # Normal skew: a trade time up to this far after this computer's clock is saved as read.
_DAY_S = 86_400  # A trade time further ahead than this is a bad reply, not a clock that is behind.
_ADDRESS = re.compile(r"0x[0-9a-fA-F]{40}")
_ID = re.compile(r"0x[0-9a-fA-F]{64}")
_MAX_FILE = 4 * 1024 * 1024
_FIELDS = ("asset", "side", "conditionId", "transactionHash", "size", "price", "timestamp")


class _AfterClock(ValueError):
    """A trade dated more than normal skew, but at most a day, after the moment it was first seen."""


def _bytes(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(data):
    return hashlib.sha256(_bytes(data)).hexdigest()


def address(raw):
    """The lowercase form of one public 20-byte address. Anything else raises ValueError."""
    if not isinstance(raw, str) or not _ADDRESS.fullmatch(raw):
        raise ValueError
    return raw.lower()


def _unreadable():
    return PredictionReadError(503, "wallet_history_unreadable", "The saved wallet history could not be read.")


def _clock_error():
    return PredictionReadError(
        409, "wallet_clock_error", "This computer's clock is out of step with the wallet history. Check the clock."
    )


def _request(body):
    """The action and address of one change. Unknown fields or values raise a 400."""
    if set(body) != {"action", "address"} or body["action"] not in ("track", "remove", "refresh"):
        raise PredictionReadError(400, "invalid_wallet_request", "Choose track, refresh or remove for one address.")
    try:
        return body["action"], address(body["address"])
    except ValueError:
        raise PredictionReadError(
            400, "invalid_wallet_address", "Use a public address: 0x and 40 hexadecimal characters."
        ) from None


def _read(home, key, clock_ms, transport):
    """One public GET through the shared transport, paced with the worker's Polymarket reads.

    Failures of this host pause later refreshes only, through a record of its own. The transport turns
    network failures into PredictionReadError. An OSError here is local, such as an unwritable request
    budget, and the route names it as a storage failure.
    """
    from krellbot.application.observation_scheduler import DEFAULT_READS, RequestWindow

    window = RequestWindow(
        home,
        "polymarket",
        transport or PublicPredictionTransport(SOURCE),
        limit=DEFAULT_READS,
        clock_ms=clock_ms,
        pause_key=SOURCE,
    )
    try:
        return window.get_json(f"{TRADES}?user={key}&limit={PAGE}&takerOnly=false")
    except PredictionReadError as exc:
        if exc.status == 404:
            # The endpoint moved. "Not found" would read as an unknown wallet.
            raise PredictionReadError(
                502, "prediction_upstream_error", "The provider could not complete the market data request."
            ) from None
        raise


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
    """One leg bound to its wallet, first seen at `seen` by this computer's clock.

    Each time is kept as its own clock read it, so the trade time can be up to _SKEW_S after `seen`. A leg
    dated later than that, but at most a day after `seen`, raises _AfterClock. Any other malformed leg,
    including one dated before 2020 or further ahead, raises ValueError.
    """
    if not isinstance(row, dict) or address(row["proxyWallet"]) != key:
        raise ValueError
    asset = row["asset"]
    if (
        type(seen) is not int
        or not _FIRST_MS <= seen <= _LAST_MS
        or not isinstance(asset, str)
        or not re.fullmatch(r"[1-9][0-9]{0,77}", asset)
        or int(asset) >= 2**256
        or row["side"] not in ("BUY", "SELL")
        or type(row["timestamp"]) is not int
        or not _FIRST_S <= row["timestamp"] <= seen // 1000 + _DAY_S
    ):
        raise ValueError
    item = {k: row[k] for k in _FIELDS}
    for field in ("conditionId", "transactionHash"):
        if not _ID.fullmatch(item[field]):
            raise ValueError
        item[field] = item[field].lower()
    item.update(size=_amount(item["size"], 10**15), price=_amount(item["price"], 1))
    if item["timestamp"] > seen // 1000 + _SKEW_S:
        raise _AfterClock
    return {**item, "first_seen_ms": seen, "sha256": digest([key, item])}


def _wallet(key, rows, stamp, count):
    ordered = sorted(rows, key=lambda leg: (-leg["timestamp"], leg["sha256"]))[:MAX_LEGS]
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
        or not 0 <= count <= PAGE
        or not isinstance(rows, list)
        or len(rows) > MAX_LEGS
        or (stamp is None and (rows or count))
        or (stamp is not None and (type(stamp) is not int or not _FIRST_MS <= stamp <= _LAST_MS))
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
    """The saved panel. A damaged or unreadable history raises, and is never read as an empty one."""
    path = _path(home)
    try:
        with path.open("rb") as source:
            raw = source.read(_MAX_FILE + 1)
    except FileNotFoundError:
        if os.path.lexists(path):
            # A link to a history that moved, as for the capture archive.
            raise _unreadable() from None
        return {"version": 1, "wallets": []}
    except OSError:
        raise _unreadable() from None
    try:
        if len(raw) > _MAX_FILE:
            raise ValueError
        items = json.loads(raw)["wallets"]
        if not isinstance(items, list) or len(items) > MAX_WALLETS:
            raise ValueError
        wallets = [_restore(item) for item in items]
        if len({w["address"] for w in wallets}) != len(wallets) or raw != _pack(wallets):
            raise ValueError
        return {"version": 1, "wallets": wallets}
    except (ValueError, TypeError, KeyError, ArithmeticError, RecursionError):
        raise _unreadable() from None


def _refresh(home, wallet, clock_ms, transport):
    """Add the latest public page to one wallet. Any refusal leaves the saved history as it was."""
    key, previous = wallet["address"], wallet["last_read_ms"]
    now = clock_ms()
    if not _FIRST_MS <= now <= _LAST_MS:
        raise _clock_error()  # A clock from before Polymarket existed reads nothing.
    if previous is not None:
        waited = now - previous
        if waited < 0:
            raise _clock_error()
        if waited < REFRESH_MS:
            raise PredictionReadError(
                409,
                "wallet_refresh_too_soon",
                "Wait 15 seconds between refreshes of one address.",
                retry_after=math.ceil((REFRESH_MS - waited) / 1000),
            )
    rows = _read(home, key, clock_ms, transport)
    seen = clock_ms()
    if not _FIRST_MS <= seen <= _LAST_MS or (previous is not None and seen <= previous):
        raise _clock_error()
    legs = {leg["sha256"]: leg for leg in wallet["trades"]}
    try:
        if not isinstance(rows, list) or len(rows) > PAGE:
            raise ValueError
        for row in rows:
            leg = _trade(key, row, seen)
            # A leg seen before keeps the time Krellbot first saw it.
            legs.setdefault(leg["sha256"], leg)
    except _AfterClock:
        raise _clock_error() from None
    except (ValueError, TypeError, KeyError, ArithmeticError, RecursionError):
        raise PredictionReadError(
            502, "wallet_bad_response", "Polymarket returned trades that could not be checked. Nothing was saved."
        ) from None
    return _wallet(key, legs.values(), seen, len(rows))


def change(home, body, clock_ms, *, transport=None):
    """Track, refresh or remove one address. A refusal raises PredictionReadError; a storage failure, OSError."""
    action, key = _request(body)
    if action == "refresh" and prediction_offline():
        # Offline sample mode reads nothing, so fixture data never enters a public history.
        raise PredictionReadError(403, "prediction_offline", "Refresh requires public provider data.")
    with TickLock(home, "wallet-research") as locked:
        if not locked:
            raise PredictionReadError(409, "wallet_busy", "Another wallet change is still running.")
        wallets = {item["address"]: item for item in snapshot(home)["wallets"]}
        if action == "track":
            if key not in wallets and len(wallets) >= MAX_WALLETS:
                raise PredictionReadError(409, "wallet_limit", "Track at most eight addresses.")
            wallets.setdefault(key, _wallet(key, [], None, 0))
        elif key not in wallets:
            raise PredictionReadError(409, "wallet_not_tracked", "Track this address first.")
        elif action == "remove":
            del wallets[key]
        else:
            wallets[key] = _refresh(home, wallets[key], clock_ms, transport)
        path = _path(home)
        path.parent.mkdir(parents=True, exist_ok=True)
        paths.atomic_write(path, _pack(wallets.values()))
        return {"version": 1, "wallets": sorted(wallets.values(), key=lambda item: item["address"])}
