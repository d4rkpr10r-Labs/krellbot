"""Locked research holdouts and the record of every reveal (F23).

`<home>/research/holdout-locks.json` holds one lock per
``(strategy_id, venue, pair, tf)``: the holdout bounds the first research
job that succeeded with them declared, and every reveal since. A reveal is a
confirmation run, the only run allowed to score a window that overlaps the
lock. Each reveal names when it happened, who ran it, the job and run that
scored the holdout, the receipt it produced, the window it scored, and its
running count.

The rules (`check_holdout_lock`):

  * A run that declares other bounds than its key's lock refuses
    (`HoldoutLockChanged`, code ``holdout_lock_changed``).
  * A run whose scored window overlaps the lock refuses
    (`LockedHoldoutOverlap`, code ``holdout_overlap``), whether or not it
    declares bounds, unless it is a confirmation run. Overlap is
    `holdout.assert_disjoint`'s: one shared bar is overlap.
  * A confirmation run needs a lock to confirm (`HoldoutNotLocked`) and a
    window that reaches it (`ConfirmationOutsideHoldout`); one that revealed
    nothing is never counted as a reveal.

The research service only reads the store. The job layer records a lock
(`record_holdout_lock`) and a reveal (`record_holdout_reveal`) with its own
clock, and only for a job that succeeds, before its result is stored.

Tamper evidence: the lock carries ``lock_sha256`` over its own fields, and
each reveal carries ``prev_sha256`` (the lock's digest, or the previous
reveal's) and ``entry_sha256`` over its fields, with counts running 1, 2, 3.
A store whose digests or counts do not check out, or that cannot be read,
is never overwritten: every research run refuses (``holdout_locks_unreadable``)
until it is restored. The digests carry no secret; they show an edit, they
cannot stop someone who rewrites the whole file. Each confirmation run's own
job record keeps its reveal count as a second copy.

Writers are serialised inside one process only, as for window pins. The
module does no network IO and reads no keyring and no clock.
"""

from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import dataclass
from pathlib import Path

from krellbot.paths import atomic_write
from krellbot.research.holdout import HoldoutOverlap, assert_disjoint

HOLDOUT_LOCKS_SCHEMA_VERSION = "1"
HOLDOUT_LOCKS_FILENAME = "holdout-locks.json"
# Where the store sits, in the words a message names it by.
STORE_NAME = f"research/{HOLDOUT_LOCKS_FILENAME} in the Krellbot home"

CODE_HOLDOUT_LOCK_CHANGED = "holdout_lock_changed"
CODE_HOLDOUT_LOCKS_UNREADABLE = "holdout_locks_unreadable"
CODE_HOLDOUT_NOT_LOCKED = "holdout_not_locked"
CODE_CONFIRMATION_OUTSIDE_HOLDOUT = "confirmation_outside_holdout"
# The job layer's code for a lock or reveal it could not write.
CODE_HOLDOUT_LOCK_NOT_SAVED = "holdout_lock_not_saved"

# Who ran a confirmation job: a session on this workstation. The agent tools
# (Krell and MCP clients) cannot ask for a confirmation run.
REVEALED_BY_WORKSTATION = "workstation"

HOLDOUT_LOCK_NOT_SAVED_MESSAGE = (
    f"Krellbot could not save the holdout lock to {STORE_NAME}, so it kept no result for this run. "
    "Run it again once the home folder can be written."
)

_LOCK_KEYS = frozenset(
    {
        "strategy_id",
        "venue",
        "pair",
        "tf",
        "holdout_from_ms",
        "holdout_to_ms",
        "locked_at",
        "locked_by_job_id",
        "locked_by_run_id",
        "lock_sha256",
        "reveals",
    }
)
_REVEAL_KEYS = frozenset(
    {
        "count",
        "revealed_at",
        "revealed_by",
        "job_id",
        "run_id",
        "receipt_canonical_sha256",
        "scored_from_ms",
        "scored_to_ms",
        "prev_sha256",
        "entry_sha256",
    }
)
_HEX = frozenset("0123456789abcdef")

# One writer at a time inside this process; the job worker runs one job at a time.
_WRITE_LOCK = threading.Lock()


@dataclass(frozen=True, order=True)
class HoldoutLockKey:
    strategy_id: str
    venue: str
    pair: str
    tf: str

    def words(self) -> str:
        return f"{self.strategy_id} on {self.venue} {self.pair} {self.tf}"


@dataclass(frozen=True)
class HoldoutReveal:
    count: int
    revealed_at: str
    revealed_by: str
    job_id: str
    run_id: str | None
    receipt_canonical_sha256: str | None
    scored_from_ms: int
    scored_to_ms: int
    prev_sha256: str
    entry_sha256: str

    def to_dict(self) -> dict:
        return {
            "count": self.count,
            "revealed_at": self.revealed_at,
            "revealed_by": self.revealed_by,
            "job_id": self.job_id,
            "run_id": self.run_id,
            "receipt_canonical_sha256": self.receipt_canonical_sha256,
            "scored_from_ms": self.scored_from_ms,
            "scored_to_ms": self.scored_to_ms,
            "prev_sha256": self.prev_sha256,
            "entry_sha256": self.entry_sha256,
        }


@dataclass(frozen=True)
class HoldoutLock:
    key: HoldoutLockKey
    holdout_from_ms: int
    holdout_to_ms: int
    locked_at: str
    locked_by_job_id: str
    locked_by_run_id: str | None
    lock_sha256: str
    reveals: tuple[HoldoutReveal, ...] = ()

    @property
    def reveal_count(self) -> int:
        return len(self.reveals)

    def to_dict(self) -> dict:
        return {
            "strategy_id": self.key.strategy_id,
            "venue": self.key.venue,
            "pair": self.key.pair,
            "tf": self.key.tf,
            "holdout_from_ms": self.holdout_from_ms,
            "holdout_to_ms": self.holdout_to_ms,
            "locked_at": self.locked_at,
            "locked_by_job_id": self.locked_by_job_id,
            "locked_by_run_id": self.locked_by_run_id,
            "lock_sha256": self.lock_sha256,
            "reveals": [reveal.to_dict() for reveal in self.reveals],
        }


@dataclass(frozen=True)
class HoldoutCheck:
    """What a successful run was checked against, for the job layer to record.

    ``declared`` bounds lock the key once the job succeeds; a
    ``confirmation`` run is recorded as a reveal of the key's lock.
    """

    key: HoldoutLockKey
    declared_from_ms: int | None
    declared_to_ms: int | None
    confirmation: bool
    scored_from_ms: int
    scored_to_ms: int


class HoldoutLocksUnreadable(Exception):
    """The lock store exists but cannot be read or does not check out; it is left as it is."""

    def __init__(self, path: Path) -> None:
        self.path = path
        super().__init__(
            f"Krellbot cannot read the holdout lock file, {STORE_NAME}, or it was changed outside "
            "Krellbot. Research runs are refused until that file is restored."
        )


class HoldoutLockChanged(Exception):
    """The run declares other holdout bounds than its key's lock."""

    def __init__(self, lock: HoldoutLock) -> None:
        self.lock = lock
        super().__init__(
            f"The holdout for {lock.key.words()} is locked to other dates. "
            "Leave the holdout blank or send the locked one."
        )


class LockedHoldoutOverlap(Exception):
    """The run's scored window overlaps a locked holdout and it is no confirmation run.

    Like `HoldoutOverlap` it carries no ``equity``, ``return_pct`` or ``pnl``:
    a refused score is not a return.
    """

    def __init__(self, lock: HoldoutLock) -> None:
        self.lock = lock
        super().__init__(
            f"This run's window overlaps the holdout locked for {lock.key.words()}. "
            "Move the window off the holdout, or run it as a confirmation run; "
            "Krellbot records every confirmation run."
        )


class HoldoutNotLocked(Exception):
    """A confirmation run for a key with no lock: there is nothing to confirm."""

    def __init__(self, key: HoldoutLockKey | None) -> None:
        self.key = key
        where = f"{key.words()} has" if key is not None else "this strategy has"
        super().__init__(
            f"A confirmation run scores a locked holdout, and {where} none. "
            "Run it once with holdout dates to lock them."
        )


class ConfirmationOutsideHoldout(Exception):
    """A confirmation run whose window does not reach the lock would reveal nothing."""

    def __init__(self, lock: HoldoutLock) -> None:
        self.lock = lock
        super().__init__(
            f"This confirmation run's window does not reach the holdout locked for {lock.key.words()}. "
            "Set the window over the holdout, or run it without confirmation."
        )


def holdout_locks_path(home: Path) -> Path:
    """`<home>/research/holdout-locks.json`."""

    return Path(home) / "research" / HOLDOUT_LOCKS_FILENAME


# ---- digests --------------------------------------------------------------


def _digest(fields: dict) -> str:
    return hashlib.sha256(json.dumps(fields, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _lock_digest(
    key: HoldoutLockKey,
    *,
    holdout_from_ms: int,
    holdout_to_ms: int,
    locked_at: str,
    locked_by_job_id: str,
    locked_by_run_id: str | None,
) -> str:
    return _digest(
        {
            "strategy_id": key.strategy_id,
            "venue": key.venue,
            "pair": key.pair,
            "tf": key.tf,
            "holdout_from_ms": holdout_from_ms,
            "holdout_to_ms": holdout_to_ms,
            "locked_at": locked_at,
            "locked_by_job_id": locked_by_job_id,
            "locked_by_run_id": locked_by_run_id,
        }
    )


def _reveal_digest(fields: dict) -> str:
    return _digest({key: value for key, value in fields.items() if key != "entry_sha256"})


# ---- reading --------------------------------------------------------------


def _is_text(value: object) -> bool:
    return isinstance(value, str) and value != ""


def _is_sha(value: object) -> bool:
    return isinstance(value, str) and len(value) == 64 and set(value) <= _HEX


def _is_ms(value: object) -> bool:
    return type(value) is int


def _reveal_from(raw: object, *, count: int, prev_sha256: str) -> HoldoutReveal | None:
    if not isinstance(raw, dict) or set(raw) != _REVEAL_KEYS:
        return None
    ok = (
        type(raw["count"]) is int
        and raw["count"] == count
        and _is_text(raw["revealed_at"])
        and _is_text(raw["revealed_by"])
        and _is_text(raw["job_id"])
        and (raw["run_id"] is None or _is_sha(raw["run_id"]))
        and (raw["receipt_canonical_sha256"] is None or _is_sha(raw["receipt_canonical_sha256"]))
        and _is_ms(raw["scored_from_ms"])
        and _is_ms(raw["scored_to_ms"])
        and raw["prev_sha256"] == prev_sha256
        and raw["entry_sha256"] == _reveal_digest(raw)
    )
    return HoldoutReveal(**raw) if ok else None


def _lock_from(raw: object) -> HoldoutLock | None:
    if not isinstance(raw, dict) or set(raw) != _LOCK_KEYS:
        return None
    if not all(_is_text(raw[name]) for name in ("strategy_id", "venue", "pair", "tf", "locked_at", "locked_by_job_id")):
        return None
    if not (_is_ms(raw["holdout_from_ms"]) and _is_ms(raw["holdout_to_ms"])):
        return None
    if raw["locked_by_run_id"] is not None and not _is_sha(raw["locked_by_run_id"]):
        return None
    key = HoldoutLockKey(raw["strategy_id"], raw["venue"], raw["pair"], raw["tf"])
    expected = _lock_digest(
        key,
        holdout_from_ms=raw["holdout_from_ms"],
        holdout_to_ms=raw["holdout_to_ms"],
        locked_at=raw["locked_at"],
        locked_by_job_id=raw["locked_by_job_id"],
        locked_by_run_id=raw["locked_by_run_id"],
    )
    if raw["lock_sha256"] != expected or not isinstance(raw["reveals"], list):
        return None
    reveals: list[HoldoutReveal] = []
    prev = expected
    for index, entry in enumerate(raw["reveals"]):
        reveal = _reveal_from(entry, count=index + 1, prev_sha256=prev)
        if reveal is None:
            return None
        reveals.append(reveal)
        prev = reveal.entry_sha256
    return HoldoutLock(
        key=key,
        holdout_from_ms=raw["holdout_from_ms"],
        holdout_to_ms=raw["holdout_to_ms"],
        locked_at=raw["locked_at"],
        locked_by_job_id=raw["locked_by_job_id"],
        locked_by_run_id=raw["locked_by_run_id"],
        lock_sha256=expected,
        reveals=tuple(reveals),
    )


def read_holdout_locks(home: Path) -> dict[HoldoutLockKey, HoldoutLock]:
    """Every stored lock; empty when no store exists. Raises `HoldoutLocksUnreadable`."""

    path = holdout_locks_path(home)
    try:
        body = path.read_bytes()
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise HoldoutLocksUnreadable(path) from exc
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise HoldoutLocksUnreadable(path) from exc
    if not isinstance(payload, dict) or set(payload) != {"schema_version", "locks"}:
        raise HoldoutLocksUnreadable(path)
    if payload["schema_version"] != HOLDOUT_LOCKS_SCHEMA_VERSION or not isinstance(payload["locks"], list):
        raise HoldoutLocksUnreadable(path)
    out: dict[HoldoutLockKey, HoldoutLock] = {}
    for raw in payload["locks"]:
        lock = _lock_from(raw)
        if lock is None or lock.key in out:
            raise HoldoutLocksUnreadable(path)
        out[lock.key] = lock
    return out


def holdout_locks_for_strategy(home: Path, strategy_id: str) -> list[HoldoutLock]:
    """The locks of one strategy, in key order. Raises `HoldoutLocksUnreadable`."""

    return [lock for key, lock in sorted(read_holdout_locks(home).items()) if key.strategy_id == strategy_id]


def check_holdout_lock(
    home: Path,
    key: HoldoutLockKey,
    *,
    declared: tuple[int, int] | None,
    scored_from_ms: int,
    scored_to_ms: int,
    confirmation: bool,
) -> HoldoutLock | None:
    """Return ``key``'s lock when this run may proceed against it, ``None`` when unlocked.

    Read-only. Raises `HoldoutLocksUnreadable`, `HoldoutLockChanged`,
    `LockedHoldoutOverlap`, `HoldoutNotLocked` or
    `ConfirmationOutsideHoldout` (see the module docstring).
    """

    lock = read_holdout_locks(home).get(key)
    if lock is None:
        if confirmation:
            raise HoldoutNotLocked(key)
        return None
    if declared is not None and declared != (lock.holdout_from_ms, lock.holdout_to_ms):
        raise HoldoutLockChanged(lock)
    try:
        assert_disjoint(scored_from_ms, scored_to_ms, lock.holdout_from_ms, lock.holdout_to_ms)
    except HoldoutOverlap:
        if not confirmation:
            raise LockedHoldoutOverlap(lock) from None
        return lock
    if confirmation:
        raise ConfirmationOutsideHoldout(lock)
    return lock


# ---- writing --------------------------------------------------------------


def _write_locks(home: Path, locks: dict[HoldoutLockKey, HoldoutLock]) -> None:
    path = holdout_locks_path(home)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    payload = {
        "schema_version": HOLDOUT_LOCKS_SCHEMA_VERSION,
        "locks": [lock.to_dict() for _key, lock in sorted(locks.items())],
    }
    atomic_write(path, json.dumps(payload, sort_keys=True, indent=2).encode("utf-8"))


def record_holdout_lock(
    home: Path,
    key: HoldoutLockKey,
    *,
    holdout_from_ms: int,
    holdout_to_ms: int,
    locked_at: str,
    job_id: str,
    run_id: str | None,
) -> bool:
    """Lock ``key`` to the bounds; True when written, False when already locked to them.

    Bounds that differ from the stored lock raise `HoldoutLockChanged` and
    write nothing. An unreadable store raises `HoldoutLocksUnreadable` and is
    never overwritten; a failed write raises `OSError`.
    """

    with _WRITE_LOCK:
        locks = read_holdout_locks(home)
        stored = locks.get(key)
        if stored is not None:
            if (stored.holdout_from_ms, stored.holdout_to_ms) != (holdout_from_ms, holdout_to_ms):
                raise HoldoutLockChanged(stored)
            return False
        digest = _lock_digest(
            key,
            holdout_from_ms=holdout_from_ms,
            holdout_to_ms=holdout_to_ms,
            locked_at=locked_at,
            locked_by_job_id=job_id,
            locked_by_run_id=run_id,
        )
        locks[key] = HoldoutLock(
            key=key,
            holdout_from_ms=holdout_from_ms,
            holdout_to_ms=holdout_to_ms,
            locked_at=locked_at,
            locked_by_job_id=job_id,
            locked_by_run_id=run_id,
            lock_sha256=digest,
        )
        _write_locks(home, locks)
        return True


def record_holdout_reveal(
    home: Path,
    key: HoldoutLockKey,
    *,
    revealed_at: str,
    revealed_by: str,
    job_id: str,
    run_id: str | None,
    receipt_canonical_sha256: str | None,
    scored_from_ms: int,
    scored_to_ms: int,
) -> HoldoutReveal:
    """Append one reveal to ``key``'s lock and return it, with its running count.

    Raises `HoldoutNotLocked` when the key has no lock,
    `ConfirmationOutsideHoldout` when the scored window does not reach it,
    `HoldoutLocksUnreadable` for an unreadable store (never overwritten) and
    `OSError` when the write fails; nothing is written in any of those cases.
    """

    with _WRITE_LOCK:
        locks = read_holdout_locks(home)
        lock = locks.get(key)
        if lock is None:
            raise HoldoutNotLocked(key)
        try:
            assert_disjoint(scored_from_ms, scored_to_ms, lock.holdout_from_ms, lock.holdout_to_ms)
        except HoldoutOverlap:
            pass
        else:
            raise ConfirmationOutsideHoldout(lock)
        fields = {
            "count": lock.reveal_count + 1,
            "revealed_at": revealed_at,
            "revealed_by": revealed_by,
            "job_id": job_id,
            "run_id": run_id,
            "receipt_canonical_sha256": receipt_canonical_sha256,
            "scored_from_ms": scored_from_ms,
            "scored_to_ms": scored_to_ms,
            "prev_sha256": lock.reveals[-1].entry_sha256 if lock.reveals else lock.lock_sha256,
        }
        reveal = HoldoutReveal(**fields, entry_sha256=_reveal_digest(fields))
        locks[key] = HoldoutLock(
            key=lock.key,
            holdout_from_ms=lock.holdout_from_ms,
            holdout_to_ms=lock.holdout_to_ms,
            locked_at=lock.locked_at,
            locked_by_job_id=lock.locked_by_job_id,
            locked_by_run_id=lock.locked_by_run_id,
            lock_sha256=lock.lock_sha256,
            reveals=(*lock.reveals, reveal),
        )
        _write_locks(home, locks)
        return reveal


__all__ = [
    "CODE_CONFIRMATION_OUTSIDE_HOLDOUT",
    "CODE_HOLDOUT_LOCKS_UNREADABLE",
    "CODE_HOLDOUT_LOCK_CHANGED",
    "CODE_HOLDOUT_LOCK_NOT_SAVED",
    "CODE_HOLDOUT_NOT_LOCKED",
    "HOLDOUT_LOCK_NOT_SAVED_MESSAGE",
    "REVEALED_BY_WORKSTATION",
    "STORE_NAME",
    "ConfirmationOutsideHoldout",
    "HoldoutCheck",
    "HoldoutLock",
    "HoldoutLockChanged",
    "HoldoutLockKey",
    "HoldoutLocksUnreadable",
    "HoldoutNotLocked",
    "HoldoutReveal",
    "LockedHoldoutOverlap",
    "check_holdout_lock",
    "holdout_locks_for_strategy",
    "holdout_locks_path",
    "read_holdout_locks",
    "record_holdout_lock",
    "record_holdout_reveal",
]
