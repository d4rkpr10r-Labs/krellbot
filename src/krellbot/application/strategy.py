"""Strategy drafts (NS08a) — the application-service boundary for v1 strategy revision ids.

Drafts live under the explicit ``home``. They are NOT the armed-pack
config and they are NOT a file already deployed under ``packs/``.

A v1 revision has:

  * ``strategy_id`` — stable id from the pack (``pack["id"]``).
  * ``revision_id`` — sha256 of canonical supported v1 JSON (sorted
    keys, ``(",", ":")`` separators, UTF-8). Editor-only keys named
    ``editor`` are stripped before the hash and before the stored
    bytes.
  * ``parent_revision_id`` — ``None`` for the initial revision of a
    strategy, otherwise the revision id of the one this edit descended
    from.
  * ``state`` — one of ``draft``, ``validated``, ``deployed``,
    ``archived``. Legacy packs stay in ``draft`` even after validate
    runs, because they are not runnable.

The service stores each revision on disk under
``<home>/drafts/<strategy_id>/<revision_id>.json`` plus a sibling
``<home>/drafts/<strategy_id>/<revision_id>.meta.json`` holding the
metadata (state, parent, created_at, runnable).

Storage layout:

  * The drafts tree is created on demand with the same per-parent mode
    the rest of the home layout uses.
  * The store writes bytes atomically through ``krellbot.paths`` so a
    crash mid-write never leaves a half-written revision file behind.
  * An existing revision is not rewritten by a re-POST of the same
    canonical JSON: the service returns the existing record so the
    ``revision_id`` is stable across repeated writes of identical
    bytes.
  * A revision is read for use only while its file holds the bytes its
    id names (``checked_revision``, ADR 0719): one read, hashed, and the
    pack parsed from those bytes. A file changed or damaged since it was
    saved is refused as ``revision_changed``; one that cannot be read is
    ``revision_unreadable``, an ``OSError``. The store never rewrites a
    revision file it finds (ADR 1305). Once that file is moved out,
    saving exactly its rules again stores it as a new draft.
  * A checked read takes only an id of 64 lowercase hex digits, as the
    store names every revision: any other id is not found, and no file is
    read for it.

The service is the boundary. The versioned API route posts through
it; the paper command service consults it when ``paper.arm`` is
addressed by ``revision_id`` (without rewriting the draft file).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
import unicodedata
from collections.abc import Callable
from pathlib import Path

from krellbot import paths as kb_paths
from krellbot.domain.event_contract import strategy_owner
from krellbot.pack import lint as kb_pack_lint
from krellbot.pack import pack_format
from krellbot.pack.formats import EVENT_ARM_REFUSAL, JOINT_ARM_REFUSAL, PLAN_ARM_REFUSAL, UNKNOWN_REFUSAL
from krellbot.pack.spot_plan import recurring_plan

SCHEMA_VERSION = "1"

STATE_DRAFT = "draft"
STATE_VALIDATED = "validated"
STATE_DEPLOYED = "deployed"
STATE_ARCHIVED = "archived"

_RUNNABLE_STATES = frozenset({STATE_VALIDATED, STATE_DEPLOYED})

# Why an armed record names no saved revision (``running_revision_id`` is None).
NOT_A_SAVED_REVISION = "not a saved revision"

# The largest armed pack or stored revision ``running_revision_id`` reads.
# Neither the pack loader nor the draft routes cap a pack's size, so this is
# the bound the agent already reads an armed record's ``pack_path`` with
# (``krellbot.agent.core.MAX_PACK_BYTES``, 1 MiB; this module cannot import
# it, because the agent imports this one). A saved revision is a small JSON
# document (every bundled pack is under 1 KiB), so no real pack nears it.
MAX_REVISION_BYTES = 1024 * 1024

_HEX_SHA256 = re.compile(r"[0-9a-f]{64}")
# A saved time as ``_now_iso`` writes it: UTC, to the second.
_SAVED_AT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")

_IS_WINDOWS = sys.platform == "win32"


def _is_revision_id(revision_id: object) -> bool:
    """Whether ``revision_id`` is 64 lowercase hex digits, the only form of id the store names a revision by."""

    return isinstance(revision_id, str) and _HEX_SHA256.fullmatch(revision_id) is not None


def _read_regular_file(path: str | Path, max_bytes: int | None) -> bytes | None:
    """The bytes of ``path`` when it is a regular file of at most ``max_bytes``, else ``None``.

    Never waits on a named pipe, a device, a socket or a directory, and never
    reads one: the path is checked before it is opened, opened without
    blocking where the platform allows it, and checked again on the open
    descriptor, which is the one read. At most one byte more than
    ``max_bytes`` is ever read, and a file that turns out larger is ``None``.
    With ``max_bytes`` ``None`` the bound is the size the open descriptor
    reports: a file of any size is read whole, and one that grows while it
    is read is ``None``. Symlinks are followed. An ``OSError``, closing the
    file included, is ``None``; a path no file can have (an embedded NUL, an
    unencodable character) raises ``ValueError``.
    """

    whole = max_bytes is None
    if max_bytes is None:
        max_bytes = sys.maxsize
    try:
        info = os.stat(path)
        if not stat.S_ISREG(info.st_mode) or info.st_size > max_bytes:
            return None
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    except OSError:
        return None
    close_failed = False
    try:
        opened = os.fstat(fd)
        if not stat.S_ISREG(opened.st_mode) or opened.st_size > max_bytes:
            return None
        if whole:
            max_bytes = opened.st_size
        chunks: list[bytes] = []
        total = 0
        while total <= max_bytes:
            chunk = os.read(fd, min(64 * 1024, max_bytes + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
    except OSError:
        return None
    finally:
        try:
            os.close(fd)
        except OSError:
            # A file system can report an error on close (a network flush): like any other OSError.
            close_failed = True
    if close_failed or total > max_bytes:
        return None
    return b"".join(chunks)


def _as_runnable(value: object) -> bool:
    """Admit ``value`` as runnable only when it is the literal JSON
    boolean ``true``.

    Persisted metadata is untrusted at the read boundary: missing,
    ``null``, ``false``, strings (``"false"`` and ``"true"`` alike),
    numbers, arrays, and objects are all ``False``. The value is
    neither repaired nor trusted as a state label; honest ``false``
    keeps its exact prior refusal.
    """

    return value is True


def _canonical_bytes(pack: dict) -> bytes:
    """Render the canonical supported v1 JSON for ``pack``.

    ``editor`` keys are stripped because they are layout state, not
    pack semantics. The output is UTF-8 JSON with sorted keys and
    ``(",", ":")`` separators.
    """

    cleaned = {k: v for k, v in pack.items() if k != "editor"}
    return json.dumps(cleaned, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _revision_id(pack: dict) -> str:
    return hashlib.sha256(_canonical_bytes(pack)).hexdigest()


def _checked(path: Path, revision_id: str) -> tuple[bytes, dict]:
    """The bytes of a saved revision's file and the pack they hold, from one read, while they hash to ``revision_id``.

    The store writes each revision once, as :func:`_canonical_bytes`, under
    the sha256 of those bytes, so bytes that hash to the id are the bytes it
    saved. Bytes that do not hash to the id, or do not hold a JSON object,
    raise :class:`RevisionChanged`. The file is read whole however large it
    is, as the store always read a revision: only a regular file, read once
    by :func:`_read_regular_file` up to the size its open file reports. A
    file that cannot be read so (not a regular file, locked, no permission,
    gone, or grown while it was read) raises :class:`RevisionUnreadable`, an
    ``OSError`` as an unreadable file always was here: nothing says it
    changed.
    """

    if not _is_revision_id(revision_id):
        # The store names every revision by its digest: any other id names none, and its path is not read.
        raise RevisionNotFound(revision_id)
    raw = _read_regular_file(path, None)
    if raw is None:
        raise RevisionUnreadable(revision_id)
    if hashlib.sha256(raw).hexdigest() != revision_id:
        raise RevisionChanged(revision_id)
    try:
        pack = json.loads(raw)
    except (ValueError, RecursionError):
        raise RevisionChanged(revision_id) from None
    if not isinstance(pack, dict):
        raise RevisionChanged(revision_id)
    return raw, pack


def _now_iso(clock: Callable[[], float] | None = None) -> str:
    from datetime import datetime, timezone

    if clock is None:
        now = datetime.now(timezone.utc)
    else:
        now = datetime.fromtimestamp(float(clock()), tz=timezone.utc)
    return now.replace(microsecond=0).isoformat().replace("+00:00", "Z")


class RevisionNotFound(FileNotFoundError):
    """The revision id is not in the draft store."""


REVISION_CHANGED = "revision_changed"
REVISION_UNREADABLE = "revision_unreadable"
# A paper run reads its strategy file again on each check, at most MAX_REVISION_BYTES of it, so a paper start
# refuses a larger file (``run.arm_pack``, ADR 0625); the routes that start or apply a saved revision say so first.
REVISION_TOO_LARGE_FOR_PAPER = "revision_too_large_for_paper"
REVISION_TOO_LARGE_FOR_PAPER_MESSAGE = (
    f"This saved revision's file is larger than {MAX_REVISION_BYTES // (1024 * 1024)} MiB, the most a paper run "
    "reads on each check, so it can't run on paper. You can still open, validate and research it. To run it on "
    "paper, save a smaller version of the strategy as a new revision and use that."
)


def revision_changed_message(revision_id: str) -> str:
    """Why a revision whose file no longer holds the bytes its id names is refused, and how to save it again.

    The store never rewrites a revision file it finds (ADR 1305), so the way
    back is the joint save's: with the file moved out, a save of exactly its
    rules stores it as a new draft (``create``, or ``edit`` from it).
    """

    return (
        "This saved revision's file has changed since it was saved, so Krellbot won't use it. "
        f"Move {revision_id}.json out of the drafts folder in the Krellbot home (keep it if you want to look at "
        "it), then save it again as a new draft."
    )


def revision_unreadable_message(revision_id: str) -> str:
    """Why a revision whose file is there but cannot be read is refused."""

    return (
        "Krellbot couldn't read this saved revision's file, so it wasn't used. The file may be open in another "
        f"program, or it may not be a normal file. Check {revision_id}.json in the drafts folder in the Krellbot "
        "home, then try again."
    )


class RevisionChanged(RevisionNotFound):
    """The revision's file is not the bytes its id names: changed or damaged since it was saved.

    A :class:`RevisionNotFound`, so every caller that refuses a missing
    revision refuses this one too.
    """

    @property
    def message(self) -> str:
        return revision_changed_message(self.args[0])


class RevisionUnreadable(OSError):
    """The revision's file is there but cannot be read whole as a regular file (:func:`_checked`)."""

    @property
    def message(self) -> str:
        return revision_unreadable_message(self.args[0])


class DraftNotRunnable(ValueError):
    """The revision exists but cannot be armed (state != validated)."""

    def __init__(self, revision_id: str, *, reason: str) -> None:
        super().__init__(f"draft {revision_id} is not runnable: {reason}")
        self.revision_id = revision_id
        self.reason = reason


class StrategyIdMismatch(ValueError):
    """The pack's strategy ``id`` differs from the parent revision's strategy.

    The PUT edit route catches this before the generic ``ValueError``
    branch and maps it to HTTP 409 ``strategy_id_mismatch``. Catching
    it specifically preserves the generic ``ValueError`` → 400 mapping
    for the rest of the put-edit errors (empty id, etc.).
    """

    def __init__(self, parent_revision_id: str, parent_strategy_id: str, pack_strategy_id: str) -> None:
        super().__init__(
            f"pack id {pack_strategy_id!r} does not match parent strategy {parent_strategy_id!r}",
        )
        self.parent_revision_id = parent_revision_id
        self.parent_strategy_id = parent_strategy_id
        self.pack_strategy_id = pack_strategy_id


# ``pack/schema.json`` ``id`` is ``^[a-z0-9][a-z0-9-]{0,31}$``.
MAX_STRATEGY_ID_LEN = 32
FALLBACK_STRATEGY_ID = "strategy"


def slug_strategy_id(label: object) -> str:
    """A pack id made from ``label``: ``a-z``, ``0-9`` and single dashes, at most 32 characters.

    Accents fold to plain letters, every other run of characters becomes one
    dash, and the result starts and ends with a letter or digit. A label with
    no letters or digits gives ``strategy``.
    """

    text = label if isinstance(label, str) else ""
    folded = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", folded).strip("-")
    return slug[:MAX_STRATEGY_ID_LEN].rstrip("-") or FALLBACK_STRATEGY_ID


_ORIGIN_RE = re.compile(r"^mcp:[a-z0-9._-]{1,40}$")


def _check_origin(origin: object) -> None:
    """Origin is draft metadata only; reject anything that is not a known label."""

    if origin in ("workstation", "krell"):
        return
    if isinstance(origin, str) and _ORIGIN_RE.fullmatch(origin):
        return
    raise ValueError("origin must be 'workstation', 'krell' or 'mcp:<client>'")


def _meta_origin(meta: dict) -> str:
    """Read origin from untrusted meta; anything unrecognised reads as workstation."""

    origin = meta.get("origin")
    try:
        _check_origin(origin)
    except ValueError:
        return "workstation"
    return str(origin)


class StrategyDraftService:
    """Application-layer boundary for strategy drafts."""

    def __init__(self, home: Path, *, clock: Callable[[], float] | None = None) -> None:
        self._home = Path(home)
        self._clock = clock

    @property
    def home(self) -> Path:
        return self._home

    # ---- layout --------------------------------------------------------

    def _drafts_root(self) -> Path:
        return self._home / "drafts"

    def _strategy_dir(self, strategy_id: str) -> Path:
        return self._drafts_root() / strategy_id

    def _ensure_strategy_dir(self, strategy_id: str) -> Path:
        path = self._strategy_dir(strategy_id)
        path.mkdir(parents=True, exist_ok=True)
        if not _IS_WINDOWS:
            os.chmod(path, 0o700)
        return path

    def revision_path(self, revision_id: str) -> Path:
        """Return the on-disk path of the stored revision JSON.

        The store does not keep a separate (strategy_id, revision_id)
        index: it walks the per-strategy directories. With per-strategy
        cardinality bounded by editing reality, the walk is cheap and
        avoids a stale-index bug.
        """

        drafts = self._drafts_root()
        if not drafts.exists():
            raise RevisionNotFound(revision_id)
        for strategy_dir in drafts.iterdir():
            if not strategy_dir.is_dir():
                continue
            candidate = strategy_dir / f"{revision_id}.json"
            if candidate.exists():
                return candidate
        raise RevisionNotFound(revision_id)

    def _strategy_for_revision(self, revision_id: str) -> str | None:
        drafts = self._drafts_root()
        if not drafts.exists():
            return None
        for strategy_dir in drafts.iterdir():
            if not strategy_dir.is_dir():
                continue
            if (strategy_dir / f"{revision_id}.json").exists():
                return strategy_dir.name
            if (strategy_dir / f"{revision_id}.meta.json").exists():
                return strategy_dir.name
        return None

    def _meta_path(self, strategy_id: str, revision_id: str) -> Path:
        return self._strategy_dir(strategy_id) / f"{revision_id}.meta.json"

    def _rev_path(self, strategy_id: str, revision_id: str) -> Path:
        return self._strategy_dir(strategy_id) / f"{revision_id}.json"

    def _write_meta(self, strategy_id: str, revision_id: str, meta: dict) -> None:
        path = self._meta_path(strategy_id, revision_id)
        kb_paths.atomic_write(path, (json.dumps(meta, sort_keys=True) + "\n").encode("utf-8"))

    def _write_rev(self, strategy_id: str, revision_id: str, canonical: bytes) -> None:
        path = self._rev_path(strategy_id, revision_id)
        kb_paths.atomic_write(path, canonical)

    def _read_meta(self, strategy_id: str, revision_id: str) -> dict:
        return json.loads(self._meta_path(strategy_id, revision_id).read_text(encoding="utf-8"))

    def _read_pack(self, strategy_id: str, revision_id: str) -> dict:
        return json.loads(self._rev_path(strategy_id, revision_id).read_text(encoding="utf-8"))

    def _checked_pack(self, strategy_id: str, revision_id: str) -> dict:
        return _checked(self._rev_path(strategy_id, revision_id), revision_id)[1]

    # ---- create --------------------------------------------------------

    def create(self, pack: dict, *, origin: str = "workstation") -> dict:
        """Store an initial draft for the pack's strategy id.

        Returns a summary dict with ``schema_version``, ``strategy_id``,
        ``revision_id``, ``parent_revision_id``, ``state``,
        ``runnable``, ``created_at``, ``errors``, ``outcome``, and
        ``pack``. ``outcome`` is the literal ``"created"`` for a fresh
        write and ``"existing"`` for a repeated POST of identical
        canonical bytes. If that revision's file changed since it was
        saved, it is refused as :class:`RevisionChanged` and nothing is
        written; once the file is moved out, the same bytes are stored
        again as a new draft.
        """

        _check_origin(origin)
        strategy_id = str(pack.get("id") or "")
        if not strategy_id:
            raise ValueError("pack must have a non-empty id")
        if pack_format(pack) in ("event_contract", "joint"):
            try:
                strategy_owner(pack.get("id"))
            except ValueError:
                raise ValueError("invalid prediction pack id") from None
        rev_id = _revision_id(pack)
        self._ensure_strategy_dir(strategy_id)

        canonical = _canonical_bytes(pack)

        # Same canonical JSON → same revision id; return the existing
        # record so repeated POSTs are idempotent and the on-disk file
        # is not rewritten.
        if self._rev_path(strategy_id, rev_id).exists():
            summary = self._summary(strategy_id, rev_id)
            summary["outcome"] = "existing"
            return summary

        self._write_rev(strategy_id, rev_id, canonical)
        meta = {
            "schema_version": SCHEMA_VERSION,
            "pack_format": pack_format(pack),
            "strategy_id": strategy_id,
            "revision_id": rev_id,
            "parent_revision_id": None,
            "state": STATE_DRAFT,
            "runnable": False,
            "created_at": _now_iso(self._clock),
            "errors": [],
            "origin": origin,
        }
        self._write_meta(strategy_id, rev_id, meta)
        summary = self._summary(strategy_id, rev_id)
        summary["outcome"] = "created"
        return summary

    # ---- edit ----------------------------------------------------------

    def edit(self, parent_revision_id: str, pack: dict, *, origin: str = "workstation") -> dict:
        """Create a new draft revision descending from ``parent_revision_id``.

        Returns the stored summary plus an ``outcome`` literal:

          * ``"unchanged"`` — canonical bytes equal the parent's, so they
            hash to the parent's id. Nothing on disk changes; the
            returned ``revision_id`` is the parent's.
          * ``"existing"`` — canonical bytes equal a *different*
            revision already on disk. That revision is returned as
            stored; its meta (including ``parent_revision_id`` and
            ``state``) is not rewritten.
          * ``"created"`` — a new revision was written. Its meta
            ``parent_revision_id`` is the requested parent.

        The parent's file is not read to decide: the same bytes are the
        same id. So other rules save as a new revision even when the
        parent's file has changed since it was saved. An unchanged or
        existing revision whose file changed is refused as
        :class:`RevisionChanged`, and nothing is written. When no file
        holds the parent and ``pack`` is exactly its rules, nothing is
        found to rewrite: they are stored again as :meth:`create` stores
        them, as a new draft.
        """

        _check_origin(origin)
        if not self.exists(parent_revision_id):
            if isinstance(pack, dict) and _revision_id(pack) == parent_revision_id:
                # Its file was moved out, as a refusal of a changed file says: a save of its own rules writes it.
                return self.create(pack, origin=origin)
            raise RevisionNotFound(parent_revision_id)
        strategy_id = self._strategy_for_revision(parent_revision_id)
        assert strategy_id is not None
        pack_strategy_id = str(pack.get("id") or "")
        if not pack_strategy_id:
            raise ValueError("pack must have a non-empty id")
        if pack_strategy_id != strategy_id:
            raise StrategyIdMismatch(parent_revision_id, strategy_id, pack_strategy_id)

        rev_id = _revision_id(pack)
        self._ensure_strategy_dir(strategy_id)
        canonical = _canonical_bytes(pack)

        # Branch 1 — unchanged save. Canonical bytes equal the parent's,
        # so their id is the parent's. The on-disk meta + rev files for
        # the parent must be byte-identical before and after; nothing is
        # written.
        if rev_id == parent_revision_id:
            summary = self._summary(strategy_id, parent_revision_id)
            summary["outcome"] = "unchanged"
            return summary

        rev_path = self._rev_path(strategy_id, rev_id)
        if rev_path.exists():
            # Branch 2 — existing. The canonical bytes already live on
            # disk under a different revision id. Return it as stored;
            # do NOT rewrite its meta (the immutable ``parent_revision_id``
            # and the validated ``state`` must be preserved).
            summary = self._summary(strategy_id, rev_id)
            summary["outcome"] = "existing"
            return summary

        # Branch 3 — created. New revision file. Meta parent_revision_id
        # is the requested parent.
        self._write_rev(strategy_id, rev_id, canonical)
        meta = {
            "schema_version": SCHEMA_VERSION,
            "pack_format": pack_format(pack),
            "strategy_id": pack_strategy_id,
            "revision_id": rev_id,
            "parent_revision_id": parent_revision_id,
            "state": STATE_DRAFT,
            "runnable": False,
            "created_at": _now_iso(self._clock),
            "errors": [],
            "origin": origin,
        }
        self._write_meta(strategy_id, rev_id, meta)
        summary = self._summary(strategy_id, rev_id)
        summary["outcome"] = "created"
        return summary

    # ---- validate ------------------------------------------------------

    def validate(self, revision_id: str) -> dict:
        """Run ``krellbot.pack.lint.check`` against this revision's pack.

        A clean spot pack becomes ``state == validated``,
        ``runnable is True``. Errors carry the lint-provided field
        path. Prediction packs can validate but cannot arm here. A legacy pack stays at ``state == draft`` and
        ``runnable is False`` — it can be stored but never armed.
        """

        if not self.exists(revision_id):
            raise RevisionNotFound(revision_id)
        strategy_id = self._strategy_for_revision(revision_id)
        assert strategy_id is not None

        # Only bytes that still hash to the id are checked and approved.
        pack = self._checked_pack(strategy_id, revision_id)
        kind = pack_format(pack)
        errors = kb_pack_lint.check_document(pack)
        state = (
            STATE_VALIDATED if not errors and kind in ("spot", "spot_plan", "event_contract", "joint") else STATE_DRAFT
        )
        runnable = (kind == "spot" or recurring_plan(pack)) and state == STATE_VALIDATED

        meta = self._read_meta(strategy_id, revision_id)
        meta["pack_format"] = kind
        meta["state"] = state
        meta["runnable"] = runnable
        meta["errors"] = errors
        self._write_meta(strategy_id, revision_id, meta)
        return self._summary(strategy_id, revision_id)

    # ---- mark-deployed -------------------------------------------------

    def mark_deployed(self, revision_id: str) -> None:
        """Flip this revision's state to ``deployed``.

        Called by the paper service after a validated draft is armed.
        ``deployed`` revisions can still be ``edited`` into new
        drafts; the editor never mutates the deployed bytes.
        """

        if not self.exists(revision_id):
            raise RevisionNotFound(revision_id)
        strategy_id = self._strategy_for_revision(revision_id)
        assert strategy_id is not None
        meta = self._read_meta(strategy_id, revision_id)
        pack = self._checked_pack(strategy_id, revision_id)
        kind = pack_format(pack)
        if kind == "joint":
            raise DraftNotRunnable(revision_id, reason=JOINT_ARM_REFUSAL)
        if kind == "spot_plan" and not recurring_plan(pack):
            raise DraftNotRunnable(revision_id, reason=PLAN_ARM_REFUSAL)
        if kind not in {"spot", "spot_plan"}:
            raise DraftNotRunnable(
                revision_id, reason=EVENT_ARM_REFUSAL if kind == "event_contract" else UNKNOWN_REFUSAL
            )
        if meta.get("state") not in (STATE_VALIDATED, STATE_DEPLOYED):
            raise DraftNotRunnable(revision_id, reason="state is not validated or deployed")
        meta["state"] = STATE_DEPLOYED
        meta["runnable"] = True
        self._write_meta(strategy_id, revision_id, meta)

    # ---- accessors -----------------------------------------------------

    def exists(self, revision_id: str) -> bool:
        if not self._drafts_root().exists():
            return False
        try:
            self.revision_path(revision_id)
        except RevisionNotFound:
            return False
        return True

    def get(self, revision_id: str, *, checked: bool = False) -> dict | None:
        """Return ``{meta, pack}`` for ``revision_id`` or ``None``.

        With ``checked`` the pack comes from one read of the revision's file
        checked against its id (:func:`_checked`), and a file that changed
        since it was saved raises :class:`RevisionChanged`: what shows a
        revision reads it so. Without it the file is read as it is, as
        before, for callers that check its digest themselves (grid, basket
        and margin plans, joint replays) or read only its metadata.
        """

        if checked and not _is_revision_id(revision_id):
            return None  # names no revision the store saved: no path is built from it
        if not self.exists(revision_id):
            return None
        strategy_id = self._strategy_for_revision(revision_id)
        assert strategy_id is not None
        if checked:
            return self._summary(strategy_id, revision_id)
        meta = self._read_meta(strategy_id, revision_id)
        return _summary_of(strategy_id, revision_id, meta, self._read_pack(strategy_id, revision_id))

    def strategy_id_of(self, revision_id: str) -> str | None:
        """The strategy id that stores ``revision_id``, or ``None`` when it is not stored."""

        return self._strategy_for_revision(revision_id)

    def claim_strategy_id(self, pack: dict) -> str:
        """The strategy id for ``pack``, which has none, made from its label.

        Candidates are :func:`slug_strategy_id` of the label, then ``-2``,
        ``-3``, ... (the base trimmed to stay within
        :data:`MAX_STRATEGY_ID_LEN`). The first candidate whose strategy
        already holds this exact pack is returned, so sending the same pack
        again finds its revision instead of a new strategy. Otherwise the
        first candidate whose directory this call creates is claimed: the
        directory is made with ``exist_ok=False``, so two writers never get the
        same new id.
        """

        base = slug_strategy_id(pack.get("label"))
        n = 1
        while True:
            suffix = "" if n == 1 else f"-{n}"
            candidate = base[: MAX_STRATEGY_ID_LEN - len(suffix)].rstrip("-") + suffix
            n += 1
            if self._rev_path(candidate, _revision_id({**pack, "id": candidate})).exists():
                return candidate
            try:
                self._claim_strategy_dir(candidate)
            except FileExistsError:
                continue
            return candidate

    def _claim_strategy_dir(self, strategy_id: str) -> None:
        """Create the strategy directory; ``FileExistsError`` when anything is already there."""

        path = self._strategy_dir(strategy_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.mkdir(mode=0o700, exist_ok=False)
        if not _IS_WINDOWS:
            os.chmod(path, 0o700)

    def is_runnable(self, revision_id: str) -> bool:
        """True iff the revision can be armed."""

        snap = self.get(revision_id)
        if snap is None:
            return False
        return snap.get("runnable") is True

    def canonical_bytes(self, revision_id: str) -> bytes:
        """Return the on-disk canonical bytes of ``revision_id``, as stored and unchecked.

        A strategy export reads them so, and refuses bytes that no longer hash
        to their id after its own checks. Anything that shows, runs or arms a
        revision reads it with :meth:`checked_revision` instead.
        """

        return self.revision_path(revision_id).read_bytes()

    def checked_revision(self, revision_id: str) -> tuple[Path, bytes, dict]:
        """``(path, raw, pack)`` of a saved revision, from one read of its file checked against its id.

        This is the read that everything showing, researching or arming a
        saved revision uses: ``get(..., checked=True)``, the summaries
        ``create``, ``edit`` and ``validate`` return, ``pack_for_arm``,
        ``mark_deployed`` and the editor's layout save make the same check
        (:func:`_checked`). ``raw`` hashes to
        ``revision_id`` and ``pack`` is parsed from those same bytes, so a file
        replaced after the check never reaches the caller: a caller uses what
        this returned, or reads again through it. Raises
        :class:`RevisionNotFound` when the store holds no file for the id,
        :class:`RevisionChanged` when the file is not the bytes the id names
        and :class:`RevisionUnreadable` when it cannot be read (see
        :func:`_checked`). The metadata beside it is not sealed and is not
        read here.
        """

        if not _is_revision_id(revision_id):
            raise RevisionNotFound(revision_id)  # names no revision the store saved: no path is built from it
        path = self.revision_path(revision_id)
        raw, pack = _checked(path, revision_id)
        return path, raw, pack

    def saved_revision(self, revision_id: str) -> tuple[dict, str | None] | None:
        """The pack ``revision_id`` stores and when it was saved, while its stored bytes still hash to that id.

        Read as :meth:`running_revision_id` reads a revision: only a regular
        file of at most :data:`MAX_REVISION_BYTES`, never a named pipe, a
        device or a directory, and never a larger file whole. A revision that
        is not stored, a file changed since it was saved and bytes that are
        not a JSON object are ``None``; an id that is not a lowercase sha256
        is never looked up. The saved time is its meta's ``created_at``, as
        ``_now_iso`` wrote it, read the same way; nothing seals the meta, so
        it is ``None`` when the meta is gone, damaged or holds anything else.
        Reads only. The reads block on the disk, so an ``async`` caller runs
        this off its event loop.
        """

        if not isinstance(revision_id, str) or _HEX_SHA256.fullmatch(revision_id) is None:
            return None
        try:
            path = self.revision_path(revision_id)
            stored = _read_regular_file(path, MAX_REVISION_BYTES)
        except OSError:
            # RevisionNotFound is a FileNotFoundError; a draft store that cannot be listed is an OSError.
            return None
        if stored is None or hashlib.sha256(stored).hexdigest() != revision_id:
            return None
        try:
            pack = json.loads(stored)
        except (ValueError, RecursionError):
            return None
        if not isinstance(pack, dict):
            return None
        raw = _read_regular_file(path.with_name(f"{revision_id}.meta.json"), MAX_REVISION_BYTES)
        try:
            meta = json.loads(raw) if raw is not None else None
        except (ValueError, RecursionError):
            meta = None
        created = meta.get("created_at") if isinstance(meta, dict) else None
        return pack, created if isinstance(created, str) and _SAVED_AT.fullmatch(created) else None

    def running_revision_id(self, pack_path: str | Path, pack_sha256: object) -> str | None:
        """The saved revision an armed record runs, by exact content, or ``None``.

        ``pack_path`` and ``pack_sha256`` are the armed record's. A revision's
        id is the sha256 of its stored bytes, and the armed record keeps the
        sha256 of the file it armed, so they are equal only when the run armed
        exactly that revision's bytes, however it was armed. The tick reads
        ``pack_path`` again each time without checking that digest, so the
        file there must still hash to it too. Any other pack (a different
        file armed by path, an armed file that is missing, unreadable or
        changed since, or a draft store that cannot be read) is ``None``:
        :data:`NOT_A_SAVED_REVISION`. So is either file when it is not a
        regular file of at most :data:`MAX_REVISION_BYTES`: a named pipe, a
        device or a directory is never read or waited on, and a larger file is
        never read whole or hashed. ``pack_path`` is read as ``Path(pack_path)``,
        as the tick and the agent read it, so a trailing ``/`` or ``/.`` names
        the same file. A hash that is not a lowercase sha256 is never looked
        up, and neither file is read. A path no file can have raises
        ``ValueError``. Reads only; nothing is created or rewritten. The reads
        block on the disk, so an ``async`` caller runs this off its event loop.
        """

        if not isinstance(pack_sha256, str) or _HEX_SHA256.fullmatch(pack_sha256) is None:
            return None
        armed_now = _read_regular_file(Path(pack_path), MAX_REVISION_BYTES)
        if armed_now is None or hashlib.sha256(armed_now).hexdigest() != pack_sha256:
            return None
        try:
            stored_path = self.revision_path(pack_sha256)
        except OSError:
            # RevisionNotFound is a FileNotFoundError; a draft store that cannot be listed is an OSError.
            return None
        stored = _read_regular_file(stored_path, MAX_REVISION_BYTES)
        if stored is None or hashlib.sha256(stored).hexdigest() != pack_sha256:
            return None
        return pack_sha256

    def list_owned_summaries(self) -> list[dict]:
        """Return one read-only summary per owned revision, newest first.

        The owned set is exactly what the drafts tree holds: every
        ``<home>/drafts/<strategy_id>/<revision_id>.json`` with a
        readable sibling meta file. Imported packs that never became an
        owned revision live elsewhere (``<home>/packs``) and never
        appear here.

        A revision whose bytes or meta fail to JSON-parse — or whose
        meta is not a mapping — is skipped, not fatal: the caller gets
        the healthy rows and nothing on disk is rewritten. Rows carry
        the canonical pack's ``id``/``label``/``pair``/``timeframe``
        (``pair`` from the first market) next to the meta fields and
        sort by ``created_at`` descending, revision id ascending as the
        deterministic tiebreak.

        Rows are not checked against their ids, so a list never hashes every
        revision; a row whose file changed since it was saved is refused when
        it is opened, researched, exported or armed (:meth:`checked_revision`).
        """

        drafts = self._drafts_root()
        rows: list[dict] = []
        if not drafts.exists():
            return rows
        for strategy_dir in sorted(drafts.iterdir()):
            if not strategy_dir.is_dir():
                continue
            strategy_id = strategy_dir.name
            for rev_path in sorted(strategy_dir.glob("*.json")):
                if rev_path.name.endswith(".meta.json"):
                    continue
                revision_id = rev_path.stem
                meta_path = self._meta_path(strategy_id, revision_id)
                try:
                    meta = json.loads(meta_path.read_text(encoding="utf-8"))
                    pack = json.loads(rev_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    continue
                if not isinstance(meta, dict) or not isinstance(pack, dict):
                    continue
                kind = pack_format(pack)
                markets = pack.get("markets")
                pair = ""
                if (
                    isinstance(markets, list)
                    and markets
                    and isinstance(markets[0], dict)
                    and isinstance(markets[0].get("pair"), str)
                ):
                    pair = markets[0]["pair"]
                rows.append(
                    {
                        "schema_version": SCHEMA_VERSION,
                        "strategy_id": str(meta.get("strategy_id", strategy_id)),
                        "revision_id": revision_id,
                        "parent_revision_id": meta.get("parent_revision_id"),
                        "state": str(meta.get("state", STATE_DRAFT)),
                        "pack_format": kind,
                        "runnable": (kind == "spot" or recurring_plan(pack)) and _as_runnable(meta.get("runnable")),
                        "created_at": str(meta.get("created_at", "")),
                        "origin": _meta_origin(meta),
                        "id": pack.get("id") if isinstance(pack.get("id"), str) else "",
                        "label": (pack.get("label") if isinstance(pack.get("label"), str) else ""),
                        "pair": pair,
                        "markets": [
                            {"venue": market["venue"], "pair": market["pair"]}
                            for market in markets
                            if isinstance(market, dict)
                            and isinstance(market.get("venue"), str)
                            and isinstance(market.get("pair"), str)
                        ]
                        if isinstance(markets, list)
                        else [],
                        "timeframe": (pack.get("timeframe") if isinstance(pack.get("timeframe"), str) else ""),
                    }
                )
        # Stable two-pass sort: revision id ascending first, then
        # created_at descending on top of it so equal timestamps keep
        # the deterministic revision-id order. An empty created_at is
        # the smallest key under ``reverse`` and sorts last.
        rows.sort(key=lambda row: row["revision_id"])
        rows.sort(key=lambda row: row["created_at"], reverse=True)
        return rows

    def pack_for_arm(self, revision_id: str) -> tuple[Path, dict]:
        """Return ``(path, pack)`` for arming ``revision_id``: its draft file, and the pack read from it.

        Raises ``DraftNotRunnable`` if the revision is not validated or its
        format cannot arm, and :class:`RevisionChanged` if its file is not
        the bytes the id names. Only ``pack`` is checked, from one read
        (:func:`_checked`): ``path`` read again can hold other bytes by then.
        A caller that arms from it checks the bytes it reads against the id
        (Apply revision, Krell, TradingView) or arms a copy of the bytes
        :meth:`checked_revision` returned (the web paper start). The live
        start still reads the file again unchecked (``PARKING.md``). An id
        that is not a digest names no revision this store saved, so there is
        nothing to check it against: it is read unchecked, as before.
        """

        snap = self.get(revision_id, checked=_is_revision_id(revision_id))
        if snap is None:
            raise RevisionNotFound(revision_id)
        if snap["pack_format"] == "joint":
            raise DraftNotRunnable(revision_id, reason=JOINT_ARM_REFUSAL)
        if snap["pack_format"] == "spot_plan" and not recurring_plan(snap["pack"]):
            raise DraftNotRunnable(revision_id, reason=PLAN_ARM_REFUSAL)
        if snap["pack_format"] == "event_contract":
            raise DraftNotRunnable(revision_id, reason=EVENT_ARM_REFUSAL)
        if snap.get("runnable") is not True:
            raise DraftNotRunnable(revision_id, reason="state is not validated")
        return self.revision_path(revision_id), snap["pack"]

    def too_large_for_paper(self, revision_id: str) -> bool:
        """Whether ``revision_id`` would arm, but its file, holding its bytes, is larger than a paper run reads.

        A paper run reads its file again on each check, at most
        :data:`MAX_REVISION_BYTES` of it, so a paper start refuses a larger
        one (``run.arm_pack``). ``False`` whenever :meth:`pack_for_arm`
        refuses the revision: those refusals keep their own answers.
        """

        try:
            self.pack_for_arm(revision_id)
            return len(self.checked_revision(revision_id)[1]) > MAX_REVISION_BYTES
        except (OSError, ValueError, RecursionError):
            return False

    # ---- internal ------------------------------------------------------

    def save_editor(self, revision_id: str, editor: dict) -> dict:
        """Store canvas layout on the revision meta. Pack bytes stay put."""

        if not isinstance(editor, dict):
            raise TypeError("editor must be a mapping")
        if not self.exists(revision_id):
            raise RevisionNotFound(revision_id)
        strategy_id = self._strategy_for_revision(revision_id)
        assert strategy_id is not None
        # Checked before the meta is written: no layout is saved on a revision whose file changed.
        before = self.checked_revision(revision_id)[1]
        meta = self._read_meta(strategy_id, revision_id)
        meta["editor"] = editor
        self._write_meta(strategy_id, revision_id, meta)
        after = self.canonical_bytes(revision_id)
        if after != before:
            raise RuntimeError("editor save rewrote the pack")
        return self._summary(strategy_id, revision_id)

    def _summary(self, strategy_id: str, revision_id: str) -> dict:
        """The summary ``create``, ``edit``, ``validate`` and ``get(..., checked=True)`` return: its pack checked."""

        meta = self._read_meta(strategy_id, revision_id)
        return _summary_of(strategy_id, revision_id, meta, self._checked_pack(strategy_id, revision_id))


def _summary_of(strategy_id: str, revision_id: str, meta: dict, pack: dict) -> dict:
    """A revision's summary from its meta and its pack, as the draft routes answer it."""

    kind = pack_format(pack)
    summary = {
        "schema_version": SCHEMA_VERSION,
        "pack_format": kind,
        "strategy_id": str(meta.get("strategy_id", strategy_id)),
        "revision_id": revision_id,
        "parent_revision_id": meta.get("parent_revision_id"),
        "state": str(meta.get("state", STATE_DRAFT)),
        "runnable": (kind == "spot" or recurring_plan(pack)) and _as_runnable(meta.get("runnable")),
        "created_at": str(meta.get("created_at", "")),
        "errors": list(meta.get("errors") or []),
        "origin": _meta_origin(meta),
        "pack": pack,
    }
    if "editor" in meta:
        summary["editor"] = meta["editor"]
    return summary
