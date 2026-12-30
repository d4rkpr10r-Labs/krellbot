"""Operator-owned live authorization gate and kill switch.

This release (v0.9.6) is paper-only. ``check_live_send`` therefore refuses
before it reads any operator state: no environment variable, authorization
file, kill-switch release, or stored key can enable a live send. The
policy lives in :mod:`krellbot.release_policy` and is temporary; an
owner-approved code/release change is the only way to re-enable live.

When live is re-enabled, order paths require THREE things, all of them true:

1. ``KRELLBOT_ENABLE_LIVE`` does not refuse the action. Unset and legacy ``"1"``
   impose no restriction. ``"0"`` and invalid values refuse.
2. The operator-written authorization record under
   ``<home>/live-authorization.json`` names the exact ``(venue, pair)`` and
   has not yet expired.
3. The kill switch file under ``<home>/run/kill-switch.json`` is not
   engaged.

The kill switch stops new entries only, as on paper. ``check_live_send``
refuses under it, so live arm, web live arm and promotion stay refused.
``check_live_tick`` lets a killed live tick run its exits, stop repair,
``raise_stop`` and reconcile once the paper-only release, the environment
variable and the grant allow it. The restore fence (a home restore's kill
switch and entries pause, :func:`restore_fence_engaged`) still refuses every
send until the restore's own kill switch is released. After that, a kill
switch whose reason is the restore's brings the fence back. Any other is a
kill switch only, unless an arm whose entries are still paused cannot show
the release (:func:`_restore_kill_released`): no restore hold on its venue,
one that cannot be read, or a freeze record without both generations. A
venue the person confirmed has no paused live arm left.

A home restore fences the home through :func:`engage_restore_fence`, and
nothing else does: the kill switch, a restore hold for each venue with a
live arm (``<home>/run/restore-hold-<venue>.json``, :func:`restore_hold`),
which keeps each restored journal file as the restore left it, and no live
grant from the archive. A kill switch engaged through :func:`engage_kill`
writes no hold and removes no grant, whatever its reason says. Until the
person confirms the venue account and the restored records in Operations
(``run.restored_home``), the hold refuses every new live arm and promotion
on that venue here, with ``CODE_RESTORE_UNCONFIRMED``, and the tick holds
the venue's live entries. A hold that cannot be read holds just the same.

This module is the ONLY place that reads or writes the authorization
record. The workstation grants and revokes it through
:func:`grant_authorization` / :func:`revoke_authorization` behind a typed
``LIVE`` confirmation. Web ``live.arm`` uses :func:`check_web_live_arm`;
when that check passes, ``arm_pack(..., skip_confirm=True)`` arms without
CLI stdin ``Type LIVE to arm:`` (that prompt path is removed — M13.5).
Promotion to live is owner-deferred in this build, so ``check_promotion``
always refuses with ``CODE_PROMOTION_DEFERRED`` even when the rest of the
gate would let the send through.

Before any of that, the home's live-state marker
(:mod:`krellbot.storage.live_marker`) is read. When it records live state
this build cannot manage (the build is older than the marker's
``oldest_build``, or paper-only, or the marker cannot be read), every live
send and every live tick refuses with ``CODE_LIVE_READ_ONLY`` and a message
that names the build to reinstall and says the stop resting at the venue
stays there. ``live_status`` carries the same words as ``downgrade_guard``.
A home without the marker is gated exactly as before.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

from krellbot import release_policy
from krellbot.application.distribution_venues import QUALIFIED_LIVE_VENUES
from krellbot.config import Config, home_file_lock
from krellbot.paths import atomic_write

SCHEMA_VERSION = "1"
AUTH_FILE = "live-authorization.json"
KILL_FILE = "kill-switch.json"
CONFIRMATION_TEXT = "LIVE"
MAX_GRANT_TTL_SECONDS = 7 * 24 * 60 * 60  # seven days

# The workstation's live arm takes each qualified live venue (M46 decision
# D16: Kraken and Coinbase). Taking a venue opens no other gate.
WEB_LIVE_ARM_VENUES = QUALIFIED_LIVE_VENUES

CODE_OK = "ok"
CODE_KILL_SWITCH = "kill_switch_engaged"
CODE_LIVE_DISABLED = "live_disabled"
CODE_LIVE_NOT_AUTHORIZED = "live_not_authorized"
CODE_PROMOTION_DEFERRED = "live_promotion_owner_deferred"
CODE_PAPER_ONLY_RELEASE = release_policy.CODE_PAPER_ONLY_RELEASE
CODE_BAD_INPUT = "bad_input"
CODE_CONFIRMATION_REQUIRED = "confirmation_required"
CODE_AUTHORIZED = "live_authorized"
CODE_REVOKED = "live_authorization_revoked"
CODE_LIVE_ARM_VENUE_UNSUPPORTED = "live_arm_venue_unsupported"
# The home holds live state this build cannot manage (``storage.live_marker``,
# which names the same code). That module is imported where it is used:
# importing ``krellbot.storage`` here would load ``storage.home_backup`` while
# this module is half-initialized, and its backup exclusion of ``AUTH_FILE``
# would silently fall away.
CODE_LIVE_READ_ONLY = "live_state_needs_newer_build"

# ``storage.home_backup`` engages the kill switch with a reason that starts
# with this when it fences a restored home.
RESTORE_FENCE_REASON_PREFIX = "home restored"
# The exact reason a restored home's kill switch carries
# (:func:`engage_restore_fence`). Only the fence records the restore hold: a
# kill switch engaged with this reason through ``engage_kill`` does not.
RESTORE_FENCE_REASON = "home restored; release entries pause and kill switch before live sends"
# A restored home whose venue account and records the person has not confirmed.
CODE_RESTORE_UNCONFIRMED = "restored_home_unconfirmed"
RESTORE_HOLD_KIND = "krellbot.restore_hold"
RESTORE_HOLD_SCHEMA = 1
_RESTORE_HOLD_PREFIX = "restore-hold-"
_RESTORE_HOLD_SUFFIX = ".json"
_RESTORE_HOLD_VENUE_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
# A journal file's name, as the restore hold records it: no folder, no leading dot.
_JOURNAL_FILE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}\.jsonl")
_SHA256_RE = re.compile(r"[0-9a-f]{64}")
# While a restore fence is being recorded (:func:`engage_restore_fence`);
# :func:`release_kill` finishes a fence that stopped part-way.
RESTORE_FENCE_FILE = "restore-fence.json"
RESTORE_FENCE_KIND = "krellbot.restore_fence"
_RESTORE_UNCONFIRMED_MESSAGE = (
    "This home was restored from a backup. Confirm the exchange account and the restored records "
    "in Operations before new live buys on this exchange."
)


@dataclass(frozen=True)
class LiveGateResult:
    """Outcome of a single gate check."""

    code: str
    ok: bool
    message: str

    def to_dict(self) -> dict[str, object]:
        return {
            "schema_version": SCHEMA_VERSION,
            "code": self.code,
            "ok": self.ok,
            "message": self.message,
        }


@dataclass(frozen=True)
class KillState:
    """In-memory shape of the kill switch file."""

    engaged: bool
    reason: str | None
    engaged_at: int | None

    def to_dict(self) -> dict[str, object]:
        return {
            "engaged": self.engaged,
            "reason": self.reason,
            "engaged_at": self.engaged_at,
        }


@dataclass(frozen=True)
class AuthorizationState:
    """Closed-shape snapshot of the operator live authorization record."""

    active: bool
    expires_at: int | None
    grants: tuple[tuple[str, str], ...]

    expiries: tuple[tuple[str, str, int], ...] = ()
    unreadable: bool = False

    def to_dict(self) -> dict[str, object]:
        result: dict[str, object] = {
            "active": self.active,
            "expires_at": self.expires_at,
            "grants": [{"venue": v, "pair": p} for v, p in self.grants],
        }
        if self.expiries:
            result["expiries"] = [{"venue": v, "pair": p, "expires_at": expiry} for v, p, expiry in self.expiries]
        if self.unreadable:
            result["unreadable"] = True
        return result


@dataclass(frozen=True)
class AgreedArm:
    """A live arm whose venue a tick found agreeing with its restored records, and when."""

    pack_id: str
    pair: str
    agreed_at: int


@dataclass(frozen=True)
class JournalFile:
    """One ``journal/*.jsonl`` file as a restore left it: its name, size in bytes, and their SHA-256."""

    name: str
    size: int
    sha256: str


@dataclass(frozen=True)
class RestoreHold:
    """A venue's restore hold.

    ``journal`` is the restored journal as the restore left it
    (:class:`JournalFile`). The journal is only appended to, so those bytes
    are the restored records (``()``: there was no journal; ``None``: it
    could not be listed, so every record counts as restored). ``agreed``
    names the arms a tick found the venue agreeing with. ``unreadable``
    holds every live arm on the venue.
    """

    venue: str
    engaged_at: int | None
    journal: tuple[JournalFile, ...] | None = ()
    agreed: tuple[AgreedArm, ...] = ()
    unreadable: bool = False

    def agreed_at(self, pack_id: str, pair: str) -> int | None:
        return next((a.agreed_at for a in self.agreed if a.pack_id == pack_id and a.pair == pair), None)


# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------


def auth_path(home: Path) -> Path:
    """Path to the operator-owned authorization record."""
    return Path(home) / AUTH_FILE


def kill_path(home: Path) -> Path:
    """Path to the kill switch file."""
    return Path(home) / "run" / KILL_FILE


def _restore_hold_file_name(venue: str) -> str:
    """The name of ``venue``'s restore hold file, worked out from the name alone: nothing is read or resolved."""
    if _RESTORE_HOLD_VENUE_RE.fullmatch(venue) is not None:
        name = venue
    else:
        # For every name UTF-8 can spell, ``surrogatepass`` gives its UTF-8 bytes, so its digest is unchanged.
        name = "~" + hashlib.sha256(venue.encode("utf-8", "surrogatepass")).hexdigest()[:24]
    return f"{_RESTORE_HOLD_PREFIX}{name}{_RESTORE_HOLD_SUFFIX}"


def restore_hold_path(home: Path, venue: str) -> Path:
    """Path to ``venue``'s restore hold: named for the venue, or for its digest when the name is unusual.

    The file name is always one path segment directly in ``<home>/run``: a
    venue name with a separator, a dot or any other unusual character is
    named by the digest of its UTF-8 bytes (a lone surrogate, which UTF-8
    cannot spell, by the bytes ``surrogatepass`` gives it). The folder is
    ``<home>/run`` with its links resolved, so the path names the same file
    as ``<home>/run/<name>``. ``ValueError`` if the name were ever not one
    segment in that folder; ``OSError`` when the folder cannot be resolved.
    """
    file_name = _restore_hold_file_name(venue)
    # CodeQL-recognized sanitizers, as in ``application.packs._open_under_dir``:
    # basename strips directory components, and a name it changes is refused;
    # then the normalized path must lie inside the resolved run folder.
    safe = os.path.basename(file_name)
    if not safe or safe in {".", ".."} or safe != file_name:
        raise ValueError("restore hold file name is not one path segment")
    base_path = os.path.realpath(os.path.join(os.fspath(home), "run"))
    fullpath = os.path.normpath(os.path.join(base_path, safe))
    # ``join(base_path, "")`` ends in exactly one separator, even when the folder is a root.
    if not fullpath.startswith(os.path.join(base_path, "")):
        raise ValueError("restore hold file is not in the run folder")
    return Path(fullpath)


def restore_fence_path(home: Path) -> Path:
    """Path to the record of a restore fence still being recorded (:func:`engage_restore_fence`)."""
    return Path(home) / "run" / RESTORE_FENCE_FILE


# ---------------------------------------------------------------------------
# Time and env shims so check_* can be exercised without globals
# ---------------------------------------------------------------------------


def _resolve_now(now: int | None) -> int:
    return int(time.time()) if now is None else now


def _resolve_env(env: Mapping[str, str] | None, key: str) -> str | None:
    if env is None:
        return os.environ.get(key)
    return env.get(key)


# ---------------------------------------------------------------------------
# Authorization record (product reads and writes via this module only)
# ---------------------------------------------------------------------------


def _unique_fields(items: list[tuple[str, object]]) -> dict | None:
    data = dict(items)
    if len(data) != len(items):
        return None  # Reject this object alone, not valid sibling markets.
    return data


_T = TypeVar("_T")


def _grant_io(operation: Callable[[], _T]) -> _T:
    """Windows can deny an open during replace, or a replace during an open.

    The CRT can report just EACCES without a winerror. Bound the wait to
    75 ms of backoff. Writers keep the marker lock and the same payload.
    Never substitute a cached grant for an unreadable file.
    """
    for delay in (0.005, 0.010, 0.020, 0.040):
        try:
            return operation()
        except PermissionError as exc:
            code = getattr(exc, "winerror", None)
            if code not in (5, 32, 33) and not (code is None and os.name == "nt"):
                raise
            time.sleep(delay)
    return operation()


def _saved_grants(home: Path) -> tuple[dict[tuple[str, str], int], bool]:
    """Read one complete generation. Retain expiry evidence for Guardrails."""
    path = auth_path(home)
    try:
        raw = _grant_io(path.read_bytes)
    except FileNotFoundError:
        return {}, False
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_fields)
    except (ValueError, RecursionError):
        return {}, True
    if not isinstance(data, dict) or data.get("granted_by") != "operator":
        return {}, True
    version = data.get("schema_version")
    rows = data.get("grants")
    if version not in ("1", "2") or not isinstance(rows, list) or not rows:
        return {}, True
    result: dict[tuple[str, str], int] = {}
    invalid = set()
    damaged = False
    for row in rows:
        if not isinstance(row, dict):
            damaged = True
            continue
        v, p = row.get("venue"), row.get("pair")
        if not isinstance(v, str) or not v or not isinstance(p, str) or not p:
            damaged = True
            continue
        key = (v, p)
        expiry = (data if version == "1" else row).get("expires_at")
        if type(expiry) is not int or (version == "2" and key in result):
            invalid.add(key)
            damaged = True
        else:
            result[key] = expiry
    for key in invalid:
        result.pop(key, None)
    return result, damaged


def grant_expiry(home: Path, venue: str, pair: str | None, *, now: int) -> int | None:
    """A missing market can explain a sole expired grant but never clear a rail."""
    try:
        saved, _ = _saved_grants(home)
    except OSError:
        return None
    if pair is None:
        matches = [expiry for (v, _), expiry in saved.items() if v == venue]
        return matches[0] if len(matches) == 1 and matches[0] <= now else None
    return saved.get((venue, pair))


def read_authorization(home: Path, *, now: int) -> list[tuple[str, str]]:
    return list(authorization_state(home, now=now).grants)


def authorization_state(home: Path, *, now: int) -> AuthorizationState:
    """Return active markets without rewriting expired grants on a read."""
    try:
        saved, damaged = _saved_grants(home)
    except OSError:
        return AuthorizationState(False, None, (), unreadable=True)
    active = tuple((v, p, t) for (v, p), t in saved.items() if t > now)
    return AuthorizationState(
        bool(active),
        active[0][2] if len(active) == 1 else None,
        tuple((v, p) for v, p, _ in active),
        active,
        damaged or (bool(saved) and not active),
    )


def _validate_confirmation(confirmation: object) -> LiveGateResult | None:
    if type(confirmation) is not str or confirmation.strip() != CONFIRMATION_TEXT:
        return _refusal(
            CODE_CONFIRMATION_REQUIRED,
            f"type {CONFIRMATION_TEXT} to confirm live authorization",
        )
    return None


def validate_web_live_arm_confirmation(confirmation: object) -> LiveGateResult | None:
    """Refuse when a workstation ``live.arm`` confirmation is present but wrong.

    The Deploy/Operations confirm panel always sends typed ``LIVE``. Older
    M10.1 callers may omit ``confirmation``; omission is allowed so those
    paths stay compatible. A wrong or non-string value is always refused.
    """
    if confirmation is None:
        return None
    if type(confirmation) is not str or confirmation.strip() != CONFIRMATION_TEXT:
        return _refusal(
            CODE_CONFIRMATION_REQUIRED,
            f"type {CONFIRMATION_TEXT} to confirm live arm",
        )
    return None


def check_web_live_arm_venue(venue: object) -> LiveGateResult | None:
    """Refuse web ``live.arm`` for a venue outside ``WEB_LIVE_ARM_VENUES``.

    Those are the qualified live venues. Passing this check opens no other
    gate: :func:`check_web_live_arm` still decides the arm for the exact
    venue and pair.
    """
    if type(venue) is not str or not venue.strip():
        return _refusal(CODE_BAD_INPUT, "venue must be a non-empty string")
    clean = venue.strip().lower()
    if clean not in WEB_LIVE_ARM_VENUES:
        return _refusal(
            CODE_LIVE_ARM_VENUE_UNSUPPORTED,
            f"web live arm supports {' and '.join(sorted(WEB_LIVE_ARM_VENUES))} only in this release",
        )
    return None


def _validate_venue_pair(venue: object, pair: object) -> tuple[str, str] | LiveGateResult:
    if type(venue) is not str or not venue.strip():
        return _refusal(CODE_BAD_INPUT, "venue must be a non-empty string")
    if type(pair) is not str or not pair.strip():
        return _refusal(CODE_BAD_INPUT, "pair must be a non-empty string")
    return venue, pair


def _validate_expires_at(expires_at: object, *, now: int) -> int | LiveGateResult:
    if type(expires_at) is not int:
        return _refusal(CODE_BAD_INPUT, "expires_at must be an int unix timestamp")
    if expires_at <= now:
        return _refusal(CODE_BAD_INPUT, "expires_at must be in the future")
    if expires_at - now > MAX_GRANT_TTL_SECONDS:
        return _refusal(
            CODE_BAD_INPUT,
            f"expires_at must be within {MAX_GRANT_TTL_SECONDS} seconds from now",
        )
    return expires_at


def grant_authorization(
    home: Path,
    *,
    venue: str,
    pair: str,
    expires_at: int,
    confirmation: str,
    now: int,
) -> LiveGateResult:
    """Grant one exact market without changing any other expiry."""
    if release_policy.paper_only_release_active():
        return _refusal(CODE_PAPER_ONLY_RELEASE, release_policy.paper_only_message())
    confirm_refusal = _validate_confirmation(confirmation)
    if confirm_refusal is not None:
        return confirm_refusal
    venue_pair = _validate_venue_pair(venue, pair)
    if isinstance(venue_pair, LiveGateResult):
        return venue_pair
    clean_venue, clean_pair = venue_pair
    clean_expires = _validate_expires_at(expires_at, now=now)
    if isinstance(clean_expires, LiveGateResult):
        return clean_expires

    return _change_grant(home, (clean_venue, clean_pair), clean_expires)


def revoke_authorization(
    home: Path, *, venue: object = None, pair: object = None, now: int | None = None
) -> LiveGateResult:
    """Never infer a market, even if there is only one grant."""
    if release_policy.paper_only_release_active():
        return _refusal(CODE_PAPER_ONLY_RELEASE, release_policy.paper_only_message())
    key = _validate_venue_pair(venue, pair)
    if isinstance(key, LiveGateResult):
        return _refusal(CODE_BAD_INPUT, "Choose both a venue and a pair to revoke one grant.")
    return _change_grant(home, key, None)


def _change_grant(home: Path, key: tuple[str, str], expiry: int | None) -> LiveGateResult:
    # The marker lock already serializes threads and processes. Holding it
    # throughout also excludes a new arm between marker inspection and replace.
    from krellbot.storage import live_marker

    path = auth_path(home)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with live_marker.locked(home):
            saved, _ = _saved_grants(home)
            if expiry is None:
                if key not in saved:
                    return _refusal(CODE_LIVE_NOT_AUTHORIZED, "No saved grant for that venue and pair.")
                del saved[key]
            else:
                saved[key] = expiry
            payload = {
                "schema_version": "2",
                "granted_by": "operator",
                "grants": [{"venue": v, "pair": p, "expires_at": t} for (v, p), t in saved.items()],
            }
            raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
            marker = live_marker.read_marker(home)
            if marker is not None:
                if not isinstance(marker, live_marker.Marker):
                    return _refusal(CODE_LIVE_READ_ONLY, "The live state marker could not be read.")
                for venue, reasons in marker.venues.items():
                    live_marker.raise_marker(home, venue, reasons)
            if saved:
                _grant_io(lambda: atomic_write(path, raw, mode=0o600))
            else:
                _grant_io(path.unlink)
    except live_marker.LiveMarkerRefused:
        return _refusal(CODE_LIVE_READ_ONLY, "The saved live state requires a compatible build.")
    except live_marker.LiveMarkerError:
        return _refusal(CODE_BAD_INPUT, "Could not lock or update live state. No grant changed.")
    except OSError:
        return _refusal(CODE_BAD_INPUT, "Could not read or save live authorization.")
    if expiry is None:
        return LiveGateResult(CODE_REVOKED, True, "live authorization revoked")
    return LiveGateResult(CODE_AUTHORIZED, True, f"live authorization granted for {key[0]} {key[1]}")


# ---------------------------------------------------------------------------
# Kill switch
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FreezeState:
    generation: int | None
    engaged: bool


class EntryFrozen(ValueError):
    """The current entry instruction must be discarded, even after release."""


def _generation_path(home: Path) -> Path:
    return kill_path(home).with_name("entry-freeze.json")


# What the freeze record keeps of its history (:func:`_advance`), each as a generation: ``restored`` that of
# the kill switch the latest home restore engaged (:func:`engage_restore_fence`), ``released`` that of the
# latest release (:func:`release_kill`). A home backup leaves it out, and a restored home keeps none of the
# saved home's (:func:`drop_saved_freeze_history`).
_FREEZE_HISTORY = ("restored", "released")


def _freeze_record(home: Path) -> tuple[FreezeState, dict[str, int]]:
    """The freeze generation and state, and the history the record keeps (``_FREEZE_HISTORY``).

    A history entry is left out unless it is a generation no later than the
    record's own. A record that cannot be read keeps none.
    """
    try:
        record = json.loads(_generation_path(home).read_bytes())
        if (
            type(record) is dict
            and record.get("schema_version") == "1"
            and type(record.get("engaged")) is bool
            and type(record.get("generation")) is int
            and record["generation"] > 0
        ):
            generation = record["generation"]
            history = {
                key: record[key]
                for key in _FREEZE_HISTORY
                if type(record.get(key)) is int and 0 < record[key] <= generation
            }
            return FreezeState(generation, record["engaged"]), history
    except FileNotFoundError:
        return FreezeState(0, False), {}  # untouched or legacy home
    except (OSError, ValueError, RecursionError):
        pass
    return FreezeState(None, True), {}


def drop_saved_freeze_history(staged: Path) -> None:
    """Drop the history (``_FREEZE_HISTORY``) from the freeze record of home files staged for a backup or a restore.

    The history is the home's own: its restore and its releases. In another
    home :func:`_restore_kill_released` would read the release as that
    home's. ``storage.home_backup.create`` calls this on a staged copy of the
    home's record before it archives it, so a restore by an older build,
    which copies the record as the archive carries it, brings none.
    ``storage.home_backup.restore`` calls it on the archive's files before
    any of them moves into the home: an archive an older build made can
    still carry the history, and a restore that stopped before it recorded
    its own kill switch would leave it there. Every other key is kept as
    read. A record that is missing, cannot be read, is not a JSON object or
    keeps no history is left as it is (:func:`_freeze_record` reads no
    history from one it cannot read). Nothing else uses the staged files, so
    the write is neither atomic nor locked. ``OSError`` from it propagates.
    """
    path = _generation_path(staged)
    try:
        record = json.loads(path.read_bytes())  # read as :func:`_freeze_record` reads it
    except (OSError, ValueError, RecursionError):
        return
    if type(record) is not dict or not any(key in record for key in _FREEZE_HISTORY):
        return
    for key in _FREEZE_HISTORY:
        record.pop(key, None)
    path.write_bytes(json.dumps(record, sort_keys=True).encode("utf-8"))


def _generation(home: Path) -> FreezeState:
    return _freeze_record(home)[0]


def freeze_state(home: Path) -> FreezeState:
    """Snapshot only. A writer must compare under entry_commit through durable commit."""
    record = _generation(home)
    return FreezeState(record.generation, record.engaged or _legacy_kill(home).engaged)


def kill_state(home: Path) -> KillState:
    legacy = _legacy_kill(home)
    if not legacy.engaged and _generation(home).engaged:
        return KillState(True, "entry freeze state unavailable", None)
    return legacy


_ENTRY_LOCK = ".entry-freeze.lock"


@contextmanager
def _freeze_lock(home: Path) -> Iterator[None]:
    with home_file_lock(home, _ENTRY_LOCK) as acquired:
        if not acquired:
            raise EntryFrozen("freeze_lock_busy")
        yield


@contextmanager
def entry_commit(home: Path, expected: int | None) -> Iterator[None]:
    """Compare and hold the generation through a local paper commit. Never hold across network I/O."""
    with entry_decision(home, expected) as permitted:
        if not permitted:
            raise EntryFrozen(CODE_KILL_SWITCH)
        yield


_entry_holders = threading.local()


@contextmanager
def _entry_lock(home: Path) -> Iterator[bool]:
    """Only nested commits in the same process, thread and home may reuse a lock.

    Local venue callbacks can synchronously re-arm. The outer commit still owns
    the kernel lock throughout. Freeze and release writers always take it anew.
    """
    key = (os.getpid(), Path(home).resolve())
    held = getattr(_entry_holders, "homes", frozenset())
    if key in held:
        yield True
        return
    with home_file_lock(home, _ENTRY_LOCK) as acquired:
        if not acquired:
            yield False
            return
        _entry_holders.homes = held | {key}
        try:
            yield True
        finally:
            _entry_holders.homes = held


# The lock alone, yielding whether it was taken: for a local pause or stop,
# which needs no permission to buy, and for a buy telling a busy lock from a freeze.
entry_lock = _entry_lock


@contextmanager
def entry_decision(home: Path, expected: int | None) -> Iterator[bool]:
    """Keep freeze writers out while a ledger commits a fill or releases its reservation."""
    with _entry_lock(home) as acquired:
        if not acquired:
            # A timeout is a denial too. The caller can still cancel a
            # previous reservation without obtaining permission to buy.
            yield False
            return
        state = freeze_state(home)
        permitted = not state.engaged and type(expected) is int and state.generation == expected
        yield permitted and not _paper_loss_hold(home)


def _paper_loss_hold(home: Path) -> bool:
    """Evaluate local paper limits under the entry lock. No provider reads here."""
    from krellbot.application import global_loss

    if not global_loss.enabled(home):
        return False
    try:
        reason = global_loss.refusal(home)
    except (OSError, ValueError, TypeError, ArithmeticError):
        reason = "paper_loss_unknown"
    if reason is None:
        return False
    try:
        _engage_locked(home, reason, int(time.time()))
    except (OSError, EntryFrozen):
        # Admission must still refuse so a pending reservation can be cancelled.
        pass
    return True


def check_paper_loss(home: Path, *, update: dict | None = None) -> str | None:
    """Run after a paper observation or settlement, even if nobody tries to enter.

    Returns ``"held"`` when a limit refused and the freeze is now engaged, and
    ``"pending"`` when the entry lock stayed busy or the freeze could not be
    engaged: every entry admission still checks the limits under the lock.
    None when no limit is set, the freeze was already engaged or the limits
    are clear. Only ``run.close_position`` reports it.
    """
    from krellbot.application import global_loss

    if update is None and not global_loss.enabled(home):
        return None
    with _entry_lock(home) as acquired:
        if not acquired:
            if update is not None:
                raise EntryFrozen("freeze_lock_busy")
            return "pending"
        if update is not None:
            global_loss.save(home, update)
        if freeze_state(home).engaged or not _paper_loss_hold(home):
            return None
        return "held" if freeze_state(home).engaged else "pending"


def _advance(home: Path, *, engaged: bool, restored: bool = False) -> None:
    """Move the freeze to its next generation, engaged or released; the caller holds the entry lock.

    The record keeps its history: a release records its generation as
    ``released``, and the kill switch of a home restore (``restored``)
    records its generation as ``restored`` (:func:`_restore_kill_released`
    compares them). ``EntryFrozen`` when the record cannot be read.
    """
    current, history = _freeze_record(home)
    if current.generation is None:
        raise EntryFrozen("freeze_generation_unavailable")
    generation = current.generation + 1
    if not engaged:
        history["released"] = generation
    if restored:
        history["restored"] = generation
    payload = {"schema_version": "1", "generation": generation, "engaged": engaged, **history}
    atomic_write(_generation_path(home), json.dumps(payload, sort_keys=True).encode("utf-8"), mode=0o600)


def _legacy_kill(home: Path) -> KillState:
    """Read the kill switch file. Fail closed if it is unreadable or malformed."""
    path = kill_path(home)
    try:
        data = json.loads(path.read_bytes())
    except FileNotFoundError:
        return KillState(False, None, None)
    except (OSError, ValueError, RecursionError):
        return KillState(True, "kill switch file unreadable", None)
    if type(data) is not dict:
        return KillState(True, "kill switch file unreadable", None)
    engaged = data.get("engaged")
    reason = data.get("reason")
    engaged_at = data.get("engaged_at")
    if engaged is not True:
        return KillState(True, "kill switch file unreadable", None)
    if type(reason) is not str:
        return KillState(True, "kill switch file unreadable", None)
    if type(engaged_at) is not int:
        return KillState(True, "kill switch file unreadable", None)
    return KillState(True, reason, engaged_at)


def _validate_engage_reason(reason: object) -> str:
    if type(reason) is not str:
        raise ValueError("reason must be a string")
    if len(reason) < 1 or len(reason) > 200:
        raise ValueError("reason must be 1..200 characters")
    if "\n" in reason or "\r" in reason:
        raise ValueError("reason must not contain newline characters")
    return reason


def _validate_engage_now(now: object) -> int:
    if type(now) is not int:
        raise ValueError("now must be an int")
    return now


def engage_kill(home: Path, *, reason: str, now: int) -> KillState:
    """Write the kill switch file and return the new state.

    Only the kill switch: whatever ``reason`` says, no restore hold is
    recorded and no grant is removed. A restored home is fenced by
    :func:`engage_restore_fence`.
    """
    return _engage(home, reason=reason, now=now, expected=None)


def freeze_paper_entries(home: Path, *, generation: int, now: int) -> KillState:
    """A remote request may freeze only the observed, still-released generation."""
    if type(generation) is not int or generation < 0:
        raise EntryFrozen("stale_generation")
    return _engage(home, reason="Remote entry freeze", now=now, expected=generation)


def _engage(home: Path, *, reason: str, now: int, expected: int | None) -> KillState:
    clean_reason = _validate_engage_reason(reason)
    clean_now = _validate_engage_now(now)
    with _freeze_lock(home):
        if expected is not None and freeze_state(home) != FreezeState(expected, False):
            raise EntryFrozen("stale_generation")
        return _engage_locked(home, clean_reason, clean_now)


def _engage_locked(home: Path, clean_reason: str, clean_now: int, *, restored: bool = False) -> KillState:
    path = kill_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        {"engaged": True, "reason": clean_reason, "engaged_at": clean_now},
        sort_keys=True,
        separators=(",", ":"),
    )
    # A crash between writes must leave at least one engaged record.
    atomic_write(path, payload.encode("utf-8"), mode=0o600)
    _advance(home, engaged=True, restored=restored)
    return KillState(True, clean_reason, clean_now)


def engage_restore_fence(home: Path, *, now: int) -> KillState:
    """Fence a restored ``home``: its kill switch, its restore holds, and no saved grant.

    ``storage.home_backup.restore`` calls this once the archive is in place;
    nothing else does. The kill switch is engaged first, with
    ``RESTORE_FENCE_REASON``. Then a record that the fence is being recorded
    is written (:func:`restore_fence_path`), the restore hold of each venue
    with a live arm (:func:`_record_restore_holds`), the live grant the
    archive carried is removed (a grant from the saved home never counts),
    and the record is removed. If the config may hide a quarantined live
    run, record a hold on every venue it could belong to. If interrupted,
    recovery must also fence live runs the restore could not pause.
    ``OSError`` propagates with the kill switch engaged. While the record stands, :func:`release_kill` finishes the
    fence before it releases anything.

    When the record itself cannot be written, nothing will finish the fence,
    so all of it is tried before that error is raised: the grant is removed
    first, then each venue's hold is written whether or not the others can
    be (:func:`_hold_every_live_venue`). A venue whose hold cannot be
    written keeps only the hold the archive carried for it, if any.
    """
    clean_now = _validate_engage_now(now)
    # A concurrent release must not clear the switch between engagement
    # and recording the holds and removing the archived grant.
    with _freeze_lock(home):
        # The freeze record keeps this generation, so a later kill switch can be told from this one.
        state = _engage_locked(home, RESTORE_FENCE_REASON, clean_now, restored=True)
        from krellbot.config import load_config

        try:
            snapshot = load_config(home)
            hold_recovered_runs = bool(_quarantined_restore_venues(snapshot))
        except (OSError, ValueError, ArithmeticError, RecursionError):
            # If the read fails, a later repair may reveal live runs.
            snapshot = None
            hold_recovered_runs = True
        try:
            _write_restore_fence(home, now=clean_now, hold_recovered_runs=hold_recovered_runs)
        except OSError:
            try:
                _drop_saved_grant(home)
            except OSError:
                pass  # the holds are still tried; the record's error is the one raised
            _hold_every_live_venue(home, now=clean_now, snapshot=snapshot)
            raise
        _record_restore_holds(home, now=clean_now)
        _drop_saved_grant(home)
        restore_fence_path(home).unlink()
        return state


def release_kill(home: Path) -> KillState:
    """Remove the kill switch file if present and return the released state.

    A restore fence that stopped part-way is finished first
    (:func:`_finish_restore_fence`). When it cannot be, its error
    (``OSError`` or ``ValueError``, or whatever keeps the config from being
    read) propagates and the kill switch stays engaged.
    """
    path = kill_path(home)
    with _freeze_lock(home):
        _finish_restore_fence(home)
        if freeze_state(home).engaged:
            path.parent.mkdir(parents=True, exist_ok=True)
            _advance(home, engaged=False)
            path.unlink(missing_ok=True)
    return KillState(False, None, None)


# ---------------------------------------------------------------------------
# Restore hold (``run.restored_home`` decides what it holds and confirms it)
# ---------------------------------------------------------------------------


def _write_restore_fence(home: Path, *, now: int, hold_recovered_runs: bool) -> None:
    """Record that a restore fence engaged at ``now`` is being recorded. ``OSError`` propagates."""
    path = restore_fence_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"kind": RESTORE_FENCE_KIND, "schema_version": RESTORE_HOLD_SCHEMA, "engaged_at": now}
    if hold_recovered_runs:
        payload["hold_recovered_runs"] = True
    atomic_write(path, (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8"), mode=0o600)


def _restore_fence_details(raw: bytes | None) -> tuple[int | None, bool]:
    """Read the time and whether release must also fence recovered runs."""
    if raw is None:
        return None, True
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None, True
    if type(data) is not dict or data.get("kind") != RESTORE_FENCE_KIND:
        return None, True
    engaged_at = data.get("engaged_at")
    return (engaged_at if _hold_int(engaged_at) else None), "hold_recovered_runs" in data


def _drop_saved_grant(home: Path) -> None:
    """Remove the live grant: the one in a restored home came from the saved home. ``OSError`` propagates."""
    from krellbot.storage import live_marker

    try:
        with live_marker.locked(home):
            auth_path(home).unlink()
    except FileNotFoundError:
        pass
    except live_marker.LiveMarkerError as exc:
        raise OSError("Could not lock live authorization for restore") from exc


def _config_arms(home: Path, *, must_exist: bool = False) -> list | None:
    """Every armed record in ``home``'s config; ``None`` when the config does not read as one, entry by entry.

    A file that is not a JSON object, whose ``armed`` is not a list, or with
    an entry this build cannot read could hide a live arm. A missing file
    holds none unless recovery requires proof that the file was repaired.
    Read failures propagate.
    """
    # A leaf module (it imports only ``paths``); needed only for a restore.
    from krellbot.config import load_config, read_existing_config

    config = read_existing_config(home) if must_exist else load_config(home)
    if config.loaded is None or config.unread or type(config.loaded.raw.get("armed", [])) is not list:
        return None
    return config.armed


def _finish_restore_fence(home: Path) -> None:
    """Finish a restore fence that stopped part-way. Nothing to do without its record.

    The live grant is removed, and every restore hold is replaced by a
    strict one (``journal`` ``None``: every record counts as restored) for
    each venue with a live arm whose entries are still paused. A venue the
    person confirmed meanwhile has none, so it is not held again. Then the
    record is removed. A config that does not read entry by entry
    (:func:`_config_arms`) cannot show which arms are paused, so then
    nothing is done and ``ValueError`` is raised. Every error propagates
    (``OSError``, ``ValueError``, and whatever else keeps the config from
    being read) and leaves the record standing.
    """
    path = restore_fence_path(home)
    try:
        raw: bytes | None = path.read_bytes()
    except FileNotFoundError:
        return
    except OSError:
        raw = None  # it stands, but cannot be read: finished all the same
    engaged_at, hold_recovered_runs = _restore_fence_details(raw)
    arms = _config_arms(home, must_exist=hold_recovered_runs)
    if arms is None:
        raise ValueError("the config cannot show which live runs the restore paused")
    venues = sorted(
        {
            a.venue
            for a in arms
            if a.mode == "live" and (a.entries_paused or hold_recovered_runs) and isinstance(a.venue, str) and a.venue
        }
    )
    _drop_saved_grant(home)
    clear_restore_holds(home)
    for venue in venues:
        write_restore_hold(home, RestoreHold(venue=venue, engaged_at=engaged_at, journal=None))
    path.unlink()


def _journal_extent(home: Path) -> tuple[JournalFile, ...] | None:
    """Each ``journal/*.jsonl`` file as it is now (:class:`JournalFile`), by name.

    ``()`` when there is no journal. ``None`` when it cannot be listed or
    read, or a file has a name the hold cannot record: then every record
    counts as restored, which compares all of them with the venue.
    """
    journal_dir = Path(home) / "journal"
    extent: list[JournalFile] = []
    try:
        if not journal_dir.is_dir():
            return ()
        for path in sorted(journal_dir.glob("*.jsonl")):
            if not path.is_file():
                continue
            if _JOURNAL_FILE_RE.fullmatch(path.name) is None:
                return None
            data = path.read_bytes()
            extent.append(JournalFile(path.name, len(data), hashlib.sha256(data).hexdigest()))
    except OSError:
        return None
    return tuple(extent)


def _quarantined_restore_venues(config: Config) -> set[str]:
    """Venues any unread run or unreadable config could hide."""
    if config.unread_file:
        return set(QUALIFIED_LIVE_VENUES)
    # A malformed timestamp can reject a run without setting unread_numbers.
    venues: set[str] = set()
    for entry in config.unread:
        if isinstance(entry, dict) and entry.get("mode") == "paper":
            continue
        name = entry.get("venue") if isinstance(entry, dict) else None
        if isinstance(name, str) and name in QUALIFIED_LIVE_VENUES:
            venues.add(name)
        else:
            venues.update(QUALIFIED_LIVE_VENUES)
    return venues


def _live_restore_venues(config: Config) -> list[str]:
    readable = {a.venue for a in config.armed if a.mode == "live" and isinstance(a.venue, str) and a.venue}
    return sorted(readable | _quarantined_restore_venues(config))


def _record_restore_holds(home: Path, *, now: int) -> None:
    """Record the restore hold of each venue with a live arm in the restored ``home``.

    Every hold the archive carried is removed first, so a home restored
    again is held again from the start. Each hold keeps the restored
    journal (:class:`RestoreHold`): ``run.restored_home`` reads the
    restored records from it. Reads only ``home``: the restore may run
    while ``KRELLBOT_HOME`` names another home. ``OSError`` propagates.
    """
    # A leaf module (it imports only ``paths``); needed only on a restore.
    from krellbot.config import load_config

    clear_restore_holds(home)
    venues = _live_restore_venues(load_config(home))
    if not venues:
        return
    journal = _journal_extent(home)
    for venue in venues:
        write_restore_hold(home, RestoreHold(venue=venue, engaged_at=now, journal=journal))


def _hold_every_live_venue(home: Path, *, now: int, snapshot: Config | None) -> None:
    """Write the restore hold of each venue with a live arm, each whether or not the others can be. Never raises.

    For a fence whose record could not be written (:func:`engage_restore_fence`):
    nothing will finish it, so no hold is removed. Each hold is written over
    the one the archive carried for its venue, and one that cannot be
    written leaves that one in place. The venues are those of the live arms
    the config shows, as for :func:`_record_restore_holds`, even beside an
    entry this build cannot read; a config that cannot be read at all leaves
    every hold as the archive carried it.
    """
    # A leaf module (it imports only ``paths``); needed only for a restore.
    from krellbot.config import load_config

    try:
        config = load_config(home)
        if config.unread_file or (config.unread_numbers and (snapshot is None or config.loaded != snapshot.loaded)):
            # A new read failure with no durable fence leaves the archived holds intact.
            return
        venues = _live_restore_venues(config)
    except (OSError, ValueError, ArithmeticError, RecursionError):  # whatever keeps the config from being read
        return
    journal = _journal_extent(home) if venues else ()
    for venue in venues:
        try:
            write_restore_hold(home, RestoreHold(venue=venue, engaged_at=now, journal=journal))
        except OSError:
            continue


def _unreadable_hold(venue: str) -> RestoreHold:
    return RestoreHold(venue=venue, engaged_at=None, journal=None, unreadable=True)


def _hold_int(raw: object) -> bool:
    return type(raw) is int and raw >= 0


def _hold_text(raw: object) -> bool:
    return type(raw) is str and bool(raw)


def _parse_journal_extent(raw: object) -> tuple[JournalFile, ...] | None:
    """The restored journal ``raw`` records; ``ValueError`` when it cannot be read."""
    if raw is None:
        return None
    if type(raw) is not list:
        raise ValueError("journal")
    extent: dict[str, JournalFile] = {}
    for entry in raw:
        if type(entry) is not dict:
            raise ValueError("journal")
        name, size, digest = entry.get("name"), entry.get("size"), entry.get("sha256")
        if type(name) is not str or _JOURNAL_FILE_RE.fullmatch(name) is None or name in extent or not _hold_int(size):
            raise ValueError("journal")
        if type(digest) is not str or _SHA256_RE.fullmatch(digest) is None:
            raise ValueError("journal")
        extent[name] = JournalFile(name, size, digest)
    return tuple(extent[name] for name in sorted(extent))


def _parse_restore_hold(raw: bytes) -> RestoreHold | None:
    """The hold ``raw`` holds, or ``None`` when any part of it cannot be read."""
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    if type(data) is not dict:
        return None
    if data.get("kind") != RESTORE_HOLD_KIND or data.get("schema_version") != RESTORE_HOLD_SCHEMA:
        return None
    venue = data.get("venue")
    engaged_at = data.get("engaged_at")
    agreed_raw = data.get("agreed")
    if not _hold_text(venue) or type(agreed_raw) is not list or "journal" not in data:
        return None
    if engaged_at is not None and not _hold_int(engaged_at):
        return None
    try:
        journal = _parse_journal_extent(data.get("journal"))
    except ValueError:
        return None
    agreed: list[AgreedArm] = []
    for entry in agreed_raw:
        if type(entry) is not dict:
            return None
        pack_id, pair, agreed_at = entry.get("pack_id"), entry.get("pair"), entry.get("agreed_at")
        if not _hold_text(pack_id) or not _hold_text(pair) or not _hold_int(agreed_at):
            return None
        agreed.append(AgreedArm(pack_id, pair, agreed_at))
    return RestoreHold(venue=venue, engaged_at=engaged_at, journal=journal, agreed=tuple(agreed))


def restore_hold(home: Path, venue: str) -> RestoreHold | None:
    """``venue``'s restore hold; ``None`` when there is none.

    Never raises. Only a hold file that is not there means there is none. A
    run folder that cannot be resolved, whatever the error, and a file that
    cannot be read, or that does not name ``venue``, are an unreadable hold:
    it holds every live arm on the venue.
    """
    if type(venue) is not str or not venue:
        return None  # no hold is ever written for such a name
    try:
        path = restore_hold_path(home, venue)
    except OSError:
        # Even "not found": resolving does not need the folder to be there, so whether a hold stands is not known.
        return _unreadable_hold(venue)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError:
        return _unreadable_hold(venue)
    hold = _parse_restore_hold(raw)
    if hold is None or hold.venue != venue:
        return _unreadable_hold(venue)
    return hold


def restore_holds(home: Path) -> list[RestoreHold]:
    """Every restore hold in the home, by venue. Never raises.

    A file named for a digest that cannot be read names no venue, so it is
    left out here; it still holds its venue through :func:`restore_hold`.
    """
    run_dir = Path(home) / "run"
    try:
        names = sorted(
            p.name
            for p in run_dir.iterdir()
            if p.name.startswith(_RESTORE_HOLD_PREFIX) and p.name.endswith(_RESTORE_HOLD_SUFFIX)
        )
    except OSError:
        return []
    holds: dict[str, RestoreHold] = {}
    for name in names:
        stem = name[len(_RESTORE_HOLD_PREFIX) : -len(_RESTORE_HOLD_SUFFIX)]
        if _RESTORE_HOLD_VENUE_RE.fullmatch(stem) is not None:
            venue: str | None = stem
        else:
            try:
                parsed = _parse_restore_hold((run_dir / name).read_bytes())
            except OSError:
                parsed = None
            venue = parsed.venue if parsed is not None else None
            # By name alone: only ``restore_hold`` resolves the folder, and it reads any error there as an
            # unreadable hold.
            if venue is None or _restore_hold_file_name(venue) != name:
                continue
        hold = restore_hold(home, venue)
        if hold is not None:
            holds[venue] = hold
    return [holds[v] for v in sorted(holds)]


def write_restore_hold(home: Path, hold: RestoreHold) -> None:
    """Write ``hold`` atomically, as readable JSON with sorted keys. ``OSError`` propagates."""
    payload = {
        "kind": RESTORE_HOLD_KIND,
        "schema_version": RESTORE_HOLD_SCHEMA,
        "venue": hold.venue,
        "engaged_at": hold.engaged_at,
        "journal": None
        if hold.journal is None
        else [{"name": f.name, "size": f.size, "sha256": f.sha256} for f in hold.journal],
        "agreed": [{"pack_id": a.pack_id, "pair": a.pair, "agreed_at": a.agreed_at} for a in hold.agreed],
    }
    path = restore_hold_path(home, hold.venue)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")
    atomic_write(path, data, mode=0o600)


def clear_restore_hold(home: Path, venue: str) -> None:
    """Remove ``venue``'s restore hold. ``OSError`` other than a missing file propagates."""
    # A missing run folder during resolution tells us nothing about the hold.
    path = restore_hold_path(home, venue)
    path.unlink(missing_ok=True)


def clear_restore_holds(home: Path) -> None:
    """Remove every restore hold file in the home, readable or not. ``OSError`` propagates."""
    run_dir = Path(home) / "run"
    try:
        paths = [
            p
            for p in run_dir.iterdir()
            if p.name.startswith(_RESTORE_HOLD_PREFIX) and p.name.endswith(_RESTORE_HOLD_SUFFIX)
        ]
    except FileNotFoundError:
        return
    for path in paths:
        try:
            path.unlink()
        except FileNotFoundError:
            pass


# ---------------------------------------------------------------------------
# Gate checks
# ---------------------------------------------------------------------------


def _refusal(code: str, message: str) -> LiveGateResult:
    return LiveGateResult(code=code, ok=False, message=message)


def _read_only_refusal(home: Path, *, venue: str | None = None) -> LiveGateResult | None:
    """Refuse every live send and tick while the home holds live state this build cannot manage.

    A build that cannot manage the marker writes no live state anywhere, so
    the refusal is not limited to the marker's venues; the message names
    ``venue`` when the marker holds it.
    """
    from krellbot.storage import live_marker

    guard = live_marker.guard(home)
    if not guard.blocked:
        return None
    return _refusal(CODE_LIVE_READ_ONLY, guard.message(venue))


def _environment_refuses_live(env: Mapping[str, str] | None) -> bool:
    """The environment switch can refuse live actions, without granting them."""
    return _resolve_env(env, "KRELLBOT_ENABLE_LIVE") not in (None, "1")


def _check_operator_authorization(
    home: Path,
    *,
    venue: str,
    pair: str,
    env: Mapping[str, str] | None,
    now: int | None,
) -> LiveGateResult:
    """``KRELLBOT_ENABLE_LIVE`` and an operator grant for the exact venue/pair."""
    if _environment_refuses_live(env):
        return _refusal(CODE_LIVE_DISABLED, "KRELLBOT_ENABLE_LIVE disables live sends")
    grants = read_authorization(home, now=_resolve_now(now))
    if (venue, pair) not in grants:
        return _refusal(
            CODE_LIVE_NOT_AUTHORIZED,
            "live send not authorized for venue/pair",
        )
    return LiveGateResult(CODE_OK, True, "live send authorized")


def check_live_send(
    home: Path,
    *,
    venue: str,
    pair: str,
    env: Mapping[str, str] | None = None,
    now: int | None = None,
) -> LiveGateResult:
    """Authorize (or refuse) a single live send, a new entry included.

    The kill switch refuses here, so live arm, web live arm and promotion stay
    refused while it is engaged. A live tick is gated by
    :func:`check_live_tick`, which keeps exits and stops running.

    Live state this build cannot manage refuses first, with
    ``CODE_LIVE_READ_ONLY``. A restore hold on ``venue``, readable or not,
    refuses after the kill switch, with ``CODE_RESTORE_UNCONFIRMED``.
    """
    read_only = _read_only_refusal(home, venue=venue)
    if read_only is not None:
        return read_only
    if release_policy.paper_only_release_active():
        return _refusal(CODE_PAPER_ONLY_RELEASE, release_policy.paper_only_message())
    if kill_state(home).engaged:
        return _refusal(CODE_KILL_SWITCH, "kill switch engaged; live send refused")
    if restore_hold(home, venue) is not None:
        return _refusal(CODE_RESTORE_UNCONFIRMED, _RESTORE_UNCONFIRMED_MESSAGE)
    return _check_operator_authorization(home, venue=venue, pair=pair, env=env, now=now)


def restore_fence_engaged(state: KillState, *, entries_paused: bool, restore_released: bool = False) -> bool:
    """True when the kill switch and a live arm are behind the home-restore fence.

    A restore pauses every live arm's entries and engages the kill switch
    with a ``home restored`` reason (``storage.home_backup``). While the kill
    switch is engaged, either mark keeps the fence, so a later operator kill
    or a cleared entries pause does not lift it. Only releasing the
    restore's kill switch does.

    ``restore_released`` says that the arm's venue is held by its restore
    hold and that the restore's own kill switch was released since
    (:func:`_restore_kill_released`). The paused arm then waits on that hold
    (``run.restored_home``), and a later kill switch is a kill switch only,
    unless its reason is the restore's: that one always keeps the fence.
    """
    if not state.engaged:
        return False
    if (state.reason or "").startswith(RESTORE_FENCE_REASON_PREFIX):
        return True
    return entries_paused and not restore_released


def _restore_kill_released(home: Path, venue: str) -> bool:
    """True when ``venue``'s restore hold stands and the kill switch was released since the restore engaged it.

    The freeze record keeps the generation the restore's kill switch engaged
    at and that of the latest release (:func:`_advance`); generations only
    grow. False whenever that cannot be shown: no hold on the venue, a hold
    that cannot be read, or a freeze record that cannot be read or does not
    keep both generations (one written by a build that did not keep them, or
    one an older build restored from a backup this build made, which leaves
    both out).
    """
    hold = restore_hold(home, venue)
    if hold is None or hold.unreadable:
        return False
    history = _freeze_record(home)[1]
    restored, released = history.get("restored"), history.get("released")
    return restored is not None and released is not None and released > restored


def check_live_tick(
    home: Path,
    *,
    venue: str,
    pair: str,
    entries_paused: bool,
    env: Mapping[str, str] | None = None,
    now: int | None = None,
) -> LiveGateResult:
    """Authorize (or refuse) one live arm's tick.

    ``ok`` lets the tick run. With the kill switch released the code is
    ``ok`` and the tick may send anything :func:`check_live_send` allows.
    With it engaged the code is ``kill_switch_engaged``: the tick sends no
    new entry, while exits, stop repair, ``raise_stop`` and the reconcile of
    unresolved orders run, as on paper. The tick reads the kill switch again
    before each entry.

    The kill switch never stands in for the rest of the gate. The paper-only
    release, ``KRELLBOT_ENABLE_LIVE`` and the operator grant still refuse
    every send. The restore fence (:func:`restore_fence_engaged`) refuses
    with ``kill_switch_engaged``: it sends nothing. Once the restore's own
    kill switch has been released, a later one without the restore's reason
    is a kill switch only, as in a home never restored, unless the arm's
    entries are still paused and the release cannot be shown
    (:func:`_restore_kill_released`). A restore hold that stands still keeps
    the arm's exits and stops until the venue agrees with the restored
    records, and its entries until the person confirms (``run.restored_home``).

    Live state this build cannot manage refuses first, with
    ``CODE_LIVE_READ_ONLY``, before the caller touches any venue.
    """
    read_only = _read_only_refusal(home, venue=venue)
    if read_only is not None:
        return read_only
    if release_policy.paper_only_release_active():
        return _refusal(CODE_PAPER_ONLY_RELEASE, release_policy.paper_only_message())
    kill = kill_state(home)
    released = kill.engaged and entries_paused and _restore_kill_released(home, venue)
    if restore_fence_engaged(kill, entries_paused=entries_paused, restore_released=released):
        return _refusal(CODE_KILL_SWITCH, "restore fence engaged; live send refused")
    authorized = _check_operator_authorization(home, venue=venue, pair=pair, env=env, now=now)
    if not authorized.ok or not kill.engaged:
        return authorized
    return LiveGateResult(CODE_KILL_SWITCH, True, "kill switch engaged; no new entry, exits and stops run")


def check_web_live_arm(
    home: Path,
    *,
    venue: str,
    pair: str,
    env: Mapping[str, str] | None = None,
    now: int | None = None,
) -> LiveGateResult:
    """Authorize (or refuse) a web ``live.arm`` command.

    Same fence as :func:`check_live_send`: paper-only release, kill switch,
    the deny-only environment switch, and an active operator grant for the
    exact ``(venue, pair)``. When this returns ``ok``, the workstation path
    must not re-prompt ``Type LIVE to arm:`` on stdin —
    :func:`grant_authorization` already required typed ``LIVE``.
    """
    return check_live_send(home, venue=venue, pair=pair, env=env, now=now)


def web_arm_skips_stdin_confirmation(result: LiveGateResult) -> bool:
    """True when a successful web-arm gate check replaces stdin ``LIVE``."""
    return bool(result.ok)


def check_promotion(
    home: Path,
    *,
    venue: str,
    pair: str,
    revision_id: str,
    env: Mapping[str, str] | None = None,
    now: int | None = None,
) -> LiveGateResult:
    """Authorize (or refuse) promotion of a revision to live.

    Even when the underlying ``check_live_send`` would let a send through,
    promotion is owner-deferred in this build and always refuses with
    ``CODE_PROMOTION_DEFERRED``.
    """
    if type(revision_id) is not str or not revision_id:
        return _refusal(CODE_LIVE_NOT_AUTHORIZED, "revision_id is required")
    send_result = check_live_send(home, venue=venue, pair=pair, env=env, now=now)
    if not send_result.ok:
        return send_result
    return _refusal(CODE_PROMOTION_DEFERRED, "live promotion is owner-deferred in this build")


def live_status(
    home: Path,
    *,
    env: Mapping[str, str] | None = None,
    now: int | None = None,
) -> dict[str, object]:
    """Return a read-only snapshot of every gate input for the UI.

    ``downgrade_guard`` is present only while the home holds live state this
    build cannot manage (``storage.live_marker.Guard.to_dict``).
    """
    from krellbot.storage import live_marker

    grants = sorted(read_authorization(home, now=_resolve_now(now)))
    paper_only = release_policy.paper_only_release_active()
    guard = live_marker.guard(home)
    extra: dict[str, object] = {"downgrade_guard": guard.to_dict()} if guard.blocked else {}
    return {
        "schema_version": SCHEMA_VERSION,
        "live_enabled": not paper_only and not _environment_refuses_live(env),
        "release_policy": "paper_only" if paper_only else "live_allowed",
        "release_policy_code": CODE_PAPER_ONLY_RELEASE if paper_only else CODE_OK,
        "authorized": [{"venue": v, "pair": p} for v, p in grants],
        "kill_switch": kill_state(home).to_dict(),
        "promotion_available": False,
        "promotion_code": CODE_PROMOTION_DEFERRED,
        **extra,
    }
