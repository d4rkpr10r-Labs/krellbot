"""Forward paper accounts: one validated grid revision, advanced one closed observation at a time.

An account is one file, ``run/forward-v1/<revision_id>.json``. Its first line is a small head: the account's
pool, as paper risk reads it, and the size and SHA-256 of the second line. The second line holds what every step
replays from the first bar: the plan, the bars, the bars that placed no new buy, the close and the earlier fills'
digest. The head's own digest is the receipt the next step must present.

A step replays in a worker thread with no lock held and writes its candidate files beside the account. Only then
does it take the entry-freeze lock, check that the account still holds the receipt, choose a candidate and
rename it into place. Nothing here places an order or touches a paper wallet.
"""

from __future__ import annotations

import hashlib
import json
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
_BODY = {"pack", "tape", "frozen_ms", "close_ms", "started_ms", "generation", "fills"}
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
            or not all(type(body[key]) in (int, type(None)) for key in ("close_ms", "generation"))
            or type(body["started_ms"]) is not int
            or set(body["fills"]) != {"count", "sha256"}
            or type(body["fills"]["count"]) is not int
        ):
            raise ValueError("invalid body")
    except FileNotFoundError:
        raise Refusal("forward_account_not_found") from None
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, RecursionError):
        raise Refusal("forward_account_unreadable") from None
    return head, body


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


def _stage(path, data, staged, name):
    """Write and sync one candidate beside the account before the lock is taken."""
    tmp = path.with_name(f"{path.stem}.{secrets.token_hex(8)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    staged[name] = tmp
    with os.fdopen(fd, "wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())


def _commit(home, path, base, candidates, choose):
    """Under the entry-freeze lock, replace the account with one staged candidate if it still holds ``base``.

    ``base`` is the receipt the command started from, or None for a new account. ``choose`` runs under the lock
    and names the candidate. The loss limits are checked again once the new account counts.
    """
    staged = {}
    try:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            for name, data in candidates.items():
                _stage(path, data, staged, name)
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
            name = choose()
            try:
                os.replace(staged[name], path)
            except PermissionError:
                raise Refusal("forward_busy") from None  # Windows refuses while a reader holds the file open.
            except OSError:
                raise Refusal("forward_account_unwritable") from None
            del staged[name]
            if os.name != "nt":
                with suppress(OSError):
                    fd = os.open(path.parent, os.O_RDONLY)
                    try:
                        os.fsync(fd)
                    finally:
                        os.close(fd)
            live_gate.check_paper_loss(home)
            return name
    finally:
        for tmp in staged.values():
            with suppress(OSError):
                os.unlink(tmp)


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
    generation = live_gate.freeze_state(home).generation
    body = {
        "pack": pack,
        "tape": observation,
        "frozen_ms": frozen,
        "close_ms": None,
        "started_ms": now,
        "generation": generation,
        "fills": {"count": len(result["fills"]), "sha256": digest(result["fills"])},
    }
    head, data = _encode(revision_id, body, pool)

    def choose():
        with live_gate.entry_decision(home, generation) as allowed:
            if not allowed:
                raise Refusal("forward_entries_frozen")
        return "start"

    _commit(home, path, None, {"start": data}, choose)
    return _view(head, body, result)


def _same(body):
    """The committed replay, which must keep exactly the committed fills."""
    result = _replay(body["pack"], body["tape"], body["frozen_ms"], body["close_ms"])
    if len(result["fills"]) != body["fills"]["count"] or not _kept(body["fills"], result["fills"]):
        raise Refusal("forward_replay_changed")
    return result


def read(home, revision_id):
    head, body = _load(home, revision_id)
    result = _same(body)
    if _pool(revision_id, body["pack"], body["tape"], result) != head["pool"]:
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
    head, data = _encode(revision_id, body, _pool(revision_id, body["pack"], body["tape"], result))
    _commit(home, _path(home, revision_id), receipt, {"close": data}, lambda: "close")
    return _view(head, body, result)


def _entries_clear(home, pool, closed_ms) -> bool:
    """Whether every loss limit stays clear once this bar's sales count, and the bar is recent enough to price."""
    if not global_loss.enabled(home):
        return True
    try:
        report = global_loss.report(home, candidate=pool)
    except (OSError, ValueError, TypeError, KeyError, ArithmeticError, RecursionError):
        return False  # Unknown risk adds no exposure.
    if pool["currency"] in report["limits"] and _now() - closed_ms > report["max_age_seconds"] * 1000:
        return False
    return all(usage["state"] == "clear" for usage in report["usage"].values())


def advance(home, revision_id, receipt, observation):
    """Add the next closed bar. It may buy only if nothing has frozen entries since the last step."""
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
    freeze = live_gate.freeze_state(home)
    eligible = (
        close_ms is None
        and bar["ts_ms"] >= body["started_ms"]
        and 0 <= now - closed_ms < period
        and not freeze.engaged
        and freeze.generation == body["generation"]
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
            "generation": freeze.generation,
            "fills": {"count": len(result["fills"]), "sha256": digest(result["fills"])},
        }
        try:
            pool = _pool(revision_id, pack, candidate, result)
        except (ValueError, TypeError, KeyError, ArithmeticError):
            raise Refusal("forward_replay_changed") from None
        accounts[name] = (new, pool, *_encode(revision_id, new, pool))

    def choose():
        if "entries" in accounts:
            with live_gate.entry_decision(home, body["generation"]) as allowed:
                # Replay and the risk check can outlast the bar. Only a bar still current may add exposure.
                current = 0 <= _now() - closed_ms < period
                if allowed and current and _entries_clear(home, accounts["reductions"][1], closed_ms):
                    return "entries"
        return "reductions"

    staged = {key: account[3] for key, account in accounts.items()}
    name = _commit(home, _path(home, revision_id), receipt, staged, choose)
    new, _candidate, head, _data = accounts[name]
    return _view(head, new, results[name])
