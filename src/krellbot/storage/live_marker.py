"""The home's live-state marker: which build may manage the live state it holds.

In 1.0 a downgrade is blocked. A build that can manage live trading records,
in ``<home>/live-state-marker.json``, the oldest build that may manage the
live state the home holds, before that state exists:

* a live arm (``arm``), recorded before the arm is saved;
* an unresolved live intent in the outbox (``outbox_intent``), recorded
  before the intent is committed;
* an open live position (``position``) or a resting live stop (``stop``),
  recorded when a live tick sees one.

The file is small, readable JSON written atomically with sorted keys, so the
same state always writes the same bytes and a write that changes nothing is
skipped. ``oldest_build`` is the version of the newest build that recorded
live state here. It is never lowered while any venue holds live state, and
only a build that can manage the marker writes it. ``settle`` lists a venue's
reasons again from what that build can see, drops a venue that holds nothing,
and removes the file once no venue holds anything.

Every change holds the home's marker lock (:func:`locked`, on
``<home>/.live-state-marker.lock``), in this process and across processes,
so a change made between another writer's read and write is never lost. A
caller that decides what to record from other state (an arm it is about to
save, or what a disarm still sees on a venue) takes the lock first and holds
it across that decision. A writer that cannot take it within
``LOCK_TIMEOUT_S`` raises ``LiveMarkerError`` and records nothing.

A build cannot manage the marker when its ``__version__`` is older than
``oldest_build``, when its ``PAPER_ONLY_RELEASE`` is True, or when the file
cannot be read. That build is read-only for the marker's venues
(:func:`guard`): it never ticks, arms, reconciles, cancels, edits or
re-places a live order there, and never rewrites their records. Paper and
prediction runs carry on. A home without the file behaves as before. The
installers in ``scripts/installers`` read ``oldest_build`` and refuse to put
over the home a build that is older, or that answers ``krellbot
--live-capability`` with anything but ``live`` (:func:`release_capability`).

Versions compare as release numbers with an optional pre-release (``a``,
``b`` or ``rc``, in any of the usual spellings: ``1.0.0-rc.1`` equals
``1.0.0rc1``). Anything else does not parse, and an unparseable version
cannot manage the marker.
"""

from __future__ import annotations

import errno
import json
import os
import re
import threading
import time
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from krellbot import paths, release_policy
from krellbot.storage.database import StoreError

MARKER_FILENAME = "live-state-marker.json"
LOCK_FILENAME = ".live-state-marker.lock"
# How long a writer waits for another holder of the marker lock.
LOCK_TIMEOUT_S = 30.0
MARKER_KIND = "krellbot.live_state_marker"
SCHEMA_VERSION = 1

REASON_ARM = "arm"
REASON_POSITION = "position"
REASON_STOP = "stop"
REASON_OUTBOX_INTENT = "outbox_intent"
REASONS = (REASON_ARM, REASON_POSITION, REASON_STOP, REASON_OUTBOX_INTENT)

# The refusal code every read-only live path returns.
CODE_LIVE_READ_ONLY = "live_state_needs_newer_build"

_REASON_WORDS = {
    REASON_ARM: "a live arm",
    REASON_POSITION: "an open position",
    REASON_STOP: "a resting stop",
    REASON_OUTBOX_INTENT: "an unresolved order",
}
_NOTE = (
    "This home holds live trading state on these venues. Krellbot builds older than oldest_build, "
    "and paper-only builds, open them read-only and do not install over this home."
)

_VERSION_RE = re.compile(
    r"v?(?P<release>\d+(?:\.\d+)*)(?:[-_.]?(?P<pre>alpha|a|beta|b|preview|pre|rc|c)[-_.]?(?P<pre_n>\d*))?",
    re.IGNORECASE,
)
_PRE_RANK = {"a": 0, "alpha": 0, "b": 1, "beta": 1, "c": 2, "rc": 2, "pre": 2, "preview": 2}
_FINAL_RANK = 3
_VENUE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")


class LiveMarkerError(StoreError):
    """The marker could not be written, so no new live state may be recorded."""

    code = "live_marker_unwritable"


class LiveMarkerRefused(StoreError):
    """This build cannot manage the marker, so it records no live state."""

    code = CODE_LIVE_READ_ONLY


def marker_path(home: Path) -> Path:
    return Path(home) / MARKER_FILENAME


def lock_path(home: Path) -> Path:
    return Path(home) / LOCK_FILENAME


# Threads of this process wait here before the file lock; ``_HELD`` counts
# this thread's holds per home, so a holder may call the writers again.
_THREAD_LOCK = threading.RLock()
_HELD = threading.local()
_BUSY_ERRNOS = frozenset({errno.EACCES, errno.EAGAIN, errno.EWOULDBLOCK, errno.EDEADLK})


def _lock_file(path: Path, deadline: float) -> int:
    """Open ``path`` and take its exclusive lock by ``deadline``; return the descriptor."""
    try:
        fd = os.open(str(path), os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as exc:
        raise LiveMarkerError(f"live-state marker lock not opened: {type(exc).__name__}") from exc
    try:
        while True:
            try:
                if os.name == "nt":
                    import msvcrt

                    os.lseek(fd, 0, os.SEEK_SET)
                    msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return fd
            except OSError as exc:
                if exc.errno not in _BUSY_ERRNOS:
                    raise LiveMarkerError(f"live-state marker lock not taken: {type(exc).__name__}") from exc
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise LiveMarkerError("live-state marker lock held by another writer")
            time.sleep(min(0.02, remaining))
    except BaseException:
        os.close(fd)
        raise


def _unlock_file(fd: int) -> None:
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


@contextmanager
def locked(home: Path) -> Iterator[None]:
    """Hold the home's marker lock, so what is read under it still holds when it is written.

    Reentrant on one thread for one home. Another thread or process waits up
    to ``LOCK_TIMEOUT_S``, then gets ``LiveMarkerError``.
    """
    key = os.path.abspath(home)
    held: dict[str, int] = _HELD.__dict__.setdefault("homes", {})
    if held.get(key):
        held[key] += 1
        try:
            yield
        finally:
            held[key] -= 1
        return
    deadline = time.monotonic() + LOCK_TIMEOUT_S
    if not _THREAD_LOCK.acquire(timeout=LOCK_TIMEOUT_S):
        raise LiveMarkerError("live-state marker lock held by another writer")
    try:
        fd = _lock_file(lock_path(home), deadline)
        held[key] = 1
        try:
            yield
        finally:
            held.pop(key, None)
            _unlock_file(fd)
    finally:
        _THREAD_LOCK.release()


def version_key(text: object) -> tuple[tuple[int, ...], tuple[int, int]] | None:
    """A sortable key for ``text``, or None when it is not a version this module reads."""
    if not isinstance(text, str):
        return None
    match = _VERSION_RE.fullmatch(text.strip())
    if match is None:
        return None
    release = tuple(int(part) for part in match["release"].split("."))
    while len(release) > 1 and release[-1] == 0:
        release = release[:-1]
    pre = match["pre"]
    if pre is None:
        return release, (_FINAL_RANK, 0)
    return release, (_PRE_RANK[pre.lower()], int(match["pre_n"] or 0))


CAPABILITY_LIVE = "live"
CAPABILITY_PAPER_ONLY = "paper-only"


def release_capability() -> str:
    """``live`` when this build can manage live state, ``paper-only`` when its flag is True.

    The installers ask the archive's own executable (``krellbot
    --live-capability``), so the answer comes from the build being installed.
    """
    return CAPABILITY_PAPER_ONLY if release_policy.paper_only_release_active() else CAPABILITY_LIVE


def build_version() -> str:
    """This build's version, read at call time."""
    import krellbot

    return str(krellbot.__version__)


@dataclass(frozen=True)
class Marker:
    """The marker as stored: ``venues`` maps each venue to its sorted reasons."""

    oldest_build: str
    venues: Mapping[str, tuple[str, ...]]


@dataclass(frozen=True)
class Guard:
    """What this build may do with the live state the home's marker records.

    ``blocked`` is True when the marker records live state this build cannot
    manage. ``unreadable`` is True when the file exists but cannot be read; it
    is then blocked for every venue. A home without the file is not blocked.
    """

    blocked: bool
    unreadable: bool = False
    oldest_build: str | None = None
    venues: Mapping[str, tuple[str, ...]] | None = None
    build: str = ""
    paper_only: bool = False

    def covers(self, venue: object) -> bool:
        """True when ``venue`` is read-only here (every venue for an unreadable marker)."""
        if not self.blocked:
            return False
        return self.unreadable or (isinstance(venue, str) and venue in (self.venues or {}))

    def message(self, venue: str | None = None) -> str:
        """The plain words: which build to reinstall, and that the resting stop stays."""
        if not self.blocked:
            return ""
        if self.unreadable:
            return (
                f"This home's live-state marker ({MARKER_FILENAME}) cannot be read, so this build cannot tell "
                "which Krellbot build manages its live trading. Live trading stays read-only here: nothing is "
                "ticked, armed, reconciled, cancelled or re-placed on a live venue. Restore the file from a home "
                "backup. Any stop resting at your exchange stays there. Paper and prediction runs carry on."
            )
        held = dict(self.venues or {})
        names = [venue] if venue in held else sorted(held)
        where = _join(names) or "this venue"
        reasons = sorted({r for name in names for r in held.get(name, ())}, key=REASONS.index)
        what = f" ({_join([_REASON_WORDS[r] for r in reasons])})" if reasons else ""
        this_build = f"Krellbot {self.build}" + (", which is paper-only" if self.paper_only else "")
        return (
            f"Live trading on {where} is read-only in this build. This home holds live state there{what} that "
            f"only Krellbot {self.oldest_build} or later, with live trading on, can manage, and this build is "
            f"{this_build}. Reinstall Krellbot {self.oldest_build} or later to manage it. Until then nothing is "
            f"ticked, armed, reconciled, cancelled or re-placed on {where}, and any stop resting at {where} "
            "stays there. Paper and prediction runs carry on."
        )

    def to_dict(self) -> dict[str, object]:
        return {
            "code": CODE_LIVE_READ_ONLY,
            "oldest_build": self.oldest_build,
            "build": self.build,
            "venues": {name: list(reasons) for name, reasons in sorted((self.venues or {}).items())},
            "marker_unreadable": self.unreadable,
            "message": self.message(),
        }


def _join(words: list[str]) -> str:
    if len(words) <= 1:
        return "".join(words)
    return ", ".join(words[:-1]) + " and " + words[-1]


class _Unreadable:
    pass


_UNREADABLE = _Unreadable()


def _parse(raw: bytes) -> Marker | None:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if type(data) is not dict or data.get("kind") != MARKER_KIND or data.get("schema_version") != SCHEMA_VERSION:
        return None
    oldest = data.get("oldest_build")
    venues_raw = data.get("venues")
    if version_key(oldest) is None or type(venues_raw) is not dict:
        return None
    venues: dict[str, tuple[str, ...]] = {}
    for name, reasons in venues_raw.items():
        if not isinstance(name, str) or _VENUE_RE.fullmatch(name) is None or type(reasons) is not list:
            return None
        if not reasons or any(r not in REASONS for r in reasons):
            return None
        venues[name] = tuple(sorted(set(reasons), key=REASONS.index))
    return Marker(oldest_build=oldest, venues=venues)


def read_marker(home: Path) -> Marker | None | _Unreadable:
    """The stored marker, None without the file, or the unreadable sentinel."""
    path = marker_path(home)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError:
        return _UNREADABLE
    parsed = _parse(raw)
    return _UNREADABLE if parsed is None else parsed


def _can_manage(marker: Marker | None) -> bool:
    if release_policy.paper_only_release_active():
        return False
    mine = version_key(build_version())
    if mine is None:
        return False
    if marker is None:
        return True
    needed = version_key(marker.oldest_build)
    return needed is not None and mine >= needed


def guard(home: Path) -> Guard:
    """Read the marker and say whether this build is read-only for its venues."""
    marker = read_marker(home)
    build = build_version()
    paper_only = release_policy.paper_only_release_active()
    if marker is None:
        return Guard(blocked=False, build=build, paper_only=paper_only)
    if isinstance(marker, _Unreadable):
        return Guard(blocked=True, unreadable=True, build=build, paper_only=paper_only)
    blocked = bool(marker.venues) and not _can_manage(marker)
    return Guard(
        blocked=blocked,
        oldest_build=marker.oldest_build,
        venues=dict(marker.venues),
        build=build,
        paper_only=paper_only,
    )


def _render(oldest: str, venues: Mapping[str, Iterable[str]]) -> bytes:
    payload = {
        "kind": MARKER_KIND,
        "note": _NOTE,
        "oldest_build": oldest,
        "schema_version": SCHEMA_VERSION,
        "venues": {name: sorted(set(reasons), key=REASONS.index) for name, reasons in sorted(venues.items())},
    }
    return (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _managed(home: Path) -> Marker | None:
    marker = read_marker(home)
    if isinstance(marker, _Unreadable) or not _can_manage(marker):
        raise LiveMarkerRefused("this build cannot manage the home's live-state marker")
    return marker


def _oldest(marker: Marker | None) -> str:
    # A build that can manage the marker is never older than it, so this
    # only ever raises oldest_build (or keeps an equal spelling).
    mine = build_version()
    if marker is not None and version_key(marker.oldest_build) == version_key(mine):
        return marker.oldest_build
    return mine


def _write(home: Path, data: bytes) -> None:
    path = marker_path(home)
    try:
        if path.read_bytes() == data:
            return
    except OSError:
        pass
    try:
        paths.atomic_write(path, data)
    except OSError as exc:
        raise LiveMarkerError(f"live-state marker not written: {type(exc).__name__}") from exc


def raise_marker(home: Path, venue: str, reasons: Iterable[str]) -> None:
    """Record ``reasons`` for ``venue``. Raises ``LiveMarkerRefused`` or ``LiveMarkerError``.

    Only a build that can manage the marker records anything. Recording what
    is already recorded, by the same build, writes nothing.
    """
    wanted = set(reasons)
    if not wanted or any(r not in REASONS for r in wanted):
        raise ValueError(f"unknown live-state reasons: {sorted(wanted)}")
    if not isinstance(venue, str) or _VENUE_RE.fullmatch(venue) is None:
        raise ValueError("venue must be a venue name")
    _managed(home)  # a build that cannot manage the marker refuses before it touches the home
    with locked(home):
        marker = _managed(home)
        venues = {name: set(held) for name, held in (marker.venues.items() if marker else ())}
        venues.setdefault(venue, set()).update(wanted)
        _write(home, _render(_oldest(marker), venues))


def settle(home: Path, venue: str, reasons: Iterable[str]) -> None:
    """List ``venue``'s reasons again as ``reasons``: what a managing build sees there now.

    An empty set drops the venue; with no venue left the file is removed.
    ``oldest_build`` is never lowered while a venue remains. The caller
    holds :func:`locked` across what it observed, so no record made since is
    dropped.
    """
    observed = set(reasons)
    if any(r not in REASONS for r in observed):
        raise ValueError(f"unknown live-state reasons: {sorted(observed)}")
    _managed(home)
    with locked(home):
        _settle_locked(home, venue, observed)


def _settle_locked(home: Path, venue: str, observed: set[str]) -> None:
    marker = _managed(home)
    if marker is None and not observed:
        return
    venues = {name: set(held) for name, held in (marker.venues.items() if marker else ())}
    if observed:
        venues[venue] = observed
    else:
        venues.pop(venue, None)
    if venues:
        _write(home, _render(_oldest(marker), venues))
        return
    try:
        marker_path(home).unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        raise LiveMarkerError(f"live-state marker not removed: {type(exc).__name__}") from exc
