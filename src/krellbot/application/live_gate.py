"""Operator-owned live authorization gate and kill switch.

This release (v0.9.6) is paper-only. ``check_live_send`` therefore refuses
before it reads any operator state: no environment variable, authorization
file, kill-switch release, or stored key can enable a live send. The
policy lives in :mod:`krellbot.release_policy` and is temporary; an
owner-approved code/release change is the only way to re-enable live.

When live is re-enabled, order paths require THREE things, all of them true:

1. ``KRELLBOT_ENABLE_LIVE`` is exactly the string ``"1"``.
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
switch and entries pause) still refuses every send.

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

import json
import os
import threading
import time
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from krellbot import release_policy
from krellbot.application.distribution_venues import QUALIFIED_LIVE_VENUES
from krellbot.config import home_file_lock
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

    def to_dict(self) -> dict[str, object]:
        return {
            "active": self.active,
            "expires_at": self.expires_at,
            "grants": [{"venue": v, "pair": p} for v, p in self.grants],
        }


# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------


def auth_path(home: Path) -> Path:
    """Path to the operator-owned authorization record."""
    return Path(home) / AUTH_FILE


def kill_path(home: Path) -> Path:
    """Path to the kill switch file."""
    return Path(home) / "run" / KILL_FILE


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


def _parse_authorization_payload(data: object, *, now: int) -> AuthorizationState | None:
    """Return an active authorization state, or ``None`` when inactive/invalid."""
    if type(data) is not dict:
        return None
    if data.get("schema_version") != "1":
        return None
    if data.get("granted_by") != "operator":
        return None
    expires_at = data.get("expires_at")
    if type(expires_at) is not int or expires_at <= now:
        return None
    grants_raw = data.get("grants")
    if type(grants_raw) is not list:
        return None
    result: list[tuple[str, str]] = []
    for entry in grants_raw:
        if type(entry) is not dict:
            continue
        venue = entry.get("venue")
        pair = entry.get("pair")
        if type(venue) is not str or not venue:
            continue
        if type(pair) is not str or not pair:
            continue
        result.append((venue, pair))
    if not result:
        return None
    return AuthorizationState(True, expires_at, tuple(result))


def read_authorization(home: Path, *, now: int) -> list[tuple[str, str]]:
    """Return the operator grants that are currently in force.

    Returns ``[]`` (never raises) when the file is missing, unreadable, not
    UTF-8, not JSON, or fails any of the schema checks below. The result
    list contains only entries whose ``venue`` and ``pair`` are both
    non-empty ``str`` instances (exact ``type(x) is str``).
    """
    state = authorization_state(home, now=now)
    return list(state.grants)


def authorization_state(home: Path, *, now: int) -> AuthorizationState:
    """Return the closed-shape authorization snapshot (never raises)."""
    path = auth_path(home)
    try:
        raw = path.read_bytes()
    except OSError:
        return AuthorizationState(False, None, ())
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return AuthorizationState(False, None, ())
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return AuthorizationState(False, None, ())
    parsed = _parse_authorization_payload(data, now=now)
    if parsed is None:
        return AuthorizationState(False, None, ())
    return parsed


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
    return venue.strip(), pair.strip()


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
    """Write a single-venue/pair operator authorization behind typed confirmation.

    While ``PAPER_ONLY_RELEASE`` is active the grant is refused and the file
    is left untouched. A successful grant replaces any previous record.
    """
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

    payload = {
        "schema_version": "1",
        "granted_by": "operator",
        "expires_at": clean_expires,
        "grants": [{"venue": clean_venue, "pair": clean_pair}],
    }
    path = auth_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(
        path,
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8"),
        mode=0o600,
    )
    return LiveGateResult(
        CODE_AUTHORIZED,
        True,
        f"live authorization granted for {clean_venue} {clean_pair}",
    )


def revoke_authorization(home: Path, *, now: int | None = None) -> LiveGateResult:
    """Remove the operator authorization record if present.

    While ``PAPER_ONLY_RELEASE`` is active revocation is refused so the
    Operations panel stays read-only for the paper-only release. ``now`` is
    accepted for call-site symmetry and unused.
    """
    del now
    if release_policy.paper_only_release_active():
        return _refusal(CODE_PAPER_ONLY_RELEASE, release_policy.paper_only_message())
    path = auth_path(home)
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    return LiveGateResult(CODE_REVOKED, True, "live authorization revoked")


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


def _generation(home: Path) -> FreezeState:
    try:
        record = json.loads(_generation_path(home).read_bytes())
        if (
            type(record) is dict
            and record.get("schema_version") == "1"
            and type(record.get("engaged")) is bool
            and type(record.get("generation")) is int
            and record["generation"] > 0
        ):
            return FreezeState(record["generation"], record["engaged"])
    except FileNotFoundError:
        return FreezeState(0, False)  # untouched or legacy home
    except (OSError, ValueError, RecursionError):
        pass
    return FreezeState(None, True)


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


def check_paper_loss(home: Path, *, update: dict | None = None) -> None:
    """Run after a paper observation or settlement, even if nobody tries to enter."""
    from krellbot.application import global_loss

    if update is None and not global_loss.enabled(home):
        return
    with _entry_lock(home) as acquired:
        if not acquired:
            if update is not None:
                raise EntryFrozen("freeze_lock_busy")
            return
        if update is not None:
            global_loss.save(home, update)
        if not freeze_state(home).engaged:
            _paper_loss_hold(home)


def _advance(home: Path, *, engaged: bool) -> None:
    current = _generation(home)
    if current.generation is None:
        raise EntryFrozen("freeze_generation_unavailable")
    payload = {"schema_version": "1", "generation": current.generation + 1, "engaged": engaged}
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
    """Write the kill switch file and return the new state."""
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


def _engage_locked(home: Path, clean_reason: str, clean_now: int) -> KillState:
    path = kill_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        {"engaged": True, "reason": clean_reason, "engaged_at": clean_now},
        sort_keys=True,
        separators=(",", ":"),
    )
    # A crash between writes must leave at least one engaged record.
    atomic_write(path, payload.encode("utf-8"), mode=0o600)
    _advance(home, engaged=True)
    return KillState(True, clean_reason, clean_now)


def release_kill(home: Path) -> KillState:
    """Remove the kill switch file if present and return the released state."""
    path = kill_path(home)
    with _freeze_lock(home):
        if freeze_state(home).engaged:
            path.parent.mkdir(parents=True, exist_ok=True)
            _advance(home, engaged=False)
            path.unlink(missing_ok=True)
    return KillState(False, None, None)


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


def _check_operator_authorization(
    home: Path,
    *,
    venue: str,
    pair: str,
    env: Mapping[str, str] | None,
    now: int | None,
) -> LiveGateResult:
    """``KRELLBOT_ENABLE_LIVE`` and an operator grant for the exact venue/pair."""
    if _resolve_env(env, "KRELLBOT_ENABLE_LIVE") != "1":
        return _refusal(CODE_LIVE_DISABLED, "KRELLBOT_ENABLE_LIVE is not '1'; live send refused")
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
    ``CODE_LIVE_READ_ONLY``.
    """
    read_only = _read_only_refusal(home, venue=venue)
    if read_only is not None:
        return read_only
    if release_policy.paper_only_release_active():
        return _refusal(CODE_PAPER_ONLY_RELEASE, release_policy.paper_only_message())
    if kill_state(home).engaged:
        return _refusal(CODE_KILL_SWITCH, "kill switch engaged; live send refused")
    return _check_operator_authorization(home, venue=venue, pair=pair, env=env, now=now)


def restore_fence_engaged(state: KillState, *, entries_paused: bool) -> bool:
    """True when the kill switch and a live arm are behind the home-restore fence.

    A restore pauses every live arm's entries and engages the kill switch
    with a ``home restored`` reason (``storage.home_backup``). While the kill
    switch is engaged, either mark keeps the fence, so a later operator kill
    or a cleared entries pause does not lift it. Only releasing the kill
    switch does.
    """
    if not state.engaged:
        return False
    return entries_paused or (state.reason or "").startswith(RESTORE_FENCE_REASON_PREFIX)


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
    with ``kill_switch_engaged``: it sends nothing.

    Live state this build cannot manage refuses first, with
    ``CODE_LIVE_READ_ONLY``, before the caller touches any venue.
    """
    read_only = _read_only_refusal(home, venue=venue)
    if read_only is not None:
        return read_only
    if release_policy.paper_only_release_active():
        return _refusal(CODE_PAPER_ONLY_RELEASE, release_policy.paper_only_message())
    kill = kill_state(home)
    if restore_fence_engaged(kill, entries_paused=entries_paused):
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
    ``KRELLBOT_ENABLE_LIVE == "1"``, and an active operator grant for the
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
        "live_enabled": (not paper_only) and _resolve_env(env, "KRELLBOT_ENABLE_LIVE") == "1",
        "release_policy": "paper_only" if paper_only else "live_allowed",
        "release_policy_code": CODE_PAPER_ONLY_RELEASE if paper_only else CODE_OK,
        "authorized": [{"venue": v, "pair": p} for v, p in grants],
        "kill_switch": kill_state(home).to_dict(),
        "promotion_available": False,
        "promotion_code": CODE_PROMOTION_DEFERRED,
        **extra,
    }
