"""Armed-pack config under `$KRELLBOT_HOME/config.json`.

The config holds the list of armed packs (one per venue+pair) plus a flag
indicating whether the first live arm has happened (so subsequent live arms
skip the typed confirmation). Persistence uses `paths.atomic_write`.

An `ArmedPack` record has:
    pack_path: absolute or home-relative path to the pack JSON
    pack_sha256: sha256 of the pack JSON bytes
    pack_id, pack_version
    venue, pair
    cap: percent (1..100)
    stop: Decimal stop price (resolved from the pack risk on arm)
    mode: "paper" | "live"
    starting_cash: Decimal | None (paper deposit; live reserved cash when set)
    requires_license: bool
    armed_at_ts: int (unix seconds when armed)
    owned_qty: Decimal (per-pack filled - exited, from journal + paper state)
    pending_version: str | None (version to adopt when flat)
    entries_paused: bool (tick stops placing new entries while true;
        reconcile / existing-position protection still runs; persisted)
    closed_by_operator_at: int | None (unix seconds of the operator close,
        ``run.close_position``, that sold the strategy's position; the tick
        places no new entry while it is set. It is not ``entries_paused``:
        the live restore fence reads only that, so a close never fences a
        venue. Disarm drops it with the record, and paper resume clears it.
        Absent when None, so an arm never closed keeps its config bytes. A
        stored value that is not an integer loads as 0, which still holds
        entries.)
    daily_loss_limit_pct: Decimal | None (optional daily loss limit, a
        percent of the daily loss basis; off when None, and then not written, so an
        arm without it keeps its config bytes. A stored value that is not a
        number loads as NaN, which the tick treats as unusable.)
    arm_id: str | None (the arm's number in this home, so the same pack armed
        again on the same venue and pair within the same second is still
        another run. ``save_config`` gives it, under its lock, to a record
        ``run.arm_pack`` made with ``NEW_ARM_ID``: one more than the last
        number given, kept in ``<home>/last-arm-id``, or than any record in
        the file, whichever is higher. The same arms in the same order get the
        same numbers. The count lives outside config.json, so an arm rolled
        back leaves config.json as it was, and no number is given twice even
        when config.json is removed. Absent when None: an arm saved before it
        existed keeps its config bytes and is told apart by mode, pack and arm
        time.)

A save keeps what this build does not know. A record this build did not
change is written back exactly as it was stored; a changed record keeps the
keys this build does not read; an entry this build cannot read at all is
written back as it was, and so are top-level keys this build does not read.
So a build that saves for a paper arm never rewrites
a newer build's live record (``storage.live_marker``).

A save also keeps what other writers saved since this config was loaded.
Under the config save lock (``<home>/.config-save-lock``, across threads
and processes) it reads the file again; when the file changed meanwhile,
only this save's own changes are applied to it, field by field: the records
it added, the fields it changed and the records it removed. A record another
writer added stays, and one another writer removed is not brought back.
After a save the config counts what it wrote as loaded, so its next save
again applies only what changed since.

A run is a record's venue and pair together with its mode, pack, arm time
and arm id. A save never replaces another writer's run: one that adds a record
where another writer armed that venue and pair meanwhile, or changes or
removes a run that another writer replaced by arming it again, raises
``ConfigConflict`` (an ``OSError``) and writes nothing. A config built without loading
(``Config(...)``) replaces the file, as before. The lock file's name keeps it
out of the backup's ``.lock`` exclusion, so a restored home holds the same
files; it holds one line saying what it is for.
"""

from __future__ import annotations

import copy
import errno
import json
import math
import os
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field, fields
from decimal import Decimal, InvalidOperation
from pathlib import Path

from krellbot import paths

CONFIG_FILENAME = "config.json"
SAVE_LOCK_FILENAME = ".config-save-lock"
SAVE_LOCK_NOTE = b"Krellbot holds this file while it saves config.json.\n"
# How long a save waits for another writer's save.
SAVE_LOCK_TIMEOUT_S = 10.0


def config_path(home: Path) -> Path:
    """Return the path to the armed-pack config JSON."""
    return Path(home) / CONFIG_FILENAME


@contextmanager
def _paper_command_transaction(home: Path, *, timeout: float = 5.0) -> Iterator[bool]:
    """Serialize the commands that change armed records with one another.

    Held by the paper stop, pause, resume and disarm commands, the daily-loss
    limit, an arm with a limit and Close position's marker. ``run.tick``'s
    end-of-tick save does not take it: ``save_config`` writes only the fields
    the tick changed onto the file as it stands, so a command saved while a
    tick runs is kept. Other config writers (arming, the CLI's live commands)
    are not covered.

    Keep the lock file's identity stable across handoffs. Kernel locks release
    on process exit, and the deadline bounds waiting on another command.
    """
    with home_file_lock(home, ".paper-command.lock", timeout=timeout) as acquired:
        yield acquired


@contextmanager
def home_file_lock(home: Path, filename: str, *, timeout: float = 5.0) -> Iterator[bool]:
    """Take a bounded cross-process lock using a stable, application-owned filename."""
    home = Path(home)
    home.mkdir(parents=True, exist_ok=True)
    fd = os.open(home / filename, os.O_RDWR | os.O_CREAT, 0o600)
    acquired = False
    try:
        if os.name == "nt":
            import msvcrt

            # Windows permits locking beyond EOF; no unlocked initialization
            # write may race a competing process that already holds the byte.

            def acquire() -> None:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)

            def release() -> None:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            def acquire() -> None:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

            def release() -> None:
                fcntl.flock(fd, fcntl.LOCK_UN)

        deadline = time.monotonic() + timeout
        while True:
            try:
                acquire()
                acquired = True
                break
            except OSError as exc:
                if exc.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                    raise
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    yield False
                    return
                time.sleep(min(0.05, remaining))
        yield True
    finally:
        try:
            if acquired:
                release()
        finally:
            os.close(fd)


def live_quote_basis(raw: object) -> Decimal | None:
    """Reject unrepresentable balances before fixed-point display or loss arithmetic."""
    try:
        value = _finite_number(raw)
    except (ArithmeticError, ValueError, TypeError):
        return None
    # Daily loss arithmetic uses 28 significant digits. Never expand an
    # arbitrary exponent from an account reply or a damaged config.
    if value > 0 and -28 <= value.adjusted() < 28 and len(value.as_tuple().digits) <= 28:
        return value
    return None


@dataclass
class ArmedPack:
    """One armed pack record."""

    pack_path: str
    pack_sha256: str
    pack_id: str
    pack_version: str
    venue: str
    pair: str
    cap: Decimal
    stop: Decimal
    mode: str
    starting_cash: Decimal | None
    requires_license: bool
    armed_at_ts: int
    owned_qty: Decimal = Decimal(0)
    pending_version: str | None = None
    entries_paused: bool = False
    closed_by_operator_at: int | None = None
    daily_loss_limit_pct: Decimal | None = None
    arm_id: str | None = None
    hold_generation: int = 0
    # The record as stored, and as this build serialized it when it loaded it.
    stored: StoredRecord | None = field(default=None, compare=False, repr=False)
    # A decimal string or "unavailable" on new live arms. Absence preserves
    # legacy reservations and paper config bytes. Never a sizing input.
    live_loss_basis: str | None = None

    @property
    def daily_loss_basis(self) -> Decimal | None:
        if self.mode != "live" or self.live_loss_basis is None:
            return self.starting_cash
        return live_quote_basis(self.live_loss_basis)


@dataclass(frozen=True)
class StoredRecord:
    """An armed record as ``config.json`` held it, kept so a save loses nothing this build cannot read."""

    raw: dict
    read_as: dict


@dataclass
class Config:
    """Root config: the list of armed packs + first-live-arm flag."""

    armed: list[ArmedPack] = field(default_factory=list)
    live_first_armed: bool = False
    # Armed entries this build cannot read, written back as they were.
    unread: list = field(default_factory=list, compare=False, repr=False)
    # An unread numeric value makes a new arm's venue check inconclusive.
    unread_numbers: bool = field(default=False, compare=False, repr=False)
    # An empty snapshot from a read failure must never replace a recovered file.
    unread_file: bool = field(default=False, compare=False, repr=False)
    # The file as it was loaded, so a save applies only its own changes to what is there now.
    loaded: LoadedFile | None = field(default=None, compare=False, repr=False)
    # Transient only. A paper arm must still have permission when the save begins.
    entry_generation: int | None = field(default=None, compare=False, repr=False)
    # Entry holds and stops have to serialize with buys, even during a freeze.
    holding_entries: bool = field(default=False, compare=False, repr=False)
    # One paper stop transferred atomically with its removal from the fleet.
    retiring: ArmedPack | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class LoadedFile:
    """``config.json`` as last loaded or saved ({} without a file), and the records this config read from it.

    ``exact`` is True while the config in memory says everything the file
    does; a save that kept another writer's changes leaves it False.
    """

    raw: dict
    keys: frozenset
    exact: bool = True


_RECORD_FIELDS = tuple(f.name for f in fields(ArmedPack) if f.name != "stored")
_FILE_FIELDS = ("armed", "live_first_armed")
# ``run.arm_pack`` makes an arm with this id; ``save_config`` numbers it.
NEW_ARM_ID = ""
# The last arm number given in a home (``ArmedPack.arm_id``), one line.
ARM_COUNT_FILENAME = "last-arm-id"
# What makes a stored record one run: arming the venue and pair again makes another.
# An arm saved before arm ids existed has none, and is told apart by the rest.
_RUN_FIELDS = ("mode", "pack_id", "armed_at_ts", "arm_id")


class ConfigConflict(OSError):
    """Another writer armed, or armed again, a venue and pair this save adds, changes or removes.

    Nothing was written. ``venue`` and ``pair`` name the record, or are empty when no one record is named.
    """

    def __init__(self, venue: str, pair: str, what: str) -> None:
        super().__init__(" ".join(part for part in (venue, pair, what) if part))
        self.venue = venue
        self.pair = pair


class ArmCountUntrusted(OSError):
    """``last-arm-id`` cannot be trusted as the last arm number given in this home.

    Nothing was written. Numbering an arm now could give a number twice: the
    numbers of removed arms are known only to that count, so it is never guessed.
    """


_MISSING = object()


# On Windows a read handle open on config.json denies its atomic replacement
# (Python opens files without delete sharing), so a status read could fail a
# Stop. In this process, reads and the one replacement of a save take turns
# under this lock (ADR 0629). A status read takes no writer or entry lock, and
# nothing is decoded, projected or hashed under it. POSIX needs no lock.
_CONFIG_IO = threading.RLock() if os.name == "nt" else nullcontext()


def read_config_bytes(home: Path) -> bytes:
    """config.json's bytes, read through one handle that is closed again before this returns."""
    with _CONFIG_IO:
        return config_path(home).read_bytes()


def _publish_config(path: Path, data: bytes) -> None:
    """Replace config.json once (``paths.atomic_write``), under the save lock the caller holds."""
    with _CONFIG_IO:
        paths.atomic_write(path, data)


def load_config(home: Path) -> Config:
    """Load the armed-pack config. Returns an empty Config if the file is missing."""
    path = config_path(home)
    if not path.exists():
        return Config(loaded=LoadedFile(raw={}, keys=frozenset()))
    return read_existing_config(home)


def read_existing_config(home: Path) -> Config:
    """``load_config`` from one read of a file the caller saw: it raises ``FileNotFoundError`` once that file is gone."""
    raw = _read_object(home)
    return _decode_config(raw) if raw is not None else Config(unread_file=True)


@dataclass(frozen=True)
class _OverflowingNumber:
    """Keep the original JSON number so saving other runs does not rewrite it as Infinity."""

    token: str

    def __int__(self) -> int:
        raise OverflowError


def _read_float(token: str) -> float | _OverflowingNumber:
    value = float(token)
    return value if math.isfinite(value) else _OverflowingNumber(token)


def _encode_with_overflow(value: object) -> str:
    """Encode raw numeric tokens while walking parsed containers without recursion."""
    pieces: list[str] = []
    # Wrapped values still need encoding. Unwrapped strings are JSON syntax.
    pending: list[str | tuple[object]] = [(value,)]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            pieces.append(item)
            continue
        (node,) = item
        if isinstance(node, _OverflowingNumber):
            pieces.append(node.token)
        elif isinstance(node, dict):
            pieces.append("{")
            pending.append("}")
            for key in sorted(node, reverse=True):
                pending.extend(((node[key],), ": ", json.dumps(key), ", "))
            if node:
                pending.pop()
        elif isinstance(node, list):
            pieces.append("[")
            pending.append("]")
            for child in reversed(node):
                pending.extend(((child,), ", "))
            if node:
                pending.pop()
        else:
            pieces.append(json.dumps(node))
    return "".join(pieces)


def encode_config_value(value: object) -> str:
    """Encode config content deterministically, retaining any overflowing numeric literals."""
    try:
        return json.dumps(value, sort_keys=True)
    except TypeError:
        return _encode_with_overflow(value)


def _read_object(home: Path) -> dict | None:
    """Decode one config object, without mistaking damaged content for an empty home."""
    try:
        raw = json.loads(read_config_bytes(home).decode("utf-8"), parse_float=_read_float)
    except (ValueError, RecursionError):
        return None
    if not isinstance(raw, dict) or not isinstance(raw.get("armed", []), list):
        return None
    return raw


def _finite_number(value: object) -> Decimal:
    if isinstance(value, _OverflowingNumber):
        raise InvalidOperation
    number = Decimal(str(value))
    if not number.is_finite():
        raise InvalidOperation
    return number


def _read_record(entry: dict) -> ArmedPack:
    generation = entry.get("hold_generation", 0)
    corrupt = type(generation) is not int or generation < 0
    return ArmedPack(
        pack_path=str(entry.get("pack_path", "")),
        pack_sha256=str(entry.get("pack_sha256", "")),
        pack_id=str(entry.get("pack_id", "")),
        pack_version=str(entry.get("pack_version", "")),
        venue=str(entry.get("venue", "")),
        pair=str(entry.get("pair", "")),
        cap=_finite_number(entry.get("cap", "100")),
        stop=_finite_number(entry.get("stop", "0")),
        mode=str(entry.get("mode", "paper")),
        starting_cash=(_finite_number(entry["starting_cash"]) if entry.get("starting_cash") is not None else None),
        requires_license=bool(entry.get("requires_license", False)),
        # A bad legacy timestamp must not hide a corrupt quantity from the restore fence.
        owned_qty=_finite_number(entry.get("owned_qty", "0")),
        armed_at_ts=int(entry.get("armed_at_ts", 0)),
        pending_version=(str(entry["pending_version"]) if entry.get("pending_version") is not None else None),
        entries_paused=bool(entry.get("entries_paused", False)) or (entry.get("mode", "paper") == "paper" and corrupt),
        hold_generation=0 if corrupt else generation,
        closed_by_operator_at=_stored_closed_at(entry),
        daily_loss_limit_pct=_stored_loss_limit(entry),
        live_loss_basis=(
            entry["live_loss_basis"]
            if isinstance(entry.get("live_loss_basis"), str)
            else "unavailable"
            if "live_loss_basis" in entry
            else None
        ),
        arm_id=_stored_arm_id(entry),
    )


def _copy_config_json(value):
    """Copy snapshot objects to the parser's depth without consuming Python call frames."""
    if not isinstance(value, (dict, list)):
        return value
    snapshot = value.copy()
    pending = [snapshot]
    copies = {id(value): snapshot}
    while pending:
        container = pending.pop()
        children = container.items() if isinstance(container, dict) else enumerate(container)
        for key, child in children:
            if not isinstance(child, (dict, list)):
                continue
            clone = copies.get(id(child))
            if clone is None:
                clone = child.copy()
                copies[id(child)] = clone
                pending.append(clone)
            container[key] = clone
    return snapshot


def _decode_config(raw: dict) -> Config:
    armed_raw = raw.get("armed", [])
    armed: list[ArmedPack] = []
    unread: list = []
    unread_numbers = False
    if isinstance(armed_raw, list):
        for entry in armed_raw:
            if not isinstance(entry, dict):
                unread.append(entry)
                continue
            try:
                record = _read_record(entry)
            except (InvalidOperation, OverflowError):
                unread.append(entry)
                unread_numbers = True
                continue
            except (KeyError, ValueError, TypeError):
                unread.append(entry)
                continue
            record.stored = StoredRecord(raw=_copy_config_json(entry), read_as=_serialize_fields(record))
            armed.append(record)
    return Config(
        armed=armed,
        live_first_armed=bool(raw.get("live_first_armed", False)),
        unread=unread,
        unread_numbers=unread_numbers,
        loaded=LoadedFile(raw=_copy_config_json(raw), keys=frozenset(_record_key(a) for a in armed)),
    )


@contextmanager
def _holding_entries(home: Path) -> Iterator[None]:
    """The paper entry lock for a pause or stop. Busy, it refuses before the save lock is waited on."""
    from krellbot.application import live_gate

    with live_gate.entry_lock(home) as acquired:
        if not acquired:
            raise ConfigConflict(
                "", "", "A paper buy or another change to your runs is being saved. Try again in a moment."
            )
        yield


def save_config(home: Path, config: Config) -> None:
    """Persist the config atomically, keeping what other writers saved since it was loaded."""
    path = config_path(home)
    guard = nullcontext()
    if config.entry_generation is not None:
        from krellbot.application import live_gate

        guard = live_gate.entry_commit(home, config.entry_generation)
    elif config.holding_entries or config.retiring is not None:
        guard = _holding_entries(home)
    # Keep the entry lock outside the config lock, in the same order as resume.
    with guard, _save_lock(home):
        current = _read_file(home)
        if current is None or config.unread_file:
            raise ConfigConflict("", "", "cannot verify venue modes: config.json could not be read")
        # The unchanged-file fast path skips _apply_to. Check both snapshots
        # before allocating an arm ID, including a concurrent writer's additions.
        for record in config.armed:
            key = _record_key(record)
            if config.loaded is not None and key in config.loaded.keys and record.arm_id != NEW_ARM_ID:
                continue
            if unread_market(config, *key):
                raise ConfigConflict(*key, "has an unread run")
            if current and (config.loaded is None or (key not in config.loaded.keys and current != config.loaded.raw)):
                entries = current.get("armed")
                if (
                    isinstance(entries, list)
                    and any(_entry_key(entry) == key for entry in entries)
                    and (config.loaded is not None or unread_market(_decode_config(current), *key))
                ):
                    raise ConfigConflict(*key, "was armed meanwhile")
        numbered = _number_new_arms(home, config, current)
        try:
            payload = _unread_keys(config.loaded.raw if config.loaded is not None else {})
            payload["armed"] = [_serialize_armed(a) for a in config.armed] + _copy_config_json(config.unread)
            payload["live_first_armed"] = config.live_first_armed
            exact = True
            keys = [_record_key(a) for a in config.armed]
            changed = not (config.loaded is not None and config.loaded.exact and current == config.loaded.raw)
            if config.loaded is not None and len(set(keys)) == len(keys) and changed:
                payload = _apply_to(current, config)
                exact = False
            if config.retiring is not None or numbered:
                _transfer_paper_exits(home, payload, config.retiring, numbered)
            _publish_config(path, (encode_config_value(payload) + "\n").encode("utf-8"))
        except BaseException:
            for record in numbered:
                record.arm_id = NEW_ARM_ID  # the numbers stay used: a gap, never a repeat
            raise
        config.retiring = None
        config.holding_entries = False
        _now_loaded(config, payload, exact=exact)


def save_paid_provenance(home: Path, arms: list[ArmedPack]) -> set[tuple[str, str]]:
    """Promote only still-present, exact armed revisions under the config save lock."""
    by_market = {_record_key(arm): arm for arm in arms if arm.stored is not None}
    saved: set[tuple[str, str]] = set()
    with _save_lock(home):
        path = config_path(home)
        current = _read_file(home)
        entries = current.get("armed") if current else None
        if not isinstance(entries, list):
            return saved
        changed = False
        for entry in entries:
            if not _readable_entry(entry):
                continue
            market = _entry_key(entry)
            arm = by_market.pop(market, None) if market is not None else None
            if (
                market is None
                or arm is None
                or not isinstance(entry, dict)
                or _run(entry) != _run(arm.stored.raw)
                or entry.get("pack_sha256") != arm.pack_sha256
            ):
                continue
            if entry.get("requires_license") is not True:
                entry["requires_license"] = True
                changed = True
            saved.add(market)
        if changed:
            _publish_config(path, (encode_config_value(current) + "\n").encode("utf-8"))
    return saved


_EXIT_KEY = "paper_exits_v1"


def _still_held(home: Path, record: ArmedPack) -> bool:
    from krellbot.run.reconcile import OwnershipIdentity, project_ownership

    identity = OwnershipIdentity(pack_id=record.pack_id, venue=record.venue, pair=record.pair, mode="paper")
    held = project_ownership(home, identity)
    return held.ambiguous or held.attributable_qty > 0


def _pin_pack(home: Path, record: ArmedPack, data: bytes | None = None) -> Path | None:
    """Keep the exact declarative exit rules available if the operator removes the original.

    ``data`` is the bytes the arm checked, when the caller holds them
    (``run.arm_pack``); otherwise the armed file is read.
    """
    import hashlib

    digest = record.pack_sha256
    if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        return None
    target = home / "run" / "managed-exits" / (digest + ".json")
    if target.is_file() and hashlib.sha256(target.read_bytes()).hexdigest() == digest:
        return target
    if data is None:
        try:
            data = Path(record.pack_path).read_bytes()
        except OSError:
            return None
    if hashlib.sha256(data).hexdigest() != digest:
        return None
    target.parent.mkdir(parents=True, exist_ok=True)
    paths.atomic_write(target, data)
    return target


def _exit_market(entry: object) -> tuple[str, str] | None:
    if not isinstance(entry, dict):
        return None
    venue, pair = entry.get("venue"), entry.get("pair")
    if not isinstance(venue, str) or not venue.strip() or not isinstance(pair, str) or not pair.strip():
        return None
    return venue, pair


def _exit_managers(entries: object) -> dict[tuple[str, str], ArmedPack] | None:
    """Index only unambiguous paper records. Never silently pick the last duplicate."""
    if not isinstance(entries, list) or any(_exit_market(entry) is None for entry in entries):
        return None
    managers = _decode_config({"armed": entries})
    existing = {_record_key(a): a for a in managers.armed if a.mode == "paper"}
    return existing if len(existing) == len(entries) else None


def unreadable_paper_exits(raw: dict) -> bool:
    """Every new arm rewrites the shared exit list, even on a different exchange."""
    return _exit_managers(raw.get(_EXIT_KEY, [])) is None


def _transfer_paper_exits(home: Path, payload: dict, retiring: ArmedPack | None, numbered: list[ArmedPack]) -> None:
    """Called under the config writer lock. Keep even a flat stop if a tick could be committing."""
    from krellbot.run.lock import TickLock

    entries = payload.get(_EXIT_KEY, [])
    untouched = []
    if retiring is not None and not numbered and isinstance(entries, list):
        # Stop need only replace its own manager. Keep other markets verbatim,
        # even when this build cannot decode their rules or quantities.
        target = _record_key(retiring)
        affected = []
        for entry in entries:
            market = _exit_market(entry)
            if market is None or market == target:
                affected.append(entry)
            else:
                untouched.append(entry)
        entries = affected
    existing = _exit_managers(entries)
    if existing is None:
        raise ConfigConflict("", "", "Cannot safely update paper exits. Check paper_exits_v1 in config.json.")
    for new in numbered:
        key = _record_key(new)
        old = existing.get(key)
        if old is not None:
            with TickLock(home, old.venue) as idle:
                held = not idle or _still_held(home, old)
                if held and (new.mode != "paper" or new.pack_id != old.pack_id):
                    raise ConfigConflict(*key, "has managed paper exits")
                # Dormant while rearmed. A failed loss-limit write can roll the new
                # arm back at any point, so retain the original until flat.
                if not held:
                    del existing[key]
        if new.mode == "paper":
            _pin_pack(home, new)
    if retiring is not None and retiring.mode == "paper":
        key = _record_key(retiring)
        previous = existing.get(key)
        if previous is not None and previous.pack_id != retiring.pack_id:
            raise ConfigConflict(*key, "has another strategy's paper exits. Check paper_exits_v1 in config.json.")
        with TickLock(home, retiring.venue) as idle:
            if not idle or _still_held(home, retiring):
                manager = copy.copy(retiring)
                pinned = _pin_pack(home, manager)
                if pinned is None and manager.arm_id is None:
                    # Unnumbered legacy arms used the file itself for each tick.
                    # Bind the currently evaluated rules to their actual bytes.
                    import hashlib

                    from krellbot.pack import lint

                    try:
                        rules = Path(manager.pack_path).read_bytes()
                        pack = json.loads(rules)
                        if (
                            isinstance(pack, dict)
                            and pack.get("id") == manager.pack_id
                            and not lint.is_legacy(pack)
                            and not lint.check(pack)
                            and any(_entry_key(m) == key for m in pack["markets"])
                        ):
                            manager.pack_sha256 = hashlib.sha256(rules).hexdigest()
                            pinned = _pin_pack(home, manager)
                    except (KeyError, TypeError, ValueError, OSError):
                        pass
                if pinned is None:
                    raise ConfigConflict(*key, "cannot verify the paper exit rules")
                manager.entries_paused = True
                manager.pack_path = str(pinned)
                existing[key] = manager
            else:
                existing.pop(key, None)
    if untouched or existing:
        payload[_EXIT_KEY] = untouched + [_serialize_armed(a) for a in existing.values()]
    else:
        payload.pop(_EXIT_KEY, None)


def tick_records(home: Path) -> list[ArmedPack]:
    """Include stopped paper positions only for the exit and protection loop."""
    return _tick_records(home, load_config(home))


def unread_tick_records(config: Config) -> list:
    """Records the tick cannot read, including retired paper exit managers."""
    raw = config.loaded.raw if config.loaded is not None else {}
    managers = _decode_config({"armed": raw.get(_EXIT_KEY, [])})
    return config.unread + managers.unread


def _tick_records(home: Path, config: Config) -> list[ArmedPack]:
    raw = config.loaded.raw if config.loaded is not None else {}
    managers = _decode_config({"armed": raw.get(_EXIT_KEY, [])})
    records = list(config.armed)
    for record in managers.armed:
        if (
            record.mode != "paper"
            or find_armed(config, record.venue, record.pair) is not None
            or unread_market(config, record.venue, record.pair)
        ):
            continue
        if _still_held(home, record):
            record.entries_paused = True
            records.append(record)
    return records


def unread_mode_conflict(config: Config, venue: str, mode: str) -> bool:
    """An older reader may recover these runs. Never mix modes on recovery."""
    if config.unread_numbers:
        return True

    from krellbot import secrets as kb_secrets
    from krellbot.pack.venue_registry import PUBLIC_MARKETS

    for entry in config.unread:
        row = entry if isinstance(entry, dict) else {}
        name = row.get("venue")
        if name == venue:
            if row.get("mode", "paper") != mode:
                return True
        elif mode == "live" and (
            not isinstance(name, str) or (name not in kb_secrets.VENUES and name not in PUBLIC_MARKETS)
        ):
            return True
    return False


def _number_new_arms(home: Path, config: Config, current: dict) -> list[ArmedPack]:
    """Number the arms made since the last save, after every number given in this home so far.

    Called under the save lock. The new count is written before config.json,
    so a save that then fails leaves a gap, never a number given twice.
    """
    numbered = [a for a in config.armed if a.arm_id == NEW_ARM_ID]
    if not numbered:
        return []
    # Two arms on different markets can both validate before either saves.
    # Check the locked snapshot and this batch before consuming any arm IDs.
    # Existing mixed homes must still be able to save stops and disarm.
    try:
        snapshot = _decode_config(current)
        exits_unreadable = unreadable_paper_exits(current)
    except (ArithmeticError, TypeError, ValueError, RecursionError) as exc:
        raise ConfigConflict("", "", "cannot verify venue modes") from exc
    if exits_unreadable:
        raise ConfigConflict("", "", "cannot read saved paper exits")
    if snapshot.unread_numbers:
        raise ConfigConflict("", "", "cannot verify venue modes: config.json contains an unread run")
    active = _tick_records(home, snapshot) if any(a.mode == "live" for a in numbered) else snapshot.armed
    candidates = active + config.armed
    for new in numbered:
        # A revision swap preserving the market and mode cannot introduce a mix.
        previous = find_armed(snapshot, new.venue, new.pair)
        if config.loaded and _record_key(new) in config.loaded.keys and previous and previous.mode == new.mode:
            continue
        if (
            unread_mode_conflict(snapshot, new.venue, new.mode)
            or unread_mode_conflict(config, new.venue, new.mode)
            or any(a.venue == new.venue and a.mode != new.mode for a in candidates)
        ):
            raise ConfigConflict(new.venue, new.pair, "has a conflicting run on this exchange")
    last = _last_arm_id(home, current)
    for record in numbered:
        last += 1
        record.arm_id = str(last)
    paths.atomic_write(Path(home) / ARM_COUNT_FILENAME, f"{last}\n".encode("ascii"))
    return numbered


def _last_arm_id(home: Path, current: dict | None) -> int:
    """The last arm number given in this home, from ``last-arm-id``.

    0 only when that file is missing and ``current`` (config.json as it is now)
    holds no numbered arm: no arm was numbered here yet. Otherwise the count
    must be readable, one number, and at least every arm number in ``current``,
    or this raises ArmCountUntrusted.
    """
    path = Path(home) / ARM_COUNT_FILENAME
    entries = current.get("armed") if isinstance(current, dict) else None
    stored = [_stored_arm_id(e) for e in (entries if isinstance(entries, list) else []) if isinstance(e, dict)]
    in_config = max((int(n) for n in stored if n is not None and n.isdigit()), default=0)
    try:
        text = path.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        if in_config:
            raise ArmCountUntrusted(f"{path} is missing, and config.json holds arm {in_config}") from None
        return 0
    except (OSError, UnicodeDecodeError) as exc:
        raise ArmCountUntrusted(f"{path} cannot be read: {exc}") from exc
    if not text.isdigit():
        raise ArmCountUntrusted(f"{path} does not hold one arm number")
    if int(text) < in_config:
        raise ArmCountUntrusted(f"{path} holds {int(text)}, but config.json holds arm {in_config}")
    return int(text)


def _unread_keys(raw: dict) -> dict:
    """The top-level keys of a stored config that this build does not read."""
    return {k: _copy_config_json(v) for k, v in raw.items() if k not in _FILE_FIELDS}


def _now_loaded(config: Config, payload: dict, *, exact: bool) -> None:
    """Count what was just written as loaded, so the next save applies only what changes after it."""
    snapshot = _decode_config(payload)
    written = {_record_key(a): a.stored.raw for a in snapshot.armed}
    if not exact:
        quarantined = {_entry_key(entry) for entry in snapshot.unread} - written.keys()
        config.armed[:] = [a for a in config.armed if _record_key(a) not in quarantined]
        config.unread = snapshot.unread
        config.unread_numbers = snapshot.unread_numbers
    for record in config.armed:
        entry = written.get(_record_key(record))
        if entry is not None:
            record.stored = StoredRecord(raw=_copy_config_json(entry), read_as=_serialize_fields(record))
    config.live_first_armed = bool(payload["live_first_armed"])
    config.loaded = LoadedFile(
        raw=_copy_config_json(payload),
        keys=frozenset(_record_key(a) for a in config.armed if _record_key(a) in written),
        exact=exact,
    )


_SAVE_THREAD_LOCK = threading.Lock()


@contextmanager
def _save_lock(home: Path) -> Iterator[None]:
    """One save at a time per home, in this process and across processes.

    A save not started within ``SAVE_LOCK_TIMEOUT_S`` raises ``TimeoutError``
    (an ``OSError``), so it fails as any failed write does.
    """
    if not _SAVE_THREAD_LOCK.acquire(timeout=SAVE_LOCK_TIMEOUT_S):
        raise TimeoutError("another config save held the lock")
    try:
        deadline = time.monotonic() + SAVE_LOCK_TIMEOUT_S
        fd = os.open(Path(home) / SAVE_LOCK_FILENAME, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            try:
                if os.fstat(fd).st_size == 0:
                    os.write(fd, SAVE_LOCK_NOTE)
            except OSError:
                pass  # another save wrote it first, and may hold it
            while True:
                try:
                    if os.name == "nt":
                        import msvcrt

                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except OSError as exc:
                    if exc.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                        raise
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("another config save held the lock")
                time.sleep(min(0.02, remaining))
            try:
                yield
            finally:
                try:
                    if os.name == "nt":
                        import msvcrt

                        os.lseek(fd, 0, os.SEEK_SET)
                        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl

                        fcntl.flock(fd, fcntl.LOCK_UN)
                except OSError:
                    pass
        finally:
            os.close(fd)
    finally:
        _SAVE_THREAD_LOCK.release()


def _read_file(home: Path) -> dict | None:
    """The file as it is now: {} without one, None when it cannot be read as a config."""
    try:
        return _read_object(home)
    except FileNotFoundError:
        return {}
    except OSError:
        return None


def _record_key(a: ArmedPack) -> tuple[str, str]:
    return a.venue, a.pair


def _entry_key(entry: object) -> tuple[str, str] | None:
    if not isinstance(entry, dict):
        return None
    return str(entry.get("venue", "")), str(entry.get("pair", ""))


def _run(entry: object) -> tuple | None:
    """The run a stored record belongs to (see ``_RUN_FIELDS``), or None for no record."""
    if not isinstance(entry, dict):
        return None
    return tuple(str(entry.get(name)) for name in _RUN_FIELDS)


def _readable_entry(entry: object) -> bool:
    if not isinstance(entry, dict):
        return False
    try:
        _read_record(entry)
    except (InvalidOperation, OverflowError, KeyError, ValueError, TypeError):
        return False
    return True


def _apply_to(current: dict, config: Config) -> dict:
    """This save's own changes, applied to ``current``: what another writer saved meanwhile stays.

    Raises ``ConfigConflict`` instead of replacing a run another writer armed
    meanwhile.
    """
    loaded = config.loaded
    assert loaded is not None
    mine: dict[tuple[str, str], ArmedPack] = {}
    for a in config.armed:
        mine.setdefault(_record_key(a), a)
    was: dict[tuple[str, str], object] = {}
    loaded_entries = loaded.raw.get("armed")
    for entry in loaded_entries if isinstance(loaded_entries, list) else []:
        key = _entry_key(entry)
        if key is not None and _readable_entry(entry):
            was.setdefault(key, entry)
    theirs = current.get("armed")
    merged: list = []
    seen: set[tuple[str, str]] = set()
    for entry in theirs if isinstance(theirs, list) else []:
        key = _entry_key(entry)
        if key is None or key in seen or not _readable_entry(entry):
            merged.append(_copy_config_json(entry))
            continue
        seen.add(key)
        record = mine.get(key)
        if record is None:
            if key not in loaded.keys:
                merged.append(_copy_config_json(entry))  # another writer's, or one this build cannot read
            elif _run(entry) != _run(was.get(key)):
                raise ConfigConflict(*key, "was armed again meanwhile")
            continue  # else this save removed it
        if record.stored is None:
            if key in loaded.keys and _run(entry) == _run(was.get(key)):
                merged.append(_serialize_armed(record))  # this save replaced the run it loaded
                continue
            raise ConfigConflict(*key, "was armed meanwhile")
        if _run(entry) != _run(record.stored.raw):
            if _serialize_fields(record) != record.stored.read_as:
                raise ConfigConflict(*key, "was armed again meanwhile")
            merged.append(_copy_config_json(entry))  # unchanged here: the other writer's run stays
            continue
        merged.append(_changed_fields_onto(record, entry))
    for key, record in mine.items():
        if key not in seen and record.stored is None:
            merged.append(_serialize_armed(record))
        # A record this build loaded that another writer removed meanwhile stays removed.
    loaded_flag = bool(config.loaded.raw.get("live_first_armed", False))
    flag = config.live_first_armed if config.live_first_armed != loaded_flag else current.get("live_first_armed", False)
    out = _unread_keys(current)
    out["armed"] = merged
    out["live_first_armed"] = bool(flag)
    return out


def _changed_fields_onto(record: ArmedPack, entry: dict) -> dict:
    """``entry`` with the fields this build changed in ``record`` since it loaded it."""
    assert record.stored is not None
    out = _copy_config_json(entry)
    now = _serialize_fields(record)
    for name in _RECORD_FIELDS:
        value = now.get(name, _MISSING)
        if value == record.stored.read_as.get(name, _MISSING):
            continue
        if value is _MISSING:
            out.pop(name, None)
        else:
            out[name] = value
    return out


def _serialize_armed(a: ArmedPack) -> dict:
    out = _serialize_fields(a)
    if a.stored is None:
        return out
    if out == a.stored.read_as:
        # Unchanged here: written back as stored, with what this build reads differently.
        return _copy_config_json(a.stored.raw)
    for key, value in a.stored.raw.items():
        if key not in _RECORD_FIELDS:
            out[key] = _copy_config_json(value)
    return out


def _serialize_fields(a: ArmedPack) -> dict:
    out = {name: copy.deepcopy(getattr(a, name)) for name in _RECORD_FIELDS}
    # Decimal -> str so JSON does not lose precision.
    out["cap"] = str(a.cap)
    out["stop"] = str(a.stop)
    out["owned_qty"] = str(a.owned_qty)
    if a.starting_cash is not None:
        out["starting_cash"] = str(a.starting_cash)
    else:
        out["starting_cash"] = None
    # Absent when unset, so an arm that was never closed keeps its exact bytes.
    if a.closed_by_operator_at is None:
        del out["closed_by_operator_at"]
    if a.live_loss_basis is None:
        del out["live_loss_basis"]
    # Off is absent, so an arm that never had a limit keeps its exact bytes.
    if a.daily_loss_limit_pct is None:
        del out["daily_loss_limit_pct"]
    else:
        out["daily_loss_limit_pct"] = str(a.daily_loss_limit_pct)
    # Absent on arms saved before it existed, so they keep their exact bytes.
    if a.arm_id is None:
        del out["arm_id"]
    if not a.hold_generation:
        del out["hold_generation"]
    return out


def _stored_arm_id(entry: dict) -> str | None:
    """The stored arm id; None when absent or not a non-empty string."""
    raw = entry.get("arm_id")
    return raw if isinstance(raw, str) and raw else None


def _stored_closed_at(entry: dict) -> int | None:
    """The stored operator-close time; 0 when present but not an integer, so entries stay held."""
    raw = entry.get("closed_by_operator_at")
    if raw is None:
        return None
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw
    return 0


def entries_held(a: ArmedPack) -> bool:
    """True while the operator holds this arm's new entries: a pause, or a close not yet resumed."""
    return a.entries_paused or a.closed_by_operator_at is not None


def _stored_loss_limit(entry: dict) -> Decimal | None:
    """The stored daily loss limit; NaN when present but not a number, so it fails closed."""
    raw = entry.get("daily_loss_limit_pct")
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, (str, int, float)):
        return Decimal("NaN")
    try:
        return Decimal(str(raw))
    except InvalidOperation:
        return Decimal("NaN")


def set_daily_loss_limit(home: Path, *, venue: str, pair: str, pct: Decimal | None) -> str:
    """Set (or clear, with ``None``) the daily loss limit of the arm on ``venue`` ``pair``.

    Serialized with the stop/pause/resume commands. Returns ``changed``,
    ``unchanged``, ``not_armed``, ``starting_cash_unknown`` (a limit needs a
    starting cash to be a percent of) or ``busy``. Validating ``pct`` is the
    caller's job. Nothing is written unless the result is ``changed``.
    """
    with _paper_command_transaction(home) as acquired:
        if not acquired:
            return "busy"
        return set_daily_loss_limit_locked(home, venue=venue, pair=pair, pct=pct)


def set_daily_loss_limit_locked(home: Path, *, venue: str, pair: str, pct: Decimal | None) -> str:
    """``set_daily_loss_limit`` for a caller that already holds the paper command lock.

    The paper service holds it to read the record it changes for its receipt.
    Returns ``changed``, ``unchanged``, ``not_armed`` or ``starting_cash_unknown``.
    """
    config = load_config(home)
    armed = find_armed(config, venue, pair)
    if armed is None:
        return "not_armed"
    cash = armed.daily_loss_basis
    if pct is not None and (cash is None or not cash.is_finite() or cash <= 0):
        return "starting_cash_unknown"
    current = armed.daily_loss_limit_pct
    if current is pct or (current is not None and pct is not None and current == pct):
        return "unchanged"
    armed.daily_loss_limit_pct = pct
    save_config(home, config)
    return "changed"


def unread_market(config: Config, venue: str, pair: str) -> bool:
    """An unread run still occupies its named market."""
    return any(_entry_key(entry) == (venue, pair) for entry in config.unread)


def unread_paper_balance(config: Config, venue: str, pair: str) -> bool:
    """Whether a quarantined paper run on this market has a corrupt starting balance."""
    for entry in config.unread:
        if (
            not isinstance(entry, dict)
            or _entry_key(entry) != (venue, pair)
            or entry.get("mode", "paper") != "paper"
            or entry.get("starting_cash") is None
        ):
            continue
        try:
            _finite_number(entry["starting_cash"])
        except InvalidOperation:
            return True
    return False


def find_armed(config: Config, venue: str, pair: str) -> ArmedPack | None:
    """Return the armed pack on (venue, pair), or None."""
    for a in config.armed:
        if a.venue == venue and a.pair == pair:
            return a
    return None


def find_armed_by_id(config: Config, pack_id: str) -> ArmedPack | None:
    """Return the first armed pack with the given pack_id, or None."""
    for a in config.armed:
        if a.pack_id == pack_id:
            return a
    return None


def adopt_pending_version(armed: ArmedPack) -> None:
    """Move pending_version into pack_version and clear pending_version."""
    if armed.pending_version and armed.owned_qty == Decimal(0):
        armed.pack_version = armed.pending_version
        armed.pending_version = None
