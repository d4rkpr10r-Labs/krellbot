"""Forward paper accounts: one validated grid, basket or margin revision, advanced one closed observation at a time.

An account is one file, ``run/forward-v1/<revision_id>.json``. Its first line is a small head: the account's
pool, as paper risk reads it, and the size and SHA-256 of the second line. The second line holds what every step
replays from the first bar: the plan, the bars, the bars that placed no new buy, the close, the freeze snapshots a
later bar may rely on and the earlier fills' digest. The head's own digest is the receipt the next step must present.
A basket's observation holds the next bar of every market, and its bars with the ones that placed no new buy are the
recording its one-shot replay takes. A margin plan's observation holds the next trade bar, its mark bar and the
carry rate due at its open, if any. There a bar that "placed no new buy" opened no new short or long, and where a
bar "only sells" it only reduces, buying a short back included.

A step replays in a worker thread with no lock held and writes its candidate files beside the account. Only then
does it take the entry-freeze lock, check that the account still holds the receipt and rename the candidate in which
the new bar only sells into place. The candidate in which it may also buy replaces that one, under the same lock,
only if entries are allowed with those sales counted. Nothing here places an order or touches a paper wallet.

A maker account (``application.forward_maker``) is one more kind of account in the same folder, with the same head,
receipt, snapshots and commit. Its body holds a quoter's state instead of a recording.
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
from collections import deque
from contextlib import suppress
from decimal import Decimal, Inexact, localcontext

from krellbot.application import basket, global_loss, live_gate, margin_replay
from krellbot.application.research_portfolio import market_identity
from krellbot.backtest.receipt import pack_sha256 as digest
from krellbot.data.candles import TF_MS
from krellbot.execution import grid

MAX_WARMUP = 2048
MAX_BARS = 100_000  # The engines refuse a longer recording of any market.
# The engines' bounds keep the largest account near 85 MB: a grid's 100,000 bars and 1,000,000 book rows. A basket's
# four markets of 100,000 bars each came to 62 MB, and a margin plan's 100,000 trade and mark bars, with a carry rate
# on each, to about 22 MB.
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
_BASKET_OBSERVATION = {"venue", "timeframe", "series"}
_MARGIN_OBSERVATION = {*_OBSERVATION, "marks", "rates"}
# A basket plan names at most four markets, each its own asset. A maker account (``application.forward_maker``)
# quotes one market.
_POSITIONS = {"grid": 1, "basket": 4, "margin": 1, "maker": 1}
_MAX_FILLS = {"grid": grid.MAX_FILLS, "basket": basket.MAX_FILLS, "margin": margin_replay.MAX_FILLS}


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


def _check_pool(pool, revision_id, kind):
    """Fields paper risk reads, with the types it reads them as. A market is held once, so counted once."""
    fields = _POOL
    if kind == "margin" and "collateral_before_mark" in pool:
        if not _amount(pool["collateral_before_mark"], signed=True):
            raise ValueError("invalid unmarked collateral")
        fields = _POOL | {"collateral_before_mark"}
    if (
        set(pool) != fields
        or pool["pool_id"] != f"forward:{kind}:{revision_id}"
        or pool["status"] != "recorded"
        or not all(isinstance(pool[key], str) for key in ("venue", "currency"))
        or not all(_amount(pool[key], signed=key == "realized_after_fees") for key in _AMOUNTS)
        or not isinstance(pool["positions"], list)
        or len(pool["positions"]) > _POSITIONS[kind]
    ):
        raise ValueError("invalid pool")
    # A margin position is valued at its isolated collateral on its last mark: a size and price alone cannot say
    # what a short is worth.
    fields = _POSITION | {"collateral"} if kind == "margin" else _POSITION
    for position in pool["positions"]:
        mark = position["mark"]
        if (
            set(position) != fields
            or position["status"] != "open"
            or not all(isinstance(position[key], str) for key in ("market", "owner", "side"))
            or not all(_amount(position[key]) for key in fields & {"quantity", "cost_basis", "collateral"})
            or set(mark) != {"price", "observed_ms"}
            or not _amount(mark["price"])
            or type(mark["observed_ms"]) is not int
        ):
            raise ValueError("invalid position")
    if len({position["market"] for position in pool["positions"]}) != len(pool["positions"]):
        raise ValueError("a market held twice")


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
        or head["kind"] not in _POSITIONS
        or head["revision_id"] != revision_id
        or set(body) != {"bytes", "sha256"}
        or type(body["bytes"]) is not int
        or size != len(line) + body["bytes"] + 1
    ):
        raise ValueError("invalid head")
    _check_pool(head["pool"], revision_id, head["kind"])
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
    """``global_loss``'s observed-price rule for an account: its own last closed bar, never the shared marks.

    A maker account's mark is the best bid of the last book it read.
    """
    source = "held_bid" if pool["pool_id"].startswith("forward:maker:") else "closed_candle"
    state = "fresh" if age is not None else "unknown"
    total = Decimal(0)
    for position in pool["positions"]:
        stamp = position["mark"]["observed_ms"]
        mark = (
            "unknown" if age is None or not 0 < stamp <= now_ms else "stale" if now_ms - stamp > age * 1000 else "fresh"
        )
        price = Decimal(position["mark"]["price"]) if mark == "fresh" else None
        position["valuation"] = {
            "source": source,
            "state": mark,
            "observed_ms": None if mark == "unknown" else stamp,
            "price": None if price is None else _text(price),
            "fresh_for_ms": stamp + age * 1000 - now_ms if price is not None else 0,
        }
        if price is None:
            if state != "unknown":
                state = mark
        elif "collateral" in position:  # Only a margin position has one. It holds only while its mark is fresh.
            total += Decimal(position["collateral"])
        else:
            total += Decimal(position["quantity"]) * price
    if state != "fresh":
        return {"state": state, "open_value": None, "net_after_fees": None}
    net = Decimal(pool["realized_after_fees"]) + total - Decimal(pool["open_cost"])
    return {"state": state, "open_value": _text(total), "net_after_fees": _text(net)}


def _verified(home, name):
    """An account file's head and parsed body, checked against each other. Anything else raises."""
    path = _path(home, name)
    _stat(path)
    data = path.read_bytes()
    cut = data.index(b"\n") + 1
    head = _check_head(name, data[:cut], len(data))
    raw = data[cut:-1]
    if not data.endswith(b"\n") or hashlib.sha256(raw).hexdigest() != head["body"]["sha256"]:
        raise ValueError("body changed")
    return head, json.loads(raw)


def _load(home, revision_id):
    """The verified head and body. Never repair or reset: a file that fails any check is unreadable."""
    try:
        head, body = _verified(home, revision_id)
        if head["kind"] == "maker":
            raise FileNotFoundError  # A market's maker account, never a revision's.
        frozen = body["frozen_ms"]
        if (
            set(body) != _BODY
            or digest(body["pack"]) != revision_id
            or _kind(body["pack"]) != head["kind"]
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


def _kind(pack) -> str:
    """The engine that replays this plan. A validated plan names exactly one."""
    if "basket" in pack["execution"]:
        return "basket"
    if "grid" in pack["execution"]:
        return "grid"
    if "margin" in pack["execution"]:
        return "margin"
    raise ValueError("neither a grid, a basket nor a margin plan")


def _markets(tape) -> dict:
    """Each market's bars by pair: a grid's one market or every market of a basket. All end with the same bar."""
    return tape["series"] if "series" in tape else {tape["pair"]: tape["frames"]}


def _last(tape) -> int:
    """When the account's newest bar opened."""
    return next(iter(_markets(tape).values()))[-1]["ts_ms"]


def _run(pack, tape, frozen, close_ms):
    kind = _kind(pack)
    if kind == "grid":
        return grid.replay_grid(pack, tape, frozen=frozenset(frozen), close_ms=close_ms)
    # A basket's or margin plan's frozen bars are part of its recording, so its answer is the one-shot replay's.
    engine = basket.replay_basket if kind == "basket" else margin_replay.replay_margin
    return engine(pack, {**tape, "frozen_ms": sorted(frozen)}, close_ms=close_ms)


def _replay(pack, tape, frozen, close_ms, *, new=False):
    """Replay committed inputs. A refusal means this build no longer replays them, or they reached a bound.

    ``new`` inputs end with the bar a step adds. A bar whose amounts an exact basket or margin ledger cannot hold is
    refused.
    """
    try:
        return _run(pack, tape, frozen, close_ms)
    except ValueError as exc:
        if str(exc) == f"expected at most {_MAX_FILLS[_kind(pack)]} fills":
            raise Refusal("forward_history_full") from None
        if new and str(exc) in (basket.TOO_PRECISE, margin_replay.TOO_PRECISE):
            raise Refusal("invalid_forward_observation") from None
        raise Refusal("forward_replay_changed") from None
    except (TypeError, KeyError, ArithmeticError):
        raise Refusal("forward_replay_changed") from None


def _kept(record, fills) -> bool:
    """Whether a replay keeps every committed fill, in order and unchanged."""
    return len(fills) >= record["count"] and digest(fills[: record["count"]]) == record["sha256"]


def _grid_holdings(tape, result):
    """The quote currency, the one market's holding, its open cost, and the cash its resting buys hold back."""
    market = market_identity(tape["venue"], tape["pair"])
    if market is None:
        raise ValueError("unknown market")
    fee = Decimal(tape["fee_bps"]) / 10000
    held = cost = reserved = Decimal(0)
    for level in result["levels"]:
        # Each level holds units from buys at its own limit.
        held += Decimal(level["held"])
        cost += Decimal(level["held"]) * Decimal(level["buy"])
        resting = level["resting"]
        if resting and resting["side"] == "buy":
            reserved += Decimal(resting["qty"]) * Decimal(resting["price"]) * (1 + fee)
    return market[1], [(tape["pair"], market[0], held, cost)] if held else [], cost, reserved


def _basket_holdings(pack, result):
    """The quote currency, each asset held with what its units cost, the open cost, and nothing held back.

    Sales take the oldest units first, so a cost is a sum of exact purchase amounts and never rounds. Its orders
    fill at the next open, so no cash waits on a resting order.
    """
    pairs = {}
    for row in pack["markets"]:
        market = market_identity(row["venue"], row["pair"])
        if market is None:
            raise ValueError("unknown market")
        pairs[market[0]] = row["pair"]
    lots = {asset: deque() for asset in pairs}
    for fill in result["fills"]:
        held, qty = lots[fill["symbol"]], Decimal(fill["qty"])
        if fill["side"] == "buy":
            held.append([qty, Decimal(fill["price"])])
            continue
        while qty:  # The engine never sells more than it holds.
            taken = min(qty, held[0][0])
            held[0][0] -= taken
            qty -= taken
            if not held[0][0]:
                held.popleft()
    rows, cost = [], Decimal(0)
    for weight in result["weights"]:
        if weight["symbol"] == result["quote"]:
            continue
        quantity, held = Decimal(weight["quantity"]), lots[weight["symbol"]]
        if quantity:
            basis = sum((lot[0] * lot[1] for lot in held), Decimal(0))
            rows.append((pairs[weight["symbol"]], weight["symbol"], quantity, basis))
            cost += basis
    return result["quote"], rows, cost, Decimal(0)


def _margin_holdings(tape, result):
    """The quote currency, the open position at the margin it posted, that margin, and nothing held back.

    A short shows its size, never a negative one, with its side. Its collateral is valued at the last mark, so a
    short's borrowed proceeds are never cash.
    """
    market = market_identity(tape["venue"], tape["pair"])
    if market is None:
        raise ValueError("unknown market")
    quantity = abs(Decimal(result["signed_quantity"]))
    if not quantity:
        return market[1], [], Decimal(0), Decimal(0)
    entry = result["fills"][-1]  # Any later fill would have closed the position.
    margin = Decimal(entry["collateral"])
    return market[1], [(tape["pair"], f"{market[0]} {result['side']}", quantity, margin)], margin, Decimal(0)


def _pool(revision_id, pack, tape, result) -> dict:
    """The account as paper risk sees it. Open cost leaves out fees; the result after fees includes them all."""
    kind = _kind(pack)
    with localcontext() as context:
        context.prec = 128
        context.traps[Inexact] = True
        if kind == "grid":
            currency, held, cost, reserved = _grid_holdings(tape, result)
        elif kind == "basket":
            currency, held, cost, reserved = _basket_holdings(pack, result)
        else:
            currency, held, cost, reserved = _margin_holdings(tape, result)
        cash = Decimal(result["cash"])
        positions = []
        for market, asset, quantity, basis in held:
            # Each asset is marked at its own market's last close, and a margin position at its last mark.
            last = (tape["marks"] if kind == "margin" else _markets(tape)[market])[-1]
            position = {
                "market": market,
                "owner": pack["id"],
                "side": asset,
                "quantity": _text(quantity),
                "cost_basis": _text(basis),
                "status": "open",
                "mark": {"price": last["close"], "observed_ms": last["ts_ms"] + TF_MS[tape["timeframe"]]},
            }
            if kind == "margin":
                position["collateral"] = result["collateral"]
            positions.append(position)
        pool = {
            "pool_id": f"forward:{kind}:{revision_id}",
            "venue": tape["venue"],
            "currency": currency,
            "cash": _text(cash),
            "reserved": _text(reserved),
            "available": _text(cash - reserved),
            "open_cost": _text(cost),
            "realized_after_fees": _text(cash - Decimal(tape["cash"]) + cost),
            "status": "recorded",
            "positions": positions,
        }

        if kind == "margin" and positions:
            entry = result["fills"][-1]
            collateral = cost + sum(
                (Decimal(row["collateral_change"]) for row in result["carry"] if row["bar"] > entry["bar"]),
                Decimal(0),
            )
            pool["collateral_before_mark"] = _text(collateral)
        return pool


def _encode(revision_id, body, pool, kind=None):
    """The file's bytes and its head. A file past the bounds is refused before anything is written."""
    raw = _line(body)
    head = {
        "version": 1,
        "kind": kind or _kind(body["pack"]),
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


def _next_input(tape, stamp):
    """The next bar opens at the previous close. The request cannot choose this schedule."""
    due = None
    if terms := tape.get("instrument"):
        period = terms["rate_period_bars"] * TF_MS[tape["timeframe"]]
        due = stamp >= terms["first_rate_ms"] and (stamp - terms["first_rate_ms"]) % period == 0
    return {
        "venue": tape["venue"],
        "pairs": sorted(tape["series"]) if "series" in tape else [tape["pair"]],
        "timeframe": tape["timeframe"],
        "open_ms": stamp,
        "rate_due": due,
    }


def _view(head, body, result):
    tape = body["tape"]
    last = _last(tape)
    period = TF_MS[tape["timeframe"]]
    status = _status(body, head["pool"])
    return {
        "revision_id": head["revision_id"],
        "status": status,
        "receipt": head["receipt"],
        "next_close_ms": last + 2 * period,
        "next_input": None if status == "closed" else _next_input(tape, last + period),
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
    except Exception as exc:  # The step without its buys is saved, and a failed check is a denial.
        logging.getLogger(__name__).warning("forward entry check failed: %s", type(exc).__name__, exc_info=True)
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

    Every paper entry's admission checks the limits again under the lock, so a failure here only delays the freeze.
    It never admits an entry, and the step stays saved and answered.
    """
    try:
        live_gate.check_paper_loss(home)
    except Exception as exc:  # The step is saved, and its answer must say so.
        logging.getLogger(__name__).warning(
            "paper loss check after a forward step failed: %s", type(exc).__name__, exc_info=True
        )


def start(home, revision_id, pack, observation):
    """Open an account on a validated grid, basket or margin plan. Its warm-up bars never buy.

    Nor does the bar open now, unless the start falls in that bar's first millisecond.
    """
    path = _path(home, revision_id)
    if os.path.lexists(path):
        raise Refusal("forward_account_exists")
    if _kind(pack) == "basket":
        try:
            basket.check_plan(pack)  # Lint passes some baskets the engine refuses whatever their bars.
        except (ValueError, TypeError, KeyError, ArithmeticError):
            raise Refusal("forward_plan_refused") from None
    now = _now()
    try:
        if "frozen_ms" in observation:
            raise ValueError("the account decides which bars are frozen")
        markets = _markets(observation).values()
        if not all(isinstance(frames, list) and len(frames) <= MAX_WARMUP for frames in markets):
            raise ValueError("too many bars")
        frozen = sorted({frame["ts_ms"] for frames in markets for frame in frames})
        result = _run(pack, observation, frozen, None)
        pool = _pool(revision_id, pack, observation, result)
        period = TF_MS[observation["timeframe"]]
        close = _last(observation) + period
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, ArithmeticError):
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
    priced = _priced(revision_id, body["pack"], body["tape"], result)
    if "collateral_before_mark" not in head["pool"]:
        priced.pop("collateral_before_mark", None)  # Older receipts committed all the other fields.
    if priced != head["pool"]:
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
    opens = _last(body["tape"]) + period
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


def _extend_margin(pack, tape, observation):
    """A margin plan's bars with the next trade bar, its mark bar and the carry rate due at its open, if any.

    The check replays the last bar and the new one on the carry times from the last bar's open on. A rate due at the
    last bar is already saved, so the observation must hold exactly the rate due at the new bar, or none.
    """
    keys = ("venue", "pair", "timeframe")
    if set(observation) != _MARGIN_OBSERVATION or any(observation[key] != tape[key] for key in keys):
        raise ValueError("another market")
    if type(observation["rates"]) is not list:  # Anything else could add no rate and pass for none.
        raise ValueError("expected a list of rates")
    (bar,) = observation["frames"]
    (mark,) = observation["marks"]
    terms, last = tape["instrument"], tape["frames"][-1]["ts_ms"]
    first, step = terms["first_rate_ms"], terms["rate_period_bars"] * TF_MS[tape["timeframe"]]
    due = first + -(-(last - first) // step) * step  # The first carry time at or after the last bar opened.
    window = {
        **tape,
        "frames": [tape["frames"][-1], bar],
        "marks": [tape["marks"][-1], mark],
        "instrument": {**terms, "first_rate_ms": due},
        "rates": [*(row for row in tape["rates"][-1:] if row["ts_ms"] == last), *observation["rates"]],
    }
    # Both bars are frozen, as a basket's are, so the check opens nothing. A validated plan could not open there
    # anyway: every indicator needs at least two bars, so the new bar's signal, read from one bar, is warming up.
    _run(pack, window, (last, bar["ts_ms"]), None)
    return {**tape, **{key: [*tape[key], *observation[key]] for key in ("frames", "marks", "rates")}}, bar["ts_ms"]


def _extend(pack, tape, observation):
    """The account's bars with the observation's next bar of every market, and when that bar opened.

    The engine checks each new bar against its market's last one: fields, prices, book and the next time. A
    basket's check also needs every market's bar at that time. It freezes both bars and starts with no holding, so
    it trades nothing and refuses only the bars. A margin plan's check also takes the mark and the carry rate.
    """
    if _kind(pack) == "margin":
        return _extend_margin(pack, tape, observation)
    if "series" not in tape:
        if set(observation) != _OBSERVATION or any(observation[key] != tape[key] for key in _OBSERVATION - {"frames"}):
            raise ValueError("another market")
        (bar,) = observation["frames"]
        _run(pack, {**tape, "frames": [tape["frames"][-1], bar]}, (), None)
        return {**tape, "frames": [*tape["frames"], bar]}, bar["ts_ms"]
    if set(observation) != _BASKET_OBSERVATION or any(observation[key] != tape[key] for key in ("venue", "timeframe")):
        raise ValueError("another basket")
    bars = {}
    for pair, rows in observation["series"].items():
        (bars[pair],) = rows
    # Another market has no last bar here, and the engine refuses a missing one.
    pairs = {pair: [tape["series"][pair][-1], bar] for pair, bar in bars.items()}
    opened = sorted({row["ts_ms"] for rows in pairs.values() for row in rows})
    _run(pack, {**tape, "series": pairs}, opened, None)
    return {**tape, "series": {pair: [*rows, bars[pair]] for pair, rows in tape["series"].items()}}, opened[-1]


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
        candidate, opened = _extend(pack, tape, observation)
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
        raise Refusal("invalid_forward_observation") from None
    now = _now()
    closed_ms = opened + period
    if closed_ms > now:
        raise Refusal("invalid_forward_observation")  # Not closed yet, by this computer's clock.
    markets = _markets(candidate).values()
    count = len(next(iter(markets)))
    rows = sum(len(bar["book"]["asks"]) + len(bar["book"]["bids"]) for bars in markets for bar in bars if "book" in bar)
    if count > MAX_BARS or rows > grid.MAX_BOOK_ROWS:
        raise Refusal("forward_history_full")
    # Within 1% of an engine bound the account closes itself: this bar buys nothing and the next one sells.
    near = (
        count >= MAX_BARS * 99 // 100
        or rows >= grid.MAX_BOOK_ROWS * 99 // 100
        or body["fills"]["count"] >= _MAX_FILLS[_kind(pack)] * 99 // 100
    )
    close_ms = closed_ms if near and body["close_ms"] is None else body["close_ms"]
    # The bar's buys rest from its open. A freeze engaged and released since then leaves a new generation, so
    # the bar may buy only if the generation is still the one a snapshot taken at or before its open saw.
    basis = _basis(body["snapshots"], opened)
    freeze = live_gate.freeze_state(home)
    snapshots = _snapshot(body["snapshots"], _now(), None if freeze.engaged else freeze.generation, closed_ms)
    eligible = (
        close_ms is None
        and basis is not None
        and 0 <= now - closed_ms < period
        and not freeze.engaged
        and freeze.generation == basis
    )
    index = count - 1
    results = {}
    if eligible:
        results["entries"] = _replay(pack, candidate, body["frozen_ms"], None, new=True)
        # A grid's frozen bars stay out of its answer, so freezing a bar that buys nothing changes nothing. A
        # basket's or margin plan's recording holds them, so each candidate needs its own replay. A margin plan's
        # buy can be a short's cover and its sale a new short, so the side never decides there.
        if _kind(pack) == "grid" and not any(
            fill["bar"] == index and fill["side"] == "buy" for fill in results["entries"]["fills"]
        ):
            results["reductions"] = results["entries"]
    if "reductions" not in results:
        results["reductions"] = _replay(pack, candidate, [*body["frozen_ms"], opened], close_ms, new=True)
    if not _kept(body["fills"], results["reductions"]["fills"]):
        raise Refusal("forward_replay_changed")
    accounts = {}
    for name, result in results.items():
        new = {
            **body,
            "tape": candidate,
            "frozen_ms": body["frozen_ms"] + ([opened] if name == "reductions" else []),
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
