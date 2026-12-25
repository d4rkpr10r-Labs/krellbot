"""Forward paper accounts: one validated grid revision, advanced one closed observation at a time.

An account is one file, ``run/forward-v1/<revision_id>.json``. Its first line is a small head: the account's
pool, as paper risk reads it, and the size and SHA-256 of the second line. The second line holds what every step
replays from the first bar: the plan, the bars, the bars that placed no new buy, the close, the freeze snapshots a
later bar may rely on and the earlier fills' digest. The head's own digest is the receipt the next step must present.

A step replays in a worker thread with no lock held and writes its candidate files beside the account. Only then
does it take the entry-freeze lock, check that the account still holds the receipt and rename the candidate in which
the new bar only sells into place. The candidate in which it may also buy replaces that one, under the same lock,
only if entries are allowed with those sales counted. Nothing here places an order or touches a paper wallet.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import stat
import time
from contextlib import suppress
from decimal import Decimal, Inexact, localcontext

from krellbot.application import global_loss, live_gate
from krellbot.application.research_portfolio import market_identity
from krellbot.backtest.receipt import pack_sha256 as digest
from krellbot.data.candles import TF_MS
from krellbot.execution import grid

MAX_WARMUP = 2048
MAX_BARS = 100_000  # The engine refuses a longer recording.
# The engine's bounds keep the largest account near 85 MB: 100,000 bars and 1,000,000 book rows.
MAX_FILE_BYTES = 128 * 1024 * 1024
MAX_HEAD_BYTES = 64 * 1024
_NAME = re.compile(r"[0-9a-f]{64}\.json")
_HEAD = {"version", "kind", "revision_id", "body", "pool", "receipt"}
_BODY = {"pack", "tape", "frozen_ms", "close_ms", "snapshots", "fills"}
_AMOUNTS = ("cash", "reserved", "available", "open_cost", "realized_after_fees")
_POOL = {"pool_id", "venue", "currency", "status", "positions", *_AMOUNTS}
_POSITION = {"market", "owner", "side", "quantity", "cost_basis", "status", "mark"}
_AMOUNT = re.compile(r"-?(?:0|[1-9][0-9]{0,127})(?:\.[0-9]{1,128})?")
_OBSERVATION = {"venue", "pair", "timeframe", "frames"}


class Refusal(Exception):
    """A command refused with a fixed code. The account is unchanged."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _now() -> int:
    return time.time_ns() // 1_000_000


def _path(home, revision_id):
    return home / "run" / "forward-v1" / (revision_id + ".json")


def _line(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _text(value: Decimal) -> str:
    return format(value, "f")


def _amount(value, *, signed=False) -> bool:
    return isinstance(value, str) and _AMOUNT.fullmatch(value) is not None and (signed or value[0] != "-")


def _check_pool(pool, revision_id):
    """Fields paper risk reads, with the types it reads them as."""
    if (
        set(pool) != _POOL
        or pool["pool_id"] != "forward:grid:" + revision_id
        or pool["status"] != "recorded"
        or not all(isinstance(pool[key], str) for key in ("venue", "currency"))
        or not all(_amount(pool[key], signed=key == "realized_after_fees") for key in _AMOUNTS)
        or not isinstance(pool["positions"], list)
        or len(pool["positions"]) > 1
    ):
        raise ValueError("invalid pool")
    for position in pool["positions"]:
        mark = position["mark"]
        if (
            set(position) != _POSITION
            or position["status"] != "open"
            or not all(isinstance(position[key], str) for key in ("market", "owner", "side"))
            or not all(_amount(position[key]) for key in ("quantity", "cost_basis"))
            or set(mark) != {"price", "observed_ms"}
            or not _amount(mark["price"])
            or type(mark["observed_ms"]) is not int
        ):
            raise ValueError("invalid position")


def _check_head(revision_id, line: bytes, size: int) -> dict:
    """The head line, checked against itself and against the size of the whole file."""
    if not line.endswith(b"\n") or len(line) > MAX_HEAD_BYTES:
        raise ValueError("no head")
    head = json.loads(line)
    # Only the exact bytes this module writes pass: no repeated key, spacing or NaN.
    if not isinstance(head, dict) or set(head) != _HEAD or _line(head) != line[:-1]:
        raise ValueError("invalid head")
    body = head["body"]
    if (
        head["receipt"] != digest({key: value for key, value in head.items() if key != "receipt"})
        or head["version"] != 1
        or head["kind"] != "grid"
        or head["revision_id"] != revision_id
        or set(body) != {"bytes", "sha256"}
        or type(body["bytes"]) is not int
        or size != len(line) + body["bytes"] + 1
    ):
        raise ValueError("invalid head")
    _check_pool(head["pool"], revision_id)
    return head


def _stat(path):
    info = os.lstat(path)
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE_BYTES:
        raise ValueError("not an account file")


def _head(path) -> dict:
    _stat(path)
    with open(path, "rb") as file:
        line = file.readline(MAX_HEAD_BYTES + 1)
        size = os.fstat(file.fileno()).st_size
    return _check_head(path.name[:-5], line, size)


def pools(home) -> list:
    """Each account's pool, read from its head alone, or None for an account file that cannot be read.

    Only names of the form ``<revision_id>.json`` are accounts. A missing folder holds none; one that cannot be
    listed raises OSError.
    """
    root = home / "run" / "forward-v1"
    try:
        names = sorted(os.listdir(root))
    except FileNotFoundError:
        return []
    rows = []
    for name in names:
        if _NAME.fullmatch(name):
            try:
                rows.append(_head(root / name)["pool"])
            except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, RecursionError):
                rows.append(None)
    return rows


def valuation(pool, now_ms, age):
    """``global_loss``'s observed-price rule for an account: its own last closed bar, never the shared marks."""
    state = "fresh" if age is not None else "unknown"
    total = Decimal(0)
    for position in pool["positions"]:
        stamp = position["mark"]["observed_ms"]
        mark = (
            "unknown" if age is None or not 0 < stamp <= now_ms else "stale" if now_ms - stamp > age * 1000 else "fresh"
        )
        price = Decimal(position["mark"]["price"]) if mark == "fresh" else None
        position["valuation"] = {
            "source": "closed_candle",
            "state": mark,
            "observed_ms": None if mark == "unknown" else stamp,
            "price": None if price is None else _text(price),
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
    return {"state": state, "open_value": _text(total), "net_after_fees": _text(net)}


def _load(home, revision_id):
    """The verified head and body. Never repair or reset: a file that fails any check is unreadable."""
    path = _path(home, revision_id)
    try:
        _stat(path)
        data = path.read_bytes()
        cut = data.index(b"\n") + 1
        head = _check_head(revision_id, data[:cut], len(data))
        raw = data[cut:-1]
        if not data.endswith(b"\n") or hashlib.sha256(raw).hexdigest() != head["body"]["sha256"]:
            raise ValueError("body changed")
        body = json.loads(raw)
        frozen = body["frozen_ms"]
        if (
            set(body) != _BODY
            or digest(body["pack"]) != revision_id
            or not isinstance(frozen, list)
            or any(type(ts) is not int for ts in frozen)
            or frozen != sorted(set(frozen))
            or type(body["close_ms"]) not in (int, type(None))
            or not _snapshots_valid(body["snapshots"])
            or set(body["fills"]) != {"count", "sha256"}
            or type(body["fills"]["count"]) is not int
        ):
            raise ValueError("invalid body")
    except FileNotFoundError:
        raise Refusal("forward_account_not_found") from None
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, RecursionError):
        raise Refusal("forward_account_unreadable") from None
    return head, body


def _snapshots_valid(rows) -> bool:
    """1 to MAX_BARS ``[time_ms, generation]`` pairs in time order. A null generation means entries were frozen."""
    return (
        isinstance(rows, list)
        and 1 <= len(rows) <= MAX_BARS
        and all(
            isinstance(row, list) and len(row) == 2 and type(row[0]) is int and type(row[1]) in (int, type(None))
            for row in rows
        )
        and [row[0] for row in rows] == sorted(row[0] for row in rows)
    )


def _basis(rows, opened):
    """The freeze generation the newest snapshot taken at or before ``opened`` saw.

    None when entries were frozen at that snapshot, or when no step had looked yet: the bar may then only sell.
    """
    seen = [generation for taken, generation in rows if taken <= opened]
    return seen[-1] if seen else None


def _snapshot(rows, taken, generation, next_open):
    """Add a step's freeze snapshot and drop those no later bar can rely on.

    A bar relies on the newest snapshot taken at or before it opened, and bars only move forward, so the account
    keeps the newest one at or before the next bar opens and every later one. A snapshot that repeats the one before
    it changes no decision. A clock set back never records a snapshot before an earlier one: a later time is the
    cautious one, because the generation never returns to a value it has left.
    """
    if rows[-1][1] != generation:
        rows = [*rows, [max(taken, rows[-1][0]), generation]]
    first = max((i for i, row in enumerate(rows) if row[0] <= next_open), default=0)
    return rows[first:]


def _run(pack, tape, frozen, close_ms):
    return grid.replay_grid(pack, tape, frozen=frozenset(frozen), close_ms=close_ms)


def _replay(pack, tape, frozen, close_ms):
    """Replay committed inputs. A refusal means this build no longer replays them, or they reached a bound."""
    try:
        return _run(pack, tape, frozen, close_ms)
    except ValueError as exc:
        full = str(exc) == f"expected at most {grid.MAX_FILLS} fills"
        raise Refusal("forward_history_full" if full else "forward_replay_changed") from None
    except (TypeError, KeyError, ArithmeticError):
        raise Refusal("forward_replay_changed") from None


def _kept(record, fills) -> bool:
    """Whether a replay keeps every committed fill, in order and unchanged."""
    return len(fills) >= record["count"] and digest(fills[: record["count"]]) == record["sha256"]


def _pool(revision_id, pack, tape, result) -> dict:
    """The account as paper risk sees it. Open cost leaves out fees; the result after fees includes them all."""
    market = market_identity(tape["venue"], tape["pair"])
    if market is None:
        raise ValueError("unknown market")
    last = tape["frames"][-1]
    with localcontext() as context:
        context.prec = 128
        context.traps[Inexact] = True
        fee = Decimal(tape["fee_bps"]) / 10000
        held = cost = reserved = Decimal(0)
        for level in result["levels"]:
            # Each level holds units from buys at its own limit.
            held += Decimal(level["held"])
            cost += Decimal(level["held"]) * Decimal(level["buy"])
            resting = level["resting"]
            if resting and resting["side"] == "buy":
                reserved += Decimal(resting["qty"]) * Decimal(resting["price"]) * (1 + fee)
        cash = Decimal(result["cash"])
        positions = []
        if held:
            positions.append(
                {
                    "market": tape["pair"],
                    "owner": pack["id"],
                    "side": market[0],
                    "quantity": _text(held),
                    "cost_basis": _text(cost),
                    "status": "open",
                    "mark": {"price": last["close"], "observed_ms": last["ts_ms"] + TF_MS[tape["timeframe"]]},
                }
            )
        return {
            "pool_id": "forward:grid:" + revision_id,
            "venue": tape["venue"],
            "currency": market[1],
            "cash": _text(cash),
            "reserved": _text(reserved),
            "available": _text(cash - reserved),
            "open_cost": _text(cost),
            "realized_after_fees": _text(cash - Decimal(tape["cash"]) + cost),
            "status": "recorded",
            "positions": positions,
        }


def _encode(revision_id, body, pool):
    """The file's bytes and its head. A file past the bounds is refused before anything is written."""
    raw = _line(body)
    head = {
        "version": 1,
        "kind": "grid",
        "revision_id": revision_id,
        "body": {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()},
        "pool": pool,
    }
    head["receipt"] = digest(head)
    data = _line(head) + b"\n" + raw + b"\n"
    if len(data) > MAX_FILE_BYTES or data.index(b"\n") >= MAX_HEAD_BYTES:
        raise Refusal("forward_history_full")
    return head, data


def _status(body, pool) -> str:
    if body["close_ms"] is None:
        return "active"
    return "closing" if pool["positions"] else "closed"


def _view(head, body, result):
    tape = body["tape"]
    last = tape["frames"][-1]["ts_ms"]
    return {
        "revision_id": head["revision_id"],
        "status": _status(body, head["pool"]),
        "receipt": head["receipt"],
        "next_close_ms": last + 2 * TF_MS[tape["timeframe"]],
        "blocked": bool(body["frozen_ms"]) and body["frozen_ms"][-1] == last,
        "result": {**result, "mode": "forward_paper"},
    }


def _stage(path, data, staged):
    """Write and sync one candidate beside the account before the lock is taken."""
    tmp = path.with_name(f"{path.stem}.{secrets.token_hex(8)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    staged.append(tmp)
    with os.fdopen(fd, "wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())


def _rename(tmp, path):
    os.replace(tmp, path)
    if os.name != "nt":
        with suppress(OSError):
            fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)


def _admitted(upgrade) -> bool:
    try:
        return upgrade()
    except Exception as exc:  # noqa: BLE001 — the step without its buys is saved; a failed check is a denial.
        logging.getLogger(__name__).warning("forward entry check failed: %s", type(exc).__name__)
        return False


def _commit(home, path, base, candidates, *, guard=None, upgrade=None) -> int:
    """Under the entry-freeze lock, save ``candidates[0]`` if the account still holds ``base``.

    ``base`` is the receipt the command started from, or None for a new account. ``guard`` can refuse under the
    lock before anything is saved. A second candidate, the same step with the new bar's buys, then replaces the
    first only if ``upgrade()`` allows it under the same lock; if not, or if that rename fails, the first stays.
    Returns the index of the candidate saved. Every candidate is written and synced before the lock is taken.
    """
    staged = []
    try:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            for data in candidates:
                _stage(path, data, staged)
        except OSError:
            raise Refusal("forward_account_unwritable") from None
        with live_gate.entry_lock(home) as acquired:
            if not acquired:
                raise Refusal("forward_busy")
            if base is None:
                if os.path.lexists(path):
                    raise Refusal("forward_account_exists")
            else:
                try:
                    current = _head(path)["receipt"]
                except FileNotFoundError:
                    raise Refusal("forward_account_not_found") from None
                except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, RecursionError):
                    raise Refusal("forward_account_unreadable") from None
                if current != base:
                    raise Refusal("forward_receipt_stale")
            if guard is not None:
                guard()
            try:
                _rename(staged[0], path)
            except PermissionError:
                # Windows refuses while a reader holds the file open. Elsewhere the folder cannot be written.
                raise Refusal("forward_busy" if os.name == "nt" else "forward_account_unwritable") from None
            except OSError:
                raise Refusal("forward_account_unwritable") from None
            if len(staged) == 1 or not _admitted(upgrade):
                return 0
            try:
                _rename(staged[1], path)
            except OSError:
                return 0
            return 1
    finally:
        for tmp in staged:
            with suppress(OSError):
                os.unlink(tmp)


def _check_loss(home):
    """Freeze entries now if the saved step breaches a loss limit.

    Every entry's admission checks the limits again under the lock, so a failure here only delays the freeze. It
    never admits an entry, and the step stays saved and answered.
    """
    try:
        live_gate.check_paper_loss(home)
    except Exception as exc:  # noqa: BLE001 — the step is saved, and its answer must say so.
        logging.getLogger(__name__).warning("paper loss check after a forward step failed: %s", type(exc).__name__)


def start(home, revision_id, pack, observation):
    """Open an account on a validated grid. Its warm-up bars, and the bar open now, never buy."""
    path = _path(home, revision_id)
    if os.path.lexists(path):
        raise Refusal("forward_account_exists")
    now = _now()
    try:
        frames = observation["frames"]
        if not isinstance(frames, list) or len(frames) > MAX_WARMUP:
            raise ValueError("too many bars")
        frozen = sorted({frame["ts_ms"] for frame in frames})
        result = _run(pack, observation, frozen, None)
        pool = _pool(revision_id, pack, observation, result)
        period = TF_MS[observation["timeframe"]]
        close = frames[-1]["ts_ms"] + period
    except (ValueError, TypeError, KeyError, IndexError, ArithmeticError):
        raise Refusal("invalid_forward_observation") from None
    if not close <= now < close + period:
        raise Refusal("invalid_forward_observation")  # The last bar must be the latest closed one.
    freeze = live_gate.freeze_state(home)
    # The first snapshot: only a bar that opens at or after it can buy.
    taken = _now()
    body = {
        "pack": pack,
        "tape": observation,
        "frozen_ms": frozen,
        "close_ms": None,
        "snapshots": [[taken, None if freeze.engaged else freeze.generation]],
        "fills": {"count": len(result["fills"]), "sha256": digest(result["fills"])},
    }
    head, data = _encode(revision_id, body, pool)

    def guard():
        with live_gate.entry_decision(home, freeze.generation) as allowed:
            if not allowed:
                raise Refusal("forward_entries_frozen")

    _commit(home, path, None, [data], guard=guard)
    return _view(head, body, result)


def _same(body):
    """The committed replay, which must keep exactly the committed fills."""
    result = _replay(body["pack"], body["tape"], body["frozen_ms"], body["close_ms"])
    if len(result["fills"]) != body["fills"]["count"] or not _kept(body["fills"], result["fills"]):
        raise Refusal("forward_replay_changed")
    return result


def _priced(revision_id, pack, tape, result):
    try:
        return _pool(revision_id, pack, tape, result)
    except (ValueError, TypeError, KeyError, ArithmeticError):
        raise Refusal("forward_replay_changed") from None


def read(home, revision_id):
    head, body = _load(home, revision_id)
    result = _same(body)
    if _priced(revision_id, body["pack"], body["tape"], result) != head["pool"]:
        raise Refusal("forward_replay_changed")
    return _view(head, body, result)


def close(home, revision_id, receipt):
    """Stop buying, and sell every holding from the first bar that opens after this request."""
    head, body = _load(home, revision_id)
    if receipt != head["receipt"]:
        raise Refusal("forward_receipt_stale")
    if body["close_ms"] is not None:
        raise Refusal("forward_close_requested")
    period = TF_MS[body["tape"]["timeframe"]]
    opens = body["tape"]["frames"][-1]["ts_ms"] + period
    # A sale cannot happen at an opening price already in the past.
    body = {**body, "close_ms": opens + max(0, -(-(_now() - opens) // period)) * period}
    result = _same(body)
    head, data = _encode(revision_id, body, _priced(revision_id, body["pack"], body["tape"], result))
    _commit(home, _path(home, revision_id), receipt, [data])
    return _view(head, body, result)


def _fresh(home, currency, closed_ms) -> bool:
    """With a loss limit in the account's currency, whether the limit's price age still covers this bar's close.

    A buy on an older bar would be valued stale at once and freeze every entry.
    """
    try:
        policy = global_loss._policy(home)
    except (OSError, ValueError):
        return False
    return currency not in policy["limits"] or _now() - closed_ms <= policy["max_age_seconds"] * 1000


def advance(home, revision_id, receipt, observation):
    """Add the next closed bar. It may buy only if the freeze has not changed since a step before the bar opened."""
    head, body = _load(home, revision_id)
    if receipt != head["receipt"]:
        raise Refusal("forward_receipt_stale")
    if _status(body, head["pool"]) == "closed":
        raise Refusal("forward_account_closed")
    pack, tape = body["pack"], body["tape"]
    period = TF_MS[tape["timeframe"]]
    try:
        if set(observation) != _OBSERVATION or any(observation[key] != tape[key] for key in _OBSERVATION - {"frames"}):
            raise ValueError("another market")
        (bar,) = observation["frames"]
        # The engine checks the bar against the last committed one: fields, prices, book and the next time.
        _run(pack, {**tape, "frames": [tape["frames"][-1], bar]}, (), None)
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
        raise Refusal("invalid_forward_observation") from None
    now = _now()
    closed_ms = bar["ts_ms"] + period
    if closed_ms > now:
        raise Refusal("invalid_forward_observation")  # Not closed yet, by this computer's clock.
    frames = [*tape["frames"], bar]
    rows = sum(len(frame["book"]["asks"]) + len(frame["book"]["bids"]) for frame in frames if "book" in frame)
    if len(frames) > MAX_BARS or rows > grid.MAX_BOOK_ROWS:
        raise Refusal("forward_history_full")
    # Within 1% of an engine bound the account closes itself: this bar buys nothing and the next one sells.
    near = (
        len(frames) >= MAX_BARS * 99 // 100
        or rows >= grid.MAX_BOOK_ROWS * 99 // 100
        or body["fills"]["count"] >= grid.MAX_FILLS * 99 // 100
    )
    close_ms = closed_ms if near and body["close_ms"] is None else body["close_ms"]
    # The bar's buys rest from its open. A freeze engaged and released since then leaves a new generation, so
    # the bar may buy only if the generation is still the one a snapshot taken at or before its open saw.
    basis = _basis(body["snapshots"], bar["ts_ms"])
    freeze = live_gate.freeze_state(home)
    snapshots = _snapshot(body["snapshots"], _now(), None if freeze.engaged else freeze.generation, closed_ms)
    eligible = (
        close_ms is None
        and basis is not None
        and 0 <= now - closed_ms < period
        and not freeze.engaged
        and freeze.generation == basis
    )
    candidate = {**tape, "frames": frames}
    index = len(frames) - 1
    results = {}
    if eligible:
        results["entries"] = _replay(pack, candidate, body["frozen_ms"], None)
        if not any(fill["bar"] == index and fill["side"] == "buy" for fill in results["entries"]["fills"]):
            results["reductions"] = results["entries"]  # Nothing buys on this bar, so freezing it changes nothing.
    if "reductions" not in results:
        results["reductions"] = _replay(pack, candidate, [*body["frozen_ms"], bar["ts_ms"]], close_ms)
    if not _kept(body["fills"], results["reductions"]["fills"]):
        raise Refusal("forward_replay_changed")
    accounts = {}
    for name, result in results.items():
        new = {
            **body,
            "tape": candidate,
            "frozen_ms": body["frozen_ms"] + ([bar["ts_ms"]] if name == "reductions" else []),
            "close_ms": close_ms,
            "snapshots": snapshots,
            "fills": {"count": len(result["fills"]), "sha256": digest(result["fills"])},
        }
        pool = _priced(revision_id, pack, candidate, result)
        accounts[name] = (new, pool, *_encode(revision_id, new, pool))
    names = [name for name in ("reductions", "entries") if name in accounts]
    currency = accounts["reductions"][1]["currency"]

    def upgrade():
        # This bar's sales are saved by now, so the limits count them. Replay can outlast the bar: only a bar still
        # current may add exposure.
        with live_gate.entry_decision(home, basis) as allowed:
            return allowed and 0 <= _now() - closed_ms < period and _fresh(home, currency, closed_ms)

    saved = names[_commit(home, _path(home, revision_id), receipt, [accounts[n][3] for n in names], upgrade=upgrade)]
    _check_loss(home)
    new, _candidate, head, _data = accounts[saved]
    return _view(head, new, results[saved])
