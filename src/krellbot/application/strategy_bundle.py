"""Strategy bundles: one saved strategy as one file, and back as new drafts (M31.4).

:func:`export_bundle` writes bundle schema ``"1"``::

    {"bundle_schema": "1",
     "strategy_id": "<owned strategy id>",
     "revisions": [{"revision_id", "parent_revision_id", "created_at", "canonical_json"}, ...],
     "receipts": [{"receipt": <stored legacy receipt>, "run": <M29.1 run record> or null}, ...]}

``revisions`` holds each readable revision of the strategy, parents first,
exactly as the draft store keeps it: ``canonical_json`` is the stored
canonical text, byte for byte. ``receipts`` holds the stored research
results whose receipt ``pack_sha256`` names one of those revisions. M29.1 is
on main, so a result carries the run record that names it (the record's
``receipt_canonical_sha256`` is that receipt's digest); a result stored
before run records existed carries ``null``. Receipt windows stay date-only,
as the receipt keeps them. A bundle names no local path, and the same
strategy exports the same bytes. An export that would carry a local path, a
credential or a private note in any revision, date or result is refused
(:func:`_private_string`), and :func:`revision_download` reads one saved
revision's exact bytes for a download under the same rule (ADR 1010). That
rule checks for known shapes; it is not a guarantee.

Import takes two steps over the same untrusted bytes. :func:`dry_run` writes
nothing: it reports which revisions would be created, which are already on
this machine and which are left out and why (lint errors included), matches
each receipt to a revision or leaves it out, lists unknown fields, and names
the whole plan with ``plan_sha256``. :func:`commit` works the plan out again
from the bytes, refuses unless it is still the plan that was reviewed, and
then creates new drafts through :class:`StrategyDraftService` and nothing
else. It never validates or arms a draft, and never writes config, the
journal, the outbox or a research result. Receipts are shown in the dry run
for reference and are never stored: an imported receipt is a stored research
result from the exporting machine, a simulated backtest, never market
performance and never checked here.

A bundle is untrusted input. Its size, the number and size of its revisions
and receipts, and its nesting depth are bounded. Its JSON is strict: UTF-8,
no NaN or Infinity, no repeated keys. Every id is checked against its pattern
before anything uses it, and no path or file name is taken from a bundle:
the draft store files a revision under its pack id, which must be the
bundle's checked strategy id, and names it by the hash of its bytes, which
must be the revision id the bundle gives. Nothing in a bundle is executed or
evaluated, and every revision must pass ``pack.lint.check`` before it can
become a draft. A revision that holds what looks like a private key or license
token is left out, and an export that would carry one is refused, with the home
export's own check.

Reviews and commits of bundles run one at a time in this process, so two
commits of one file cannot interleave: the second works out its plan once the
first has finished, and answers ``plan_changed`` if the first changed what that
plan would do. Only they take that lock. It does not hold back the
other writers of drafts: the draft routes (on the event loop), Krell's draft
tool (in a worker thread) and any other process saving into the same home.
Every answer comes from what is on disk when it is checked. The routes admit
one review or commit per app to the thread pool they share with other routes,
and answer another ``import_in_progress`` at once, so none of theirs waits for
the lock in a worker.

A commit that fails part way stops at once and answers from the disk then:
which drafts are saved, which revisions have no file on this computer, and
which have a file that does not read as a complete draft (or could not be
checked because the drafts folder could not be read). The draft store writes a
revision's file and then its details as two steps, so a step that stops
between them, or another writer still between them, leaves such a file. A
commit never removes a revision's file or its details, and after a failed step
it writes nothing more. While a revision's file does not read as a complete
draft, later imports leave that revision out and never show it as already here;
once the file is moved out of the drafts folder, an import saves it.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from krellbot.api.jobs import JOB_KIND_RESEARCH_BACKTEST, JOB_STATE_SUCCEEDED, receipt_canonical_sha256
from krellbot.application.strategy import MAX_REVISION_BYTES as MAX_DRAFT_BYTES
from krellbot.application.strategy import RevisionChanged, RevisionNotFound, StrategyDraftService, _read_regular_file
from krellbot.backtest.receipt import pack_sha256 as receipt_pack_sha256
from krellbot.pack import lint as pack_lint
from krellbot.pack.formats import pack_format
from krellbot.pack.spot_plan import URL_USERINFO_PATTERN
from krellbot.storage.home_backup import _detect_secret
from krellbot.strategy_ir.v1 import strip_editor

BUNDLE_SCHEMA = "1"
REPORT_SCHEMA_VERSION = "1"
PLAN_HEADER = "X-Krellbot-Import-Plan"

MAX_BUNDLE_BYTES = 16 * 1024 * 1024
MAX_REVISIONS = 500
MAX_REVISION_BYTES = 64 * 1024
MAX_RECEIPTS = 2000
MAX_RECEIPT_BYTES = 64 * 1024
MAX_JSON_DEPTH = 32
MAX_CREATED_AT_CHARS = 64
MAX_LISTED_UNKNOWN_FIELDS = 50
MAX_LISTED_ERRORS = 20

ACTION_CREATE = "create"
ACTION_EXISTS = "exists"
ACTION_LEFT_OUT = "left_out"
RECEIPT_MATCHED = "matched"
RECEIPT_LEFT_OUT = "left_out"
RUN_NAMES_THIS_RESULT = "names_this_result"
RUN_DOES_NOT_MATCH = "does_not_match"
RUN_NONE = "none"

# What the drafts folder holds for one revision id.
_ON_DISK_DRAFT = "draft"  # its file and its details both read: the library lists it
_ON_DISK_ABSENT = "absent"  # no file for it
_ON_DISK_NOT_USABLE = "not_usable"  # a file that does not read as a complete draft, or the folder could not be read

# Reviews and commits of bundles run one at a time in this process. It is
# taken only inside the synchronous functions below, which the routes run in a
# worker thread, so it is never held across an await on the event loop. Only
# they take it: the draft routes and Krell's draft tool are not held back. The
# routes hand one of them per app to that worker at a time
# (``api.app._run_bundle_import``), so a request of the same app never waits
# for this lock in a worker; it still orders every other caller.
_IMPORT_LOCK = threading.Lock()

_STRATEGY_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
_HEX_DIGEST = re.compile(r"[0-9a-f]{64}")
_UTC_SECOND = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")
_DATE_ONLY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_EARLIEST_CREATED_AT = datetime(2000, 1, 1, tzinfo=timezone.utc)

_BUNDLE_KEYS = ("bundle_schema", "strategy_id", "revisions", "receipts")
_REVISION_KEYS = ("revision_id", "parent_revision_id", "created_at", "canonical_json")
_RECEIPT_ENTRY_KEYS = ("receipt", "run")

# What an export refused for private text says to do. A copy is a new strategy of one revision with no research
# results, and only a spot revision exports, so it works whichever revisions hold the text.
_COPY_ADVICE = (
    "Copy the newest spot revision as new, remove any path, credential or note from the copy, save it, then export "
    "the copy."
)

# code: (HTTP status, fixed plain words). No message carries text from a bundle or an exception. A private-text
# refusal may give its own words instead, which add only a revision's short id, a saved date in the store's own
# form and a pack format's own field name (see ``_revision_refusal``).
_REFUSALS: dict[str, tuple[int, str]] = {
    "invalid_strategy_id": (
        400,
        "A strategy id is 1 to 32 lowercase letters, digits or hyphens, and starts with a letter or digit.",
    ),
    "strategy_not_found": (404, "No saved strategy has this id."),
    "not_a_spot_strategy": (409, "Only spot strategies can be exported, and this one has no spot revision."),
    "unsafe_spot_plan": (409, "Correct invalid or nonportable spot plans before exporting."),
    "strategy_too_large": (
        409,
        "This strategy has more revisions or research results than one strategy file can hold.",
    ),
    "lineage_loops": (
        409,
        "This strategy's saved revisions name each other as parents in a loop, so it cannot be exported.",
    ),
    "secret_detected": (
        400,
        "This strategy holds what looks like a private key or license token, so it is not exported.",
    ),
    "holds_private_text": (
        409,
        (
            "A saved revision or research result of this strategy holds a local path, credential or private note, "
            f"so it is not exported. {_COPY_ADVICE}"
        ),
    ),
    "revision_not_found": (404, "No saved revision has this id."),
    "revision_unreadable": (409, "This saved revision's file is too large or cannot be read, so it is not downloaded."),
    "revision_changed": (409, "This saved revision's file no longer matches its id, so it is not downloaded."),
    "revision_holds_private_text": (
        409,
        (
            "This saved revision holds a local path, credential or private note, so it is not downloaded. "
            "Remove the path, credential or note in the editor, save, then export again."
        ),
    ),
    "bundle_too_large": (413, "The file is larger than a strategy file can be."),
    "not_json": (400, "The file is not strict JSON: UTF-8 text with no NaN, no Infinity and no repeated keys."),
    "unsupported_bundle_schema": (400, 'This is not a strategy file Krellbot can read: bundle_schema must be "1".'),
    "invalid_bundle": (400, "The file does not have the layout of a strategy file."),
    "too_many_revisions": (413, f"A strategy file holds at most {MAX_REVISIONS} revisions."),
    "revision_too_large": (413, "A revision in the file is larger than a saved revision can be."),
    "too_many_receipts": (413, f"A strategy file holds at most {MAX_RECEIPTS} research results."),
    "receipt_too_large": (413, "A research result in the file is larger than a stored result can be."),
    "invalid_revision_id": (400, "A revision id or parent id in the file is not a 64-character lowercase hex digest."),
    "duplicate_revision_id": (400, "The file lists the same revision more than once."),
    "parent_cycle": (400, "The file's parent links loop back on themselves."),
    "confirmation_required": (409, "Review the file first, then confirm the plan the review shows."),
    "plan_changed": (409, "What this file would add has changed since it was reviewed. Review it again."),
    "import_in_progress": (
        409,
        (
            "Krellbot is already reviewing or importing a strategy file, so it did not read this one. "
            "Nothing was saved. Wait until that is done, then choose this file again."
        ),
    ),
}

_REVISION_REASONS: dict[str, str] = {
    "not_text": "Its contents hold text that is not valid Unicode.",
    "revision_id_mismatch": "Its contents do not match its revision id.",
    "not_json": "Its contents are not strict JSON.",
    "too_deep": "Its contents are nested too deeply.",
    "not_a_pack": "Its contents are not a strategy.",
    "strategy_id_mismatch": "Its strategy id is not the one the file names.",
    "not_canonical": "Its contents are not in saved-revision form, so they would not keep this revision id.",
    "held_by_another_strategy": "A revision with these contents is filed under another strategy on this computer.",
    "not_usable_here": (
        "A copy of it on this computer did not read as a complete draft when Krellbot checked, so Krellbot cannot "
        "use it or save it again here. If the library still does not show it, moving that copy's file out of the "
        "drafts folder in the Krellbot home lets an import save it."
    ),
    # Names the copy's file: ``{revision_id}`` is the row's, a checked digest (``_row``).
    "changed_here": (
        "Its copy on this computer has changed since it was saved, so Krellbot won't use that copy, and an import "
        "does not save over it. Move {revision_id}.json out of the drafts folder in the Krellbot home (keep it if "
        "you want to look at it), then import this file again to save it as a new draft."
    ),
    "holds_a_secret": "It holds what looks like a private key or license token, so it is not saved.",
    "holds_private_text": "It holds a local path, credential or private note, so it is not saved.",
    "unsupported_format": "Only spot strategies can be imported, and this revision is in another format.",
    "lint_failed": "It does not pass the strategy checks.",
    "parent_not_in_bundle": "Its parent revision is not in the file.",
    "parent_left_out": "Its parent revision is left out.",
}

_RECEIPT_REASONS: dict[str, str] = {
    "not_a_receipt": "This entry is not a stored research result.",
    "no_matching_revision": "Its pack hash matches no revision in the file.",
    "revision_left_out": "Every revision it names is left out.",
}

_LINT_UNAVAILABLE = {"field": "<root>", "message": "The strategy checks could not run on these contents."}


class BundleRefused(Exception):
    """A bundle, or an export, refused as a whole: nothing was read into drafts or written."""

    def __init__(self, code: str, message: str | None = None) -> None:
        status, fixed = _REFUSALS[code]
        super().__init__(code)
        self.code = code
        self.status = status
        self.message = fixed if message is None else message

    def to_dict(self) -> dict:
        return {"schema_version": REPORT_SCHEMA_VERSION, "ok": False, "code": self.code, "message": self.message}


def safe_strategy_id(value: object) -> str | None:
    """``value`` as one safe strategy id, or ``None`` for anything else."""

    if type(value) is not str:
        return None
    # CodeQL-recognized sanitizer: basename strips directory components.
    name = os.path.basename(value)
    if name != value or _STRATEGY_ID.fullmatch(name) is None:
        return None
    return name


def export_filename(strategy_id: str) -> str:
    """The file name an export of ``strategy_id`` downloads as."""

    safe = safe_strategy_id(strategy_id)
    if safe is None:
        raise BundleRefused("invalid_strategy_id")
    return f"{safe}.strategy-bundle.json"


# ---------------------------------------------------------------------------
# Strict reading
# ---------------------------------------------------------------------------


class _NotStrictJson(ValueError):
    """JSON that only a lenient reader takes: NaN, Infinity, an overflowing number or a repeated key."""


def _reject_constant(_name: str) -> Any:
    raise _NotStrictJson("constant")


def _finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise _NotStrictJson("number")
    return value


def _unique_keys(pairs: list[tuple[str, Any]]) -> dict:
    out: dict = {}
    for key, value in pairs:
        if key in out:
            raise _NotStrictJson("repeated key")
        out[key] = value
    return out


def _strict_loads(text: str) -> Any:
    """Parse strict JSON; raises ``ValueError`` or ``RecursionError``. Nothing is evaluated."""

    return json.loads(
        text,
        parse_constant=_reject_constant,
        parse_float=_finite_float,
        object_pairs_hook=_unique_keys,
    )


def _children(container: dict | list) -> Any:
    return iter(container.values() if isinstance(container, dict) else container)


def _too_deep(value: Any, limit: int) -> bool:
    """Whether ``value`` nests objects or arrays more than ``limit`` levels deep.

    Walked without recursion, one iterator per open level: the walk's own
    memory grows with the depth it has reached, never with how many items a
    level holds.
    """

    if not isinstance(value, (dict, list)):
        return False
    if limit < 1:
        return True
    open_levels = [_children(value)]
    while open_levels:
        for child in open_levels[-1]:
            if isinstance(child, (dict, list)):
                if len(open_levels) >= limit:
                    return True
                open_levels.append(_children(child))
                break
        else:
            open_levels.pop()
    return False


def _compact_bytes(value: Any) -> bytes:
    """Compact JSON bytes of parsed data, for size bounds; lone surrogates pass through."""

    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8", "surrogatepass")


def _store_canonical(pack: dict) -> bytes:
    """The bytes the draft store keeps for ``pack``: ``editor`` stripped, sorted keys, no whitespace."""

    cleaned = {key: value for key, value in pack.items() if key != "editor"}
    return json.dumps(cleaned, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _is_unicode(value: Any) -> bool:
    """Whether every key and string in ``value`` is valid Unicode (no lone surrogates)."""

    try:
        json.dumps(value, ensure_ascii=False).encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _display(value: object, limit: int = 120) -> str:
    """``value`` as short, printable text to show; anything but a string shows as empty."""

    if not isinstance(value, str):
        return ""
    return "".join(ch if ch.isprintable() else "�" for ch in value[:limit])


def _is_digest(value: object) -> bool:
    return isinstance(value, str) and _HEX_DIGEST.fullmatch(value) is not None


# ---------------------------------------------------------------------------
# The plan: what an import of these bytes would do on this machine
# ---------------------------------------------------------------------------


@dataclass
class _Revision:
    index: int
    revision_id: str
    parent_revision_id: str | None
    created_at: str
    text: str
    action: str = ACTION_LEFT_OUT
    reason: str | None = None
    errors: list[dict] = field(default_factory=list)
    pack: dict | None = None
    identity: str | None = None
    # The file's ``created_at`` in seconds when a draft made now would keep it; ``None`` when it gets the import time.
    kept_created_at: float | None = None

    def leave_out(self, reason: str, errors: list[dict] | None = None) -> _Revision:
        self.action = ACTION_LEFT_OUT
        self.reason = reason
        self.errors = list(errors or [])
        return self


@dataclass
class _Plan:
    strategy_id: str
    bundle_sha256: str
    revisions: list[_Revision]
    order: list[_Revision]
    receipts: list[dict]
    unknown_fields: list[str]
    revisions_on_this_machine: int
    plan_sha256: str = ""


def _read_bundle(body: bytes) -> tuple[dict, list[_Revision], list, list[str]]:
    """Check the whole file; raises :class:`BundleRefused` for anything that refuses it whole."""

    if not isinstance(body, (bytes, bytearray)):
        raise BundleRefused("invalid_bundle")
    if len(body) > MAX_BUNDLE_BYTES:
        raise BundleRefused("bundle_too_large")
    try:
        data = _strict_loads(bytes(body).decode("utf-8"))
    except RecursionError:
        raise BundleRefused("invalid_bundle") from None
    except ValueError:
        raise BundleRefused("not_json") from None
    if not isinstance(data, dict):
        raise BundleRefused("invalid_bundle")
    if data.get("bundle_schema") != BUNDLE_SCHEMA:
        raise BundleRefused("unsupported_bundle_schema")
    if safe_strategy_id(data.get("strategy_id")) is None:
        raise BundleRefused("invalid_strategy_id")
    revisions = data.get("revisions")
    receipts = data.get("receipts")
    if not isinstance(revisions, list) or not revisions or not isinstance(receipts, list):
        raise BundleRefused("invalid_bundle")
    if len(revisions) > MAX_REVISIONS:
        raise BundleRefused("too_many_revisions")
    if len(receipts) > MAX_RECEIPTS:
        raise BundleRefused("too_many_receipts")
    if _too_deep(data, MAX_JSON_DEPTH):
        raise BundleRefused("invalid_bundle")

    unknown = [_display(key, 64) for key in sorted(set(data) - set(_BUNDLE_KEYS))]
    entries: list[_Revision] = []
    seen: set[str] = set()
    for index, raw in enumerate(revisions):
        if not isinstance(raw, dict) or any(key not in raw for key in _REVISION_KEYS):
            raise BundleRefused("invalid_bundle")
        revision_id = raw["revision_id"]
        parent = raw["parent_revision_id"]
        if not _is_digest(revision_id) or (parent is not None and not _is_digest(parent)):
            raise BundleRefused("invalid_revision_id")
        created_at = raw["created_at"]
        text = raw["canonical_json"]
        if not isinstance(created_at, str) or len(created_at) > MAX_CREATED_AT_CHARS or not isinstance(text, str):
            raise BundleRefused("invalid_bundle")
        if len(text.encode("utf-8", "surrogatepass")) > MAX_REVISION_BYTES:
            raise BundleRefused("revision_too_large")
        if revision_id in seen:
            raise BundleRefused("duplicate_revision_id")
        seen.add(revision_id)
        unknown.extend(f"revisions[{index}].{_display(key, 64)}" for key in sorted(set(raw) - set(_REVISION_KEYS)))
        entries.append(_Revision(index, revision_id, parent, created_at, text))
    for index, raw in enumerate(receipts):
        if len(_compact_bytes(raw)) > MAX_RECEIPT_BYTES:
            raise BundleRefused("receipt_too_large")
        if isinstance(raw, dict):
            unknown.extend(
                f"receipts[{index}].{_display(key, 64)}" for key in sorted(set(raw) - set(_RECEIPT_ENTRY_KEYS))
            )
    _refuse_parent_cycles(entries)
    return data, entries, receipts, unknown


def _refuse_parent_cycles(entries: list[_Revision]) -> None:
    parent_of = {entry.revision_id: entry.parent_revision_id for entry in entries}
    done: set[str] = set()
    for start in parent_of:
        path: list[str] = []
        on_path: set[str] = set()
        node: str | None = start
        while node is not None and node in parent_of and node not in done:
            if node in on_path:
                raise BundleRefused("parent_cycle")
            on_path.add(node)
            path.append(node)
            node = parent_of[node]
        done.update(path)


def _parents_first(entries: list[_Revision]) -> list[_Revision]:
    """``entries`` with each parent in the file before its children; otherwise in file order.

    Callers refuse parent links that loop first; a loop still ends the walk here, never hangs it.
    """

    by_id = {entry.revision_id: entry for entry in entries}
    placed: set[str] = set()
    order: list[_Revision] = []
    for entry in entries:
        chain: list[_Revision] = []
        in_chain: set[str] = set()
        node: _Revision | None = entry
        while node is not None and node.revision_id not in placed and node.revision_id not in in_chain:
            chain.append(node)
            in_chain.add(node.revision_id)
            parent = node.parent_revision_id
            node = by_id.get(parent) if parent is not None else None
        for item in reversed(chain):
            placed.add(item.revision_id)
            order.append(item)
    return order


def _assess(entry: _Revision, strategy_id: str, store: StrategyDraftService) -> None:
    """Decide what an import does with one revision, without writing anything."""

    try:
        raw = entry.text.encode("utf-8")
    except UnicodeEncodeError:
        entry.leave_out("not_text")
        return
    if hashlib.sha256(raw).hexdigest() != entry.revision_id:
        entry.leave_out("revision_id_mismatch")
        return
    try:
        pack = _strict_loads(entry.text)
    except RecursionError:
        entry.leave_out("too_deep")
        return
    except ValueError:
        entry.leave_out("not_json")
        return
    if not isinstance(pack, dict):
        entry.leave_out("not_a_pack")
        return
    if _too_deep(pack, MAX_JSON_DEPTH):
        entry.leave_out("too_deep")
        return
    if not _is_unicode(pack):
        entry.leave_out("not_text")
        return
    entry.identity = receipt_pack_sha256(strip_editor(pack))
    if _detect_secret(raw):
        # The home export refuses a home whose files hold one: never write it into a draft,
        # and never echo its text back in the report.
        entry.leave_out("holds_a_secret")
        return
    if _private_place(pack, _PACK_FIELDS.get(pack_format(pack), frozenset())) is not None:
        entry.leave_out("holds_private_text")
        return
    entry.pack = pack
    if pack.get("id") != strategy_id:
        entry.leave_out("strategy_id_mismatch")
        return
    if _store_canonical(pack) != raw:
        entry.leave_out("not_canonical")
        return
    if store.exists(entry.revision_id):
        if store.strategy_id_of(entry.revision_id) != strategy_id:
            entry.leave_out("held_by_another_strategy")
            return
        if not _usable(store, entry.revision_id):
            # Its file is here but is not this revision (the library lists it, and an import adds new drafts
            # only), or is here without readable details (the library does not show it, the draft store cannot
            # save over it): nothing in this file is built on it.
            entry.leave_out("changed_here" if _changed_here(store, entry.revision_id) else "not_usable_here")
            return
        entry.action = ACTION_EXISTS
        return
    if pack_format(pack) not in ("spot", "spot_plan"):
        entry.leave_out("unsupported_format")
        return
    try:
        errors = pack_lint.check_document(pack)
    except Exception:  # noqa: BLE001 — a check that cannot run leaves the revision out, never in.
        errors = [dict(_LINT_UNAVAILABLE)]
    if errors:
        entry.leave_out("lint_failed", errors)
        return
    entry.action = ACTION_CREATE


def _assess_receipt(index: int, raw: Any, identities: dict[str, list[_Revision]]) -> dict:
    row: dict[str, Any] = {
        "index": index,
        "status": RECEIPT_LEFT_OUT,
        "reason": None,
        "message": None,
        "revision_ids": [],
        "pack_sha256": None,
        "venue": "",
        "pair": "",
        "tf": "",
        "from": "",
        "to": "",
        "engine_version": "",
        "run_record": RUN_NONE,
        "run_id": None,
    }
    receipt = raw.get("receipt") if isinstance(raw, dict) else None
    run = raw.get("run") if isinstance(raw, dict) else None
    if not isinstance(receipt, dict) or not (run is None or isinstance(run, dict)):
        return _receipt_left_out(row, "not_a_receipt")
    pack_hash = receipt.get("pack_sha256")
    if not _is_digest(pack_hash):
        return _receipt_left_out(row, "not_a_receipt")
    row["pack_sha256"] = pack_hash
    for key in ("venue", "pair", "tf", "engine_version"):
        row[key] = _display(receipt.get(key), 40)
    for key in ("from", "to"):
        value = receipt.get(key)
        # J7.3 is not delivered here: a window is shown only as the receipt's own date-only text.
        row[key] = value if isinstance(value, str) and _DATE_ONLY.fullmatch(value) else ""
    if isinstance(run, dict):
        if run.get("receipt_canonical_sha256") == receipt_canonical_sha256(receipt):
            row["run_record"] = RUN_NAMES_THIS_RESULT
            run_id = run.get("run_id")
            row["run_id"] = run_id if _is_digest(run_id) else None
        else:
            row["run_record"] = RUN_DOES_NOT_MATCH
    named = identities.get(pack_hash, [])
    if not named:
        return _receipt_left_out(row, "no_matching_revision")
    kept = [entry.revision_id for entry in named if entry.action != ACTION_LEFT_OUT]
    if not kept:
        row["revision_ids"] = [entry.revision_id for entry in named]
        return _receipt_left_out(row, "revision_left_out")
    row["status"] = RECEIPT_MATCHED
    row["revision_ids"] = kept
    return row


def _receipt_left_out(row: dict, reason: str) -> dict:
    row["status"] = RECEIPT_LEFT_OUT
    row["reason"] = reason
    row["message"] = _RECEIPT_REASONS[reason]
    return row


def _plan(home: Path, body: bytes, now: float) -> _Plan:
    """What an import of ``body`` would do on this machine at ``now``; reads, never writes."""

    data, entries, receipts, unknown = _read_bundle(body)
    strategy_id = data["strategy_id"]
    store = StrategyDraftService(home)
    for entry in entries:
        _assess(entry, strategy_id, store)
        entry.kept_created_at = _kept_created_at(entry.created_at, now)
    by_id = {entry.revision_id: entry for entry in entries}
    order = _parents_first(entries)
    for entry in order:
        if entry.action != ACTION_CREATE or entry.parent_revision_id is None:
            continue
        parent = by_id.get(entry.parent_revision_id)
        if parent is None:
            entry.leave_out("parent_not_in_bundle")
        elif parent.action == ACTION_LEFT_OUT:
            entry.leave_out("parent_left_out")
    identities: dict[str, list[_Revision]] = {}
    for entry in entries:
        if entry.identity is not None:
            identities.setdefault(entry.identity, []).append(entry)
    rows = [_assess_receipt(index, raw, identities) for index, raw in enumerate(receipts)]
    on_machine = sum(1 for row in store.list_owned_summaries() if row.get("strategy_id") == strategy_id)
    plan = _Plan(
        strategy_id=strategy_id,
        bundle_sha256=hashlib.sha256(bytes(body)).hexdigest(),
        revisions=entries,
        order=order,
        receipts=rows,
        unknown_fields=unknown,
        revisions_on_this_machine=on_machine,
    )
    # The bytes, and what this machine would do with each revision: a new draft (with or
    # without the file's date), already here, or left out. A change to any of them is a new plan.
    steps = [
        [
            entry.revision_id,
            entry.parent_revision_id,
            entry.action,
            entry.kept_created_at is not None if entry.action == ACTION_CREATE else None,
        ]
        for entry in entries
    ]
    digest_input = {"bundle_sha256": plan.bundle_sha256, "revisions": steps}
    plan.plan_sha256 = hashlib.sha256(
        json.dumps(digest_input, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return plan


def _revision_row(entry: _Revision) -> dict:
    pack = entry.pack or {}
    markets = pack.get("markets")
    first = markets[0] if isinstance(markets, list) and markets and isinstance(markets[0], dict) else {}
    errors = [
        {"field": _display(error.get("field"), 120), "message": _display(error.get("message"), 300)}
        for error in entry.errors[:MAX_LISTED_ERRORS]
        if isinstance(error, dict)
    ]
    return {
        "index": entry.index,
        "revision_id": entry.revision_id,
        "parent_revision_id": entry.parent_revision_id,
        "created_at": _display(entry.created_at, MAX_CREATED_AT_CHARS),
        # False when a draft made from it gets the time of the import instead: the file's
        # date is in the future, before 2000, or not a plain UTC second.
        "created_at_kept": entry.kept_created_at is not None,
        "label": _display(pack.get("label"), 120),
        "pair": _display(first.get("pair"), 40),
        "timeframe": _display(pack.get("timeframe"), 16),
        "action": entry.action,
        "reason": entry.reason,
        "message": (
            _REVISION_REASONS[entry.reason].format(revision_id=entry.revision_id)
            if entry.reason in _REVISION_REASONS
            else None
        ),
        "errors": errors,
        "errors_total": len(entry.errors),
    }


def dry_run(home: Path, body: bytes, *, clock: Callable[[], float] = time.time) -> dict:
    """Report what importing ``body`` would do on this machine; writes nothing."""

    with _IMPORT_LOCK:
        plan = _plan(Path(home), body, float(clock()))
    counts = {
        "create": sum(1 for entry in plan.revisions if entry.action == ACTION_CREATE),
        "exists": sum(1 for entry in plan.revisions if entry.action == ACTION_EXISTS),
        "left_out": sum(1 for entry in plan.revisions if entry.action == ACTION_LEFT_OUT),
        "receipts_matched": sum(1 for row in plan.receipts if row["status"] == RECEIPT_MATCHED),
        "receipts_left_out": sum(1 for row in plan.receipts if row["status"] == RECEIPT_LEFT_OUT),
    }
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "ok": True,
        "code": "bundle_dry_run",
        "bundle_schema": BUNDLE_SCHEMA,
        "bundle_sha256": plan.bundle_sha256,
        "plan_sha256": plan.plan_sha256,
        "strategy_id": plan.strategy_id,
        "revisions_on_this_machine": plan.revisions_on_this_machine,
        "revisions": [_revision_row(entry) for entry in plan.revisions],
        "receipts": plan.receipts,
        "unknown_fields": plan.unknown_fields[:MAX_LISTED_UNKNOWN_FIELDS],
        "unknown_fields_total": len(plan.unknown_fields),
        "counts": counts,
    }


# ---------------------------------------------------------------------------
# Commit: new drafts only
# ---------------------------------------------------------------------------


def _kept_created_at(created_at: str, now: float) -> float | None:
    """The file's ``created_at`` in seconds when it is a plain UTC second from 2000 up to ``now``; else ``None``."""

    if _UTC_SECOND.fullmatch(created_at) is None:
        return None
    try:
        when = datetime.strptime(created_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    seconds = when.timestamp()
    if when < _EARLIEST_CREATED_AT or seconds > now:
        return None
    return seconds


def _create_draft(home: Path, entry: _Revision, now: float) -> str:
    """Create one planned revision through the draft store; returns the store's outcome."""

    seconds = now if entry.kept_created_at is None else entry.kept_created_at
    store = StrategyDraftService(home, clock=lambda: seconds)
    assert entry.pack is not None
    if entry.parent_revision_id is None:
        summary = store.create(entry.pack)
    else:
        summary = store.edit(entry.parent_revision_id, entry.pack)
    if summary.get("revision_id") != entry.revision_id:
        raise RuntimeError("the draft store filed this revision under another id")
    return str(summary.get("outcome"))


def _usable(store: StrategyDraftService, revision_id: str) -> bool:
    """Whether ``revision_id`` is a draft the library lists and opens: its file and its details both read.

    Its file must still hold the bytes its id names (``checked``): a copy changed since it was saved is not this
    revision, so an import never counts it as already here.
    """

    try:
        summary = store.get(revision_id, checked=True)
    except Exception:  # noqa: BLE001 — a revision that cannot be read is not a usable draft.
        return False
    return isinstance(summary, dict) and summary.get("revision_id") == revision_id


def _changed_here(store: StrategyDraftService, revision_id: str) -> bool:
    """Whether the file this computer holds for ``revision_id`` reads but no longer holds the bytes its id names."""

    try:
        store.checked_revision(revision_id)
    except RevisionChanged:
        return True
    except Exception:  # noqa: BLE001 — a file that cannot be read is not known to have changed.
        return False
    return False


def _on_disk(store: StrategyDraftService, revision_id: str) -> str:
    """What the drafts folder holds for ``revision_id`` now; a folder that cannot be read is not usable."""

    try:
        if not store.exists(revision_id):
            return _ON_DISK_ABSENT
    except OSError:
        return _ON_DISK_NOT_USABLE
    return _ON_DISK_DRAFT if _usable(store, revision_id) else _ON_DISK_NOT_USABLE


def commit(home: Path, body: bytes, *, plan_sha256: object, clock: Callable[[], float] = time.time) -> dict:
    """Create the reviewed plan's new drafts, and nothing else.

    ``plan_sha256`` must be the digest the dry run of these same bytes
    returned, and the plan worked out now must still be that plan:
    otherwise :class:`BundleRefused` (``confirmation_required`` or
    ``plan_changed``) and nothing is written. Drafts are created parents
    first through :class:`StrategyDraftService`, each in state ``draft``,
    one commit at a time. If a step fails, the commit stops there and
    returns ``ok: false`` from what is on disk then (see
    :func:`_write_planned_drafts`). It never removes a revision's file or its
    details.
    """

    if not _is_digest(plan_sha256):
        raise BundleRefused("confirmation_required")
    with _IMPORT_LOCK:
        now = float(clock())
        plan = _plan(Path(home), body, now)
        if not hmac.compare_digest(plan.plan_sha256, str(plan_sha256)):
            raise BundleRefused("plan_changed")
        return _write_planned_drafts(Path(home), plan, now)


def _write_planned_drafts(home: Path, plan: _Plan, now: float) -> dict:
    """Create the plan's drafts in order; after a failed step, answer from what is on disk then.

    Each revision the plan would add is then ``created`` (a step of this
    import saved it, or the failed step's revision is a usable draft now and
    had no file when that step began, whoever finished writing it),
    ``already_here``, ``not_created`` (no file for it on this computer) or
    ``not_usable`` (a file for it that does not read as a complete draft,
    whoever wrote it, or the drafts folder could not be read). No revision
    file or details file is removed: a file the draft store's two writes left
    half done stays where it is, and later imports leave that revision out
    while it does not read as a complete draft; moving the file out of the
    drafts folder lets one save it.
    """

    store = StrategyDraftService(home)
    created: list[str] = []
    already_here = [entry.revision_id for entry in plan.revisions if entry.action == ACTION_EXISTS]
    left_out = [entry.revision_id for entry in plan.revisions if entry.action == ACTION_LEFT_OUT]
    steps = [entry for entry in plan.order if entry.action == ACTION_CREATE]
    for position, entry in enumerate(steps):
        was_here = _on_disk(store, entry.revision_id) != _ON_DISK_ABSENT
        try:
            outcome = _create_draft(home, entry, now)
        except Exception:  # noqa: BLE001 — stop at once; what is on disk then decides the answer.
            outcome = None
        if outcome == "created":
            created.append(entry.revision_id)
            continue
        if outcome == "existing":
            # Saved by something else since the plan was worked out: here, not created by this import.
            already_here.append(entry.revision_id)
            continue
        not_created: list[str] = []
        not_usable: list[str] = []
        for index, step in enumerate(steps[position:]):
            state = _on_disk(store, step.revision_id)
            if state == _ON_DISK_DRAFT:
                # The failed step's own revision counts as created when it had no file before the step.
                (created if index == 0 and not was_here else already_here).append(step.revision_id)
            elif state == _ON_DISK_ABSENT:
                not_created.append(step.revision_id)
            else:
                not_usable.append(step.revision_id)
        return {
            "schema_version": REPORT_SCHEMA_VERSION,
            "ok": False,
            "code": "bundle_import_incomplete",
            "message": (
                "The import stopped part way. The lists say what this home's drafts folder held when Krellbot "
                "checked, just after the step that failed. Saved as new drafts: saved during this import. "
                "Not saved: no revision file for them. Not usable here: a file that did not read as a complete "
                "draft, or a folder that could not be read; if the library still does not show one, moving its "
                "file out of the drafts folder in the Krellbot home lets an import save it."
            ),
            "strategy_id": plan.strategy_id,
            "created": created,
            "already_here": already_here,
            "not_created": not_created,
            "not_usable": not_usable,
            "left_out": left_out,
        }
    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "ok": True,
        "code": "bundle_imported",
        "strategy_id": plan.strategy_id,
        "created": created,
        "already_here": already_here,
        "left_out": left_out,
    }


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------

# Private text (ADR 1010). This is a check for known shapes, not a guarantee: a file should still be read before it
# is shared. Text is private when it holds
#   - a local path: a drive (C:\ or C:/ after any boundary), a shared folder (\\server, //server/share, smb:// and
#     the like), a path of two or more parts from the root (/home/a/; /r/ and /u/ excepted), a home path (~/, $HOME/,
#     %USERPROFILE%\ and the like) or a file address (file:/);
#   - a credential: an address with a password (scheme://user:password@) or with a key-like username, a Slack,
#     Discord or Telegram webhook, "Bearer" before a key-like value, or a label named for a credential (below);
#   - a private note: a label named for private notes.
# A label is one or two words before "=", ":=", ":" or "：". Its name is read as its lowercased letters, two words
# joined ("API key" reads apikey). A name that holds one of _ALWAYS_PRIVATE_WORDS makes what follows it private,
# whatever that is; a name that ends in token, key or keys, or holds secret or credential anywhere, does so only when
# what follows looks like a key. A field name is checked as text, and a field is private by its name as such a label is, unless it holds
# an object, true, false, null, "" or []. The 1.1 and joint formats keep their stricter rule for their own metadata
# (``krellbot.pack.spot_plan``). Private keys and license tokens are ``_detect_secret``'s. Every quantifier is
# bounded, so hostile text is searched in time linear in its length.
_PRIVATE_SHAPE = re.compile(
    r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]"
    r"|(?<![\w\\])\\\\[^\\\s]"
    r"|(?<![\w:/])//[^/\s]{1,256}/"
    r"|\b(?:smb|cifs|nfs|afp)://"
    r"|\bfile:[\\/]"
    r"|(?<![\w/~])~/|(?:\$HOME|\$\{HOME\}|%USERPROFILE%|%APPDATA%)[\\/]"
    r"|(?<![\w/.\\)\]}%-])/(?![ru]/)[^/\s]{1,256}/"
    r"|(?<=_)(?:[\\/]{2}|~?/)[^/\\\s]{1,256}[\\/]"
    r"|hooks\.slack\.com/services/|discord(?:app)?\.com/api/webhooks/|api\.telegram\.org/bot",
    re.IGNORECASE,
)
_SOURCE_USERINFO = re.compile(URL_USERINFO_PATTERN, re.IGNORECASE)
_ADDRESS_USER = re.compile(r"://([^\s/@]{1,256})@")
_BEARER = re.compile(r"\bbearer(?=(?:\s{1,8}|\s{0,8}[:=]\s{0,8})(\S{1,64}))", re.IGNORECASE)
# A label: one or two words, then "=", ":=", ":" or "：". A word starts only where a name can, and is taken whole
# (the lookahead and back-reference never give characters back), so each is read once. The value is only looked
# at, so a label inside it is still found.
_LABEL = re.compile(
    r"(?<![A-Za-z0-9_])(?<![A-Za-z0-9_][.-])(?=([A-Za-z][\w.-]{0,63}))\1"
    r"(?:[ \t](?=([A-Za-z][\w.-]{0,63}))\2)?[\"']?[ \t]{0,8}(?::=|[:=：])(?=\s{0,8}[\"'`]?(\S{1,64}))"
)
# Every listed word and ending holds one of these, so text whose lowercased letters hold none has no label to read.
_LABEL_STEM = re.compile(r"pass|secret|token|key|credential|note|phrase|mnemonic")
_NOT_A_LETTER = re.compile(r"[^a-z]+")
_ALWAYS_PRIVATE_WORDS = (
    "password",
    "passwd",
    "passphrase",
    "apikey",
    "apisecret",
    "apitoken",
    "secretkey",
    "privatekey",
    "clientsecret",
    "accesstoken",
    "accesskey",
    "authtoken",
    "refreshtoken",
    "bottoken",
    "privatenote",
    "seedphrase",
    "recoveryphrase",
    "secretphrase",
    "mnemonic",
)
_KEY_NAME_ENDINGS = ("token", "key", "keys")
_KEY_NAME_WORDS = ("secret", "credential")
_KEY_RUN = re.compile(r"[A-Za-z0-9]{20,}")
_KEY_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_ETH_ADDRESS = re.compile(r"0x[0-9a-fA-F]{40}")
# How private a label or field name makes what it holds.
_NOT_PRIVATE, _IF_KEY_LIKE, _ALWAYS = 0, 1, 2
# The pack formats' own text fields, which a refusal may name, by format: each is its path from the root, and a list
# keeps its field's path. No other field is named, as the document itself names it and its name may be private.
_SPOT_FIELDS = frozenset(
    {("id",), ("label",), ("author",), ("origin",), ("timeframe",), ("markets", "venue"), ("markets", "pair")}
)
_EVENT_FIELDS = frozenset(
    {("id",), ("market", "provider"), ("market", "market_id"), ("forecast", "source"), ("forecast", "input_version")}
)
_PACK_FIELDS = {
    "spot": _SPOT_FIELDS,
    "spot_plan": _SPOT_FIELDS,
    "event_contract": _EVENT_FIELDS,
    "joint": frozenset(
        {("id",), *(("spot_input", name) for name in ("venue", "pair", "timeframe", "reference"))}
        | {("event_contract", *path) for path in _EVENT_FIELDS}
    ),
    "legacy": frozenset({("id",), ("public_label",), ("rule",), ("timeframe",)}),
}
_FORECAST_SOURCES = frozenset({("forecast", "source"), ("event_contract", "forecast", "source")})
_LONGEST_FIELD_PATH = max(len(path) for fields in _PACK_FIELDS.values() for path in fields)


class _Fields(list):
    """One JSON object's fields in order, a repeated name kept, so no later value hides an earlier one."""


def _name_strength(name: str) -> int:
    """How private a label or field of this name makes what it holds, read from the name's lowercased letters."""

    letters = _NOT_A_LETTER.sub("", name.lower())
    if any(word in letters for word in _ALWAYS_PRIVATE_WORDS):
        return _ALWAYS
    if letters.endswith(_KEY_NAME_ENDINGS) or any(word in letters for word in _KEY_NAME_WORDS):
        return _IF_KEY_LIKE
    return _NOT_PRIVATE


def _key_like(text: str) -> bool:
    """True when a word in the first 256 characters of ``text`` looks like a key.

    A word looks like a key when it holds an unbroken run of 20 or more letters and digits with both in it, such as
    ``0x`` and 64 hex digits, or a UUID. An Ethereum address, ``0x`` and 40 hex digits, does not count. A word with
    ``://`` is an address, which the address rules judge.
    """

    for word in text[:256].split():
        if "://" in word:
            continue
        if _KEY_UUID.search(word):
            return True
        for run in _KEY_RUN.findall(word):
            if not run.isdigit() and not run.isalpha() and not _ETH_ADDRESS.fullmatch(run):
                return True
    return False


def _private_string(text: str) -> bool:
    """True when one string holds a local path, a credential or a private note (see the rule above)."""

    if _PRIVATE_SHAPE.search(text):
        return True
    if "://" in text and any(":" in user or _key_like(user) for user in _ADDRESS_USER.findall(text)):
        return True
    if any(_key_like(match.group(1)) for match in _BEARER.finditer(text)):
        return True
    if _LABEL_STEM.search(_NOT_A_LETTER.sub("", text.lower())) is None:
        return False
    for match in _LABEL.finditer(text):
        first, second, value = match.group(1, 2, 3)
        strength = _name_strength(first + (second or ""))
        if strength == _ALWAYS or (strength == _IF_KEY_LIKE and _key_like(value)):
            return True
    return False


def _private_field(name: str, child: Any) -> bool:
    """True when a field of this name is private because of what it holds (see the rule above)."""

    strength = _name_strength(name)
    if strength == _NOT_PRIVATE or child is None or isinstance(child, (bool, dict, _Fields)):
        return False
    if strength == _ALWAYS:
        return child not in ("", [])
    return any(isinstance(item, str) and _key_like(item) for item in (child if isinstance(child, list) else [child]))


def _private_place(value: Any, named: frozenset = frozenset()) -> str | None:
    """Where decoded JSON holds private text, at any depth: ``None`` when it holds none.

    Otherwise the name of the field that holds it when that field's path from the root is one of ``named``, a pack
    format's own text fields (:data:`_PACK_FIELDS`), or ``""``.
    """

    pending: list[tuple[Any, tuple | None]] = [(value, ())]
    while pending:
        item, path = pending.pop()
        if isinstance(item, str):
            if _private_string(item) or (path in named and path in _FORECAST_SOURCES and _SOURCE_USERINFO.search(item)):
                return path[-1] if path in named else ""
        elif isinstance(item, (dict, _Fields)):
            pairs = list(item.items()) if isinstance(item, dict) else list(item)
            for name, child in pairs:
                if isinstance(name, str) and (_private_string(name) or _private_field(name, child)):
                    return ""
            # A path is kept only while it is short enough to be a named field's, so deep nesting stays cheap.
            deeper = path is not None and len(path) < _LONGEST_FIELD_PATH
            pending.extend((child, (*path, name) if deeper else None) for name, child in reversed(pairs))
        elif isinstance(item, list):
            pending.extend((child, path) for child in reversed(item))
    return None


def _text_private_place(text: str) -> str | None:
    """:func:`_private_place` for one revision's text, naming its format's own fields.

    Text that is not JSON is searched as it stands.
    """

    try:
        value = json.loads(text, object_pairs_hook=_Fields)
    except (ValueError, RecursionError):
        return "" if _private_string(text) else None
    fields = _PACK_FIELDS.get(pack_format(dict(value) if isinstance(value, _Fields) else value), frozenset())
    return _private_place(value, fields)


def _revision_refusal(revision_id: str, created_at: str, place: str) -> str:
    """The export refusal for a revision whose text is private, naming the revision and the field when it can."""

    saved = f" saved {created_at}" if _UTC_SECOND.fullmatch(created_at) else ""
    where = f" in its {place} field" if place else ""
    return (
        f"Revision {revision_id[:12]}{saved} holds a local path, credential or private note{where}, so this "
        f"strategy is not exported. {_COPY_ADVICE}"
    )


def _changed_refusal(revision_id: str, created_at: str) -> str:
    """The export refusal for a revision whose file no longer hashes to its id, naming the revision."""

    saved = f" saved {created_at}" if _UTC_SECOND.fullmatch(created_at) else ""
    return (
        f"Revision {revision_id[:12]}{saved} has changed since it was saved, so this strategy is not exported. "
        f"Move {revision_id}.json out of the drafts folder in the Krellbot home (keep it if you want to look at it), "
        "then export again."
    )


def _saved_date_refusal(revision_id: str) -> str:
    """The export refusal for a revision whose saved date is private. The date itself is never repeated."""

    return (
        f"Revision {revision_id[:12]} has a saved date that holds a local path, credential or private note, so this "
        f"strategy is not exported. {_COPY_ADVICE}"
    )


_PRIVATE_RESULT_REFUSAL = (
    "A research result of this strategy holds a local path, credential or private note, so this strategy is not "
    f"exported. A copy takes no research results with it. {_COPY_ADVICE}"
)


def revision_download(home: Path, revision_id: object) -> bytes:
    """The bytes the draft store holds for one saved revision, exactly; raises :class:`BundleRefused`.

    The id is checked before the store is read. The file is read once, as a regular file of at most the draft
    store's bound; a file that cannot be read so is refused, and one whose SHA-256 is not the id, changed since it
    was saved, is refused too, never sent; the browser checks the same digest again. A revision that holds private
    text, a private key or a license token is refused, as an export of its strategy is, naming the pack format's
    own field that holds it when it can. Any state and any format downloads. Reads only.
    """

    if not _is_digest(revision_id):
        raise BundleRefused("revision_not_found")
    try:
        path = StrategyDraftService(Path(home)).revision_path(revision_id)
    except RevisionNotFound:
        raise BundleRefused("revision_not_found") from None
    raw = _read_regular_file(path, MAX_DRAFT_BYTES)
    if raw is None:
        raise BundleRefused("revision_unreadable")
    if hashlib.sha256(raw).hexdigest() != revision_id:
        raise BundleRefused("revision_changed")
    if _detect_secret(raw):
        raise BundleRefused("revision_holds_private_text")
    place = _text_private_place(raw.decode("utf-8", errors="replace"))
    if place is not None:
        where = f" in its {place} field" if place else ""
        raise BundleRefused(
            "revision_holds_private_text",
            (
                f"This saved revision holds a local path, credential or private note{where}, so it is not "
                "downloaded. Remove the path, credential or note in the editor, save, then export again."
            ),
        )
    return raw


def _stored_receipts(jobs: Any, identities: set[str]) -> list[dict]:
    """The stored research results whose receipt names one of ``identities``, each with the run record naming it."""

    if jobs is None or not identities:
        return []
    found: list[tuple[dict, dict | None]] = []
    for row in jobs.run_evidence():
        receipt = row.get("receipt") if isinstance(row, dict) else None
        if isinstance(receipt, dict) and receipt.get("pack_sha256") in identities:
            run = row.get("run")
            found.append((receipt, run if isinstance(run, dict) else None))
    # Results stored before M29.1 have no run record, so run_evidence does not list them.
    for job in jobs.list_jobs():
        if getattr(job, "kind", None) != JOB_KIND_RESEARCH_BACKTEST or getattr(job, "state", None) != (
            JOB_STATE_SUCCEEDED
        ):
            continue
        if jobs.run_for(job.id) is not None:
            continue
        result = jobs.result_for(job.id)
        receipt = result.get("legacy_receipt") if isinstance(result, dict) else None
        if isinstance(receipt, dict) and receipt.get("pack_sha256") in identities:
            found.append((receipt, None))

    entries: dict[tuple[str, str], dict] = {}
    for receipt, run in found:
        try:
            digest = receipt_canonical_sha256(receipt)
            if run is not None and run.get("receipt_canonical_sha256") != digest:
                run = None  # a run record that does not name this result does not travel with it
            run_digest = receipt_canonical_sha256(run) if run is not None else ""
            entry = {"receipt": receipt, "run": run}
            json.dumps(entry, allow_nan=False)
        except (TypeError, ValueError, RecursionError):
            continue
        if _too_deep(entry, MAX_JSON_DEPTH - 2):
            continue
        entries.setdefault((digest, run_digest), entry)
    # A result also listed with the run record that names it travels once, with that record.
    with_run = {digest for digest, run_digest in entries if run_digest}
    return [entries[key] for key in sorted(entries) if key[1] or key[0] not in with_run]


def export_bundle(home: Path, strategy_id: object, *, jobs: Any) -> bytes:
    """The bundle bytes of one owned strategy; raises :class:`BundleRefused`."""

    safe_id = safe_strategy_id(strategy_id)
    if safe_id is None:
        raise BundleRefused("invalid_strategy_id")
    store = StrategyDraftService(Path(home))
    rows = [row for row in store.list_owned_summaries() if row.get("strategy_id") == safe_id]
    if not rows:
        raise BundleRefused("strategy_not_found")
    if not any(row.get("pack_format") in ("spot", "spot_plan") for row in rows):
        raise BundleRefused("not_a_spot_strategy")

    revisions: list[dict] = []
    identities: set[str] = set()
    exported: set[str] = set()
    total = 0
    for row in rows:
        revision_id = row.get("revision_id")
        parent = row.get("parent_revision_id")
        if not _is_digest(revision_id) or (parent is not None and not _is_digest(parent)):
            continue
        if revision_id in exported:
            continue
        exported.add(revision_id)
        try:
            raw = store.canonical_bytes(revision_id)
            text = raw.decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        # Counted as each revision is read, so too many revisions or saved bytes are refused before any check below.
        total += len(raw)
        if len(revisions) == MAX_REVISIONS or len(raw) > MAX_REVISION_BYTES or total > MAX_BUNDLE_BYTES:
            raise BundleRefused("strategy_too_large")
        created_at = row.get("created_at")
        if not isinstance(created_at, str) or len(created_at) > MAX_CREATED_AT_CHARS:
            created_at = ""
        revisions.append(
            {
                "revision_id": revision_id,
                "parent_revision_id": parent,
                "created_at": created_at,
                "canonical_json": text,
            }
        )
    for item in revisions:
        try:
            pack = json.loads(item["canonical_json"])
        except (ValueError, RecursionError):
            continue
        if isinstance(pack, dict):
            if pack_format(pack) == "spot_plan" and pack_lint.check_document(pack):
                raise BundleRefused("unsafe_spot_plan")
            identities.add(receipt_pack_sha256(strip_editor(pack)))
    # After the checks above, so a nonportable 1.1 plan keeps its own refusal. The rows come newest first, so the
    # refusal names the newest revision that holds private text.
    for item in revisions:
        place = _text_private_place(item["canonical_json"])
        if place is not None:
            raise BundleRefused("holds_private_text", _revision_refusal(item["revision_id"], item["created_at"], place))
        if _private_string(item["created_at"]):
            raise BundleRefused("holds_private_text", _saved_date_refusal(item["revision_id"]))
    # After the checks above, which keep their own refusals: a revision whose file no longer holds the bytes its id
    # names is never exported under that id (ADR 0719).
    for item in revisions:
        if hashlib.sha256(item["canonical_json"].encode("utf-8")).hexdigest() != item["revision_id"]:
            raise BundleRefused("revision_changed", _changed_refusal(item["revision_id"], item["created_at"]))

    revisions.sort(key=lambda item: (item["created_at"], item["revision_id"]))
    by_id = {item["revision_id"]: item for item in revisions}
    lineage = [
        _Revision(index, item["revision_id"], item["parent_revision_id"], item["created_at"], "")
        for index, item in enumerate(revisions)
    ]
    try:
        _refuse_parent_cycles(lineage)
    except BundleRefused:
        # Only a hand-edited store loops; a file of it would be refused at import.
        raise BundleRefused("lineage_loops") from None
    ordered = [by_id[entry.revision_id] for entry in _parents_first(lineage)]
    receipts = _stored_receipts(jobs, identities)
    sizes = [len(_compact_bytes(entry)) for entry in receipts]
    if (
        len(receipts) > MAX_RECEIPTS
        or any(size > MAX_RECEIPT_BYTES for size in sizes)
        or total + sum(sizes) > MAX_BUNDLE_BYTES
    ):
        raise BundleRefused("strategy_too_large")
    if any(_private_place(entry) is not None for entry in receipts):
        raise BundleRefused("holds_private_text", _PRIVATE_RESULT_REFUSAL)
    bundle = {
        "bundle_schema": BUNDLE_SCHEMA,
        "strategy_id": safe_id,
        "revisions": ordered,
        "receipts": receipts,
    }
    body = (json.dumps(bundle, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")
    if len(body) > MAX_BUNDLE_BYTES:
        raise BundleRefused("strategy_too_large")
    # As the home export does: a file that would carry a private key or license token is never written.
    if _detect_secret(body):
        raise BundleRefused("secret_detected")
    return body
