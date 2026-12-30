"""One local read service for commercial entitlements (ADR 0002).

Two records on this computer hold commercial entitlement state:

* the license cache, ``<home>/catalog/license-cache.json``. ``license.refresh``
  writes it only from a payload whose ed25519 signature verified. It decides
  whether packs installed from the paid catalogue may open new positions
  (``license.entries_allowed``).
* the SKU entitlements, ``<home>/catalog/sku-entitlements.json``. Checkout
  adds a SKU and a refund removes it. They decide whether a paid catalogue
  entry may install.

These readers go through this module, each for the record it needs:

* the tick's entry gate (``run.tick``): the license cache, and the content of
  the packs installed from the paid catalogue (the files behind
  ``license_gated_packs``, the list Settings shows). It never reads the SKU
  record;
* paid install (``pack_library.install_from_catalogue``): the SKU record only;
* the Packs view's entitlement lists (checkout and refund outcomes, through
  ``checkout.read_entitlements``): the SKU record only;
* Settings' Trust & billing (``GET /api/v1/entitlements``): both;
* Operations alerts (``alerts.collect``): only whether the license cache
  file is broken (``license_cache_fault``). The diagnostic Operations
  section collects alerts without that source, so it reads neither record.

The CLI diagnostics line reads only the cache and uses the same status
labels as Settings. It never lists installed packs or SKU entitlements.

This module only reads. It writes nothing, refreshes nothing and opens no
socket. ``license.py`` keeps the signature check and the cache writer;
``checkout`` keeps the SKU writers. No license key is ever read here: the
license cache holds only ``status``, ``period_end`` and ``grace_until``.

Lapse (roadmap decision 10, D10 in M28). An expiry, a missing cache and a
broken one reach the tick through the license cache:

* packs from the paid catalogue open no new position once
  ``license.entries_allowed`` is false: after the grace date last verified
  here, for any status other than ``active`` or ``past_due``, or when no
  verified cache exists. A cache file that cannot be read as one
  (``license.cache_broken``: not a regular file, unopenable, too large, not
  UTF-8 JSON, not an object, or without a whole-number grace date) is read
  as no license, never as more, and Operations names it;
* the gate holds entries only. Exits and protective stops in the tick never
  consult it. Export and diagnostics never read this module: home export
  copies the cache file as it copies any other and never judges it, and the
  diagnostic report and the diagnostic Operations section never open it.
  Operations alerts ask it only whether the cache file is broken, which
  never raises and decides nothing;
* nothing is force-closed.

Which runs the gate judges. ``license_activation.install_catalog`` installs
each pack the license lane returns as ``packs/catalog/<id>.json``; nothing
else in the engine installs there. The installed paid files are the ones
``license_gated_packs`` lists by name for Settings: every ``*.json`` file in
``packs/``, ``packs/community/`` or ``packs/catalog/`` that resolves into
``packs/catalog/`` (``catalog.requires_license_for``, which also leaves out
paths through the in-repo test fixtures), symlinks included, whether or not
it holds a pack. An arm is judged when

1. its record says ``requires_license``; or
2. its armed file resolves into ``packs/catalog/`` (the same test); or
3. its armed file resolves into neither ``packs/catalog/`` nor
   ``packs/community/`` (a draft, an agent's snapshot, a copy elsewhere, a
   missing file, or a path that cannot be resolved), and the pack the tick
   loaded from it has the canonical JSON of an installed paid file: the
   top-level ``editor`` key dropped, keys sorted, ``(",", ":")`` separators,
   UTF-8, the form the draft store hashes for a revision id
   (``strategy._canonical_bytes``).

The record decides first and the file's place next, so a pack's content never
clears a run that rules 1 and 2 judge, and a file that resolves into
``packs/community/`` is never judged by its content. So an installed paid
pack, or an unchanged copy of it, is judged, paper or live, however it was
armed: the installed file by name or path, a saved draft of it (the
workstation's Run and live arm address drafts, which keep the pack's
content), an agent's snapshot, a copy outside ``packs/community/`` under any
file name, and an arm record an older build wrote without
``requires_license``. An edited copy is not, nor one renamed to another pack
id, nor a pack the person wrote under an installed paid pack's id, nor a copy
in ``packs/community/`` (or one that resolves there) whose record has no flag:
a pack with other content is not the paid pack, and packs the person writes
and community packs are never gated (ADR 0002). The gate is not copy
protection.

Rule 3 matches only packs with content. An armed file the tick cannot read
loads as ``{}``, and no installed file gives a digest for an object that
holds nothing, or nothing but ``editor``, nor for a file that cannot be read,
decoded as UTF-8, parsed as a JSON object or serialised. An armed pack that
is not a JSON object or cannot be serialised is not judged by rule 3.

An arm's positive ``requires_license`` flag is durable. New arms can also
establish it from an exact match against a reverified paid install or a
signed public catalogue identity. For legacy arms, the same proof has to match the
exact bytes named by the saved arm's raw digest before the tick records
the flag. An unsigned match may hold entries for the current tick under
the existing installed-file rule, but it cannot create durable evidence.
The absence of signed evidence does not establish that a legacy copy is free.

The gate reads each installed paid file once a tick. It uses the tick's
pack for the entry decision. Backfill separately checks an unflagged arm's
saved revision against its recorded raw digest, with the same read bound.
It opens each installed file
without waiting and reads it only when the open handle is a regular file of
at most ``INSTALLED_PACK_MAX_BYTES`` (1 MiB), and then no more than one byte
past that. A FIFO, a directory or a device named ``*.json`` is never read,
and neither it nor a larger file gives a digest.

An error while listing any of the three folders (``OSError``, ``ValueError``
or ``RuntimeError``, such as the ``PermissionError`` ``Path.is_dir`` raises
when ``packs/`` cannot be searched) drops every installed digest for that
tick: runs that rules 1 and 2 judge stay judged, and no other pack is held
for a fault that is not the license's. A folder that can be found but not
read raises nothing: ``Path.glob`` skips it on Python 3.10 to 3.13, so its
files are simply missing for that tick, with nothing to tell. The cache and
the digests are read once per tick, before the tick's first venue call.

A refund reaches the tick only through the license cache, once a verified
refresh writes it here. In this build only a redeem refreshes the cache
(``license_activation.redeem``, from the workstation's activation and the
CLI's ``setup``); refreshing on its own is M46.B4. A refresh can write any
signed status: the store revokes the license on a full refund, and once a
refresh writes ``revoked`` (or any status other than ``active`` or
``past_due``), the next tick holds the runs this gate judges. Until a refresh
does, the cache keeps the status it last verified, and a refunded pack's
runs keep opening new positions until the grace date last verified here
passes. The in-app refund (``checkout.request_refund``) never changes the
license cache: it removes the SKU entitlement, the purchased catalogue row
and the claim cache, so on its own it stops no new entry.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import stat
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from krellbot import catalog as kb_catalog
from krellbot import license as kb_license

if TYPE_CHECKING:
    from krellbot.config import ArmedPack

_SKU_ENTITLEMENTS_FILENAME = "sku-entitlements.json"

# License cache statuses reported as-is; anything else reads ``other``.
LICENSE_STATUSES: frozenset[str] = frozenset({"active", "past_due", "lapsed", "dead", "revoked"})

# The license dates Settings is given, in epoch seconds: 0001-01-01 00:00:00
# to 9999-12-31 23:59:59 UTC, the years the workstation prints as four
# digits. The gate honours any whole-number date; outside these the snapshot
# reports no date rather than one the workstation cannot print.
_FIRST_SHOWN_DATE = -62_135_596_800
_LAST_SHOWN_DATE = 253_402_300_799

# The largest installed paid pack file the gate reads, in bytes: the bound the
# agent tools put on a pack file (``agent.core.MAX_PACK_BYTES``). The packs
# this build ships are under 1 KB (the paid launch pack is 583 bytes, the
# largest 763), and the pack schema bounds no size: its condition lists and
# indicators can grow without limit. A larger file gives no digest and is
# never read past this.
INSTALLED_PACK_MAX_BYTES = 1024 * 1024

# Open an installed file as ``license`` opens its cache: without waiting on a
# FIFO or taking a terminal, and reading its bytes as they are on Windows.
# Flags a platform lacks are left out.
_INSTALLED_OPEN_FLAGS = (
    os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_NOCTTY", 0) | getattr(os, "O_BINARY", 0)
)


def sku_entitlements_path(home: Path) -> Path:
    """Return the on-disk path of the local SKU entitlements record."""
    return Path(home) / "catalog" / _SKU_ENTITLEMENTS_FILENAME


class EntryGate:
    """The tick's entry gate: the license cache and the installed paid packs' content, read once for one tick."""

    __slots__ = ("_cache", "_home", "_now", "_paid_digests", "_verified_paid")

    def __init__(self, cache: dict | None, now: float, *, home: Path, paid_digests: Iterable[str]) -> None:
        self._cache = cache
        self._now = now
        self._home = Path(home)
        self._paid_digests = frozenset(paid_digests)
        self._verified_paid = verified_paid_packs(home)

    def blocks_entries(self, requires_license: bool) -> bool:
        """True when the license holds the new entries of a run that needs it.

        A run that does not need a license never evaluates the cache or the
        clock. Exits and stops are not gated here.
        """
        return requires_license and not kb_license.entries_allowed(self._cache, now=int(self._now))

    def blocks_arm(self, armed: ArmedPack, pack: object) -> bool:
        """True when the license holds this arm's new entries.

        ``pack`` is the pack the tick loaded for this arm
        (``run.armed_pack_dict``, ``{}`` when it could not read the armed
        file). The arm needs a license when ``runs_paid_catalogue_pack``
        judges it a run of a pack installed from the paid catalogue.
        """
        return self.blocks_entries(self.runs_paid_catalogue_pack(armed, pack))

    def runs_paid_catalogue_pack(self, armed: ArmedPack, pack: object) -> bool:
        """True when ``armed`` is judged a run of a pack installed from the paid catalogue.

        In this order: its record says ``requires_license``; its armed file
        resolves into ``packs/catalog/`` (True) or ``packs/community/``
        (False); otherwise compare the pack against verified paid identities
        and the canonical content of installed paid files read at tick start.
        Never raises.
        """
        if armed.requires_license:
            return True
        paid = _paid_by_location(armed.pack_path, self._home)
        if paid is not None:
            return paid
        if matches_verified_paid_pack(pack, self._verified_paid):
            return True
        digest = _content_digest(pack)
        return digest is not None and digest in self._paid_digests

    def can_backfill(self, armed: ArmedPack, kept_copy: Path | None) -> bool:
        """Corroborate the exact revision saved in the record before promoting its flag."""
        if not self._verified_paid or _paid_by_location(armed.pack_path, self._home) is False:
            return False
        for path in (Path(armed.pack_path), kept_copy):
            if path is None:
                continue
            raw = _read_installed_file(path)
            if raw is None or hashlib.sha256(raw).hexdigest() != armed.pack_sha256:
                continue
            return matches_verified_paid_pack(pack_from_bytes(raw), self._verified_paid)
        return False


def _paid_by_location(pack_path: str, home: Path) -> bool | None:
    """Where the armed file resolves, for the path as the tick reads it.

    True when it resolves into ``packs/catalog/``
    (``catalog.requires_license_for``), False when it resolves into
    ``packs/community/``, and None when it resolves into neither or cannot
    be resolved: an unusable name (``ValueError``), an ``OSError``, or a
    symlink loop, which ``Path.resolve`` raises as ``RuntimeError`` on
    Python 3.10 to 3.12.
    """
    try:
        path = Path(pack_path)
        if kb_catalog.requires_license_for(path, home):
            return True
        if kb_catalog.is_community(path, home):
            return False
    except (OSError, ValueError, RuntimeError):
        return None
    return None


def _canonical_pack_bytes(pack: dict) -> bytes:
    """``pack`` as the draft store hashes it: ``strategy._canonical_bytes``, line for line.

    The top-level ``editor`` key (layout state) is dropped; the rest is JSON
    with sorted keys, ``(",", ":")`` separators and ``json.dumps``' other
    defaults (ASCII escapes, ``NaN`` and ``Infinity`` written as such),
    encoded as UTF-8. It is not imported, so the tick does not load the
    draft store.
    """
    cleaned = {k: v for k, v in pack.items() if k != "editor"}
    return json.dumps(cleaned, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _content_digest(pack: object) -> str | None:
    """The SHA-256 of ``pack``'s canonical JSON (a draft's revision id), or None.

    None when ``pack`` is not a JSON object or cannot be serialised. Never
    raises.
    """
    if not isinstance(pack, dict):
        return None
    try:
        canonical = _canonical_pack_bytes(pack)
    except (TypeError, ValueError, RecursionError):
        return None
    return hashlib.sha256(canonical).hexdigest()


def _read_installed_file(path: Path) -> bytes | None:
    """The bytes of an installed file, read once; None when it is not a regular file of at most ``INSTALLED_PACK_MAX_BYTES``.

    Skip an oversized or non-regular file without opening it. A path can
    change after that check, so open without waiting, recheck the handle
    and read at most one byte past the limit in case the file grows again.
    None too when the path cannot be checked, opened or read.
    """
    try:
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > INSTALLED_PACK_MAX_BYTES:
            return None
        fd = os.open(path, _INSTALLED_OPEN_FLAGS)
    except (OSError, ValueError):
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > INSTALLED_PACK_MAX_BYTES:
            return None
        chunks: list[bytes] = []
        size = 0
        # One byte past the limit shows a file that grew after the check.
        while size <= INSTALLED_PACK_MAX_BYTES:
            chunk = os.read(fd, INSTALLED_PACK_MAX_BYTES + 1 - size)
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
    except OSError:
        return None
    finally:
        with contextlib.suppress(OSError):
            os.close(fd)
    if size > INSTALLED_PACK_MAX_BYTES:
        return None
    return b"".join(chunks)


def pack_from_bytes(raw: bytes) -> dict | None:
    try:
        pack = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        return None
    return pack if isinstance(pack, dict) else None


def _stored_envelope(path: Path) -> tuple[bytes, str] | None:
    raw = _read_installed_file(path)
    kept = pack_from_bytes(raw) if raw is not None else None
    if kept is None or kept.get("schema_version") != "1":
        return None
    payload, sig = kept.get("payload"), kept.get("sig")
    if not isinstance(payload, str) or not isinstance(sig, str):
        return None
    try:
        return payload.encode("utf-8"), sig
    except UnicodeError:
        return None


def verified_paid_packs(home: Path) -> frozenset[tuple[str, str]]:
    """Read positive paid identity claims from currently verified catalogue or install envelopes."""
    from collections import Counter

    from krellbot.application.license_activation import paid_install_envelope_path, paid_install_packs
    from krellbot.application.pack_library import catalogue_envelope_path
    from krellbot.strategy_ir.v1 import strip_editor

    identities: set[tuple[str, str]] = set()
    free: set[tuple[str, str]] = set()
    catalogue = _stored_envelope(catalogue_envelope_path(home))
    if catalogue is not None:
        try:
            rows = kb_license.verify_catalogue(*catalogue)["packs"]
        except (OSError, TypeError, ValueError, RecursionError):
            rows = []
        counts = Counter((row["id"], row.get("pack_sha256")) for row in rows)
        free = {
            (row["id"], digest)
            for row in rows
            if row["tier"] == "free" and (digest := row.get("pack_sha256")) is not None
        }
        identities.update(
            (row["id"], digest)
            for row in rows
            if row["tier"] == "paid"
            and (digest := row.get("pack_sha256")) is not None
            and counts[row["id"], digest] == 1
        )
    installed = _stored_envelope(paid_install_envelope_path(home))
    if installed is not None:
        try:
            packs = paid_install_packs(kb_license.verify_signed(*installed))
        except (OSError, TypeError, ValueError, RecursionError):
            packs = []
        identities.update(
            (pack["id"], digest)
            for pack in packs
            if isinstance(pack.get("id"), str)
            and pack.get("schema_version") == 1
            and (digest := _content_digest(strip_editor(pack))) is not None
        )
    return frozenset(identities - free)


def paid_pack_identity(pack: object) -> tuple[str, str] | None:
    """The id and canonical receipt hash used to compare verified paid revisions."""
    if not isinstance(pack, dict) or not isinstance(pack.get("id"), str):
        return None
    from krellbot.strategy_ir.v1 import strip_editor

    digest = _content_digest(strip_editor(pack))
    return (pack["id"], digest) if digest is not None else None


def matches_verified_paid_pack(pack: object, identities: frozenset[tuple[str, str]]) -> bool:
    return bool(identities) and paid_pack_identity(pack) in identities


def _installed_digest(path: Path) -> str | None:
    """The digest of an installed paid file's content, parsed as the tick parses an armed file.

    The file is read once by ``_read_installed_file`` and parsed as UTF-8
    JSON. None for a path that is not a regular file of at most
    ``INSTALLED_PACK_MAX_BYTES`` or cannot be read, and for content that is
    not UTF-8, does not parse as a JSON object, holds nothing but ``editor``,
    or cannot be serialised. So no installed file gives the digest of ``{}``,
    which is what an armed file the tick cannot read loads as. Never raises.
    """
    raw = _read_installed_file(path)
    if raw is None:
        return None
    try:
        pack = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        # ``UnicodeDecodeError`` and ``JSONDecodeError`` are ``ValueError``s,
        # as is an integer longer than Python's digit limit; nesting deeper
        # than the parser's stack is a ``RecursionError``.
        return None
    if not isinstance(pack, dict) or set(pack) <= {"editor"}:
        return None
    return _content_digest(pack)


def _installed_paid_digests(home: Path) -> frozenset[str]:
    """The digests of the files ``license_gated_packs`` lists, or none when listing any of its three folders raises.

    One digest per file with content, whatever order the folders list in.
    """
    try:
        files = _license_gated_files(home)
    except (OSError, ValueError, RuntimeError):
        return frozenset()
    digests = (_installed_digest(path) for path in files)
    return frozenset(digest for digest in digests if digest is not None)


def entry_gate(home: Path, *, now: float) -> EntryGate:
    """Read, once for a tick's entry decisions, the license cache and the installed paid packs' content.

    It never raises for either, and never waits on a FIFO: a cache that cannot
    be read as one holds paid entries, as no cache does; an installed paid
    file that is not a regular file of at most ``INSTALLED_PACK_MAX_BYTES``
    or cannot be read gives no digest, and an error while listing the folders
    gives none for this tick.
    """
    home = Path(home)
    return EntryGate(kb_license.read_cache(home), now, home=home, paid_digests=_installed_paid_digests(home))


def read_sku_entitlements(home: Path) -> list[str]:
    """Return entitled SKU ids in stable sorted order, or [] when absent."""
    path = sku_entitlements_path(home)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return []
    if not isinstance(data, dict):
        return []
    skus = data.get("skus")
    if not isinstance(skus, list):
        return []
    out: list[str] = []
    for item in skus:
        if isinstance(item, str) and item and item not in out:
            out.append(item)
    return sorted(out)


def has_sku_entitlement(home: Path, sku: str) -> bool:
    """True when ``sku`` is recorded in the local SKU entitlements."""
    from krellbot.application.pack_library import InstallRefused, _safe_pack_id_segment

    try:
        safe = _safe_pack_id_segment(sku)
    except InstallRefused:
        return False
    return safe in set(read_sku_entitlements(home))


def _license_gated_files(home: Path) -> list[Path]:
    """Every ``*.json`` file in ``packs/``, ``packs/community/`` and ``packs/catalog/`` that resolves into ``packs/catalog/``.

    Folder by folder, each in sorted order. Raises what listing them raises.
    """
    home = Path(home)
    files: list[Path] = []
    for root in (home / "packs", home / "packs" / "community", home / "packs" / "catalog"):
        if not root.is_dir():
            continue
        for path in sorted(root.glob("*.json")):
            if path.is_file() and kb_catalog.requires_license_for(path, home):
                files.append(path)
    return files


def license_gated_packs(home: Path) -> list[str]:
    """Return the installed pack ids whose new entries the license gates."""
    return sorted({path.stem for path in _license_gated_files(home)})


@dataclass(frozen=True)
class LicenseCacheFault:
    """A license cache file the tick cannot read, and so reads as no license."""

    # The file's path under the home: ``catalog/license-cache.json``.
    file: str
    # When the file last changed, in epoch seconds; None when that cannot be read.
    changed_at: int | None


def license_cache_fault(home: Path) -> LicenseCacheFault | None:
    """Name the license cache file when it is broken, else return None.

    Broken is ``license.cache_broken``: a path that is not a regular file or
    cannot be opened, a file too large, not UTF-8 JSON or not an object, or
    an object without a whole-number ``grace_until``. A missing cache is not
    a fault, nor is any status. Never raises and never waits on a special
    file; it reads the file and its time and changes nothing.
    """
    home = Path(home)
    if not kb_license.cache_broken(home):
        return None
    path = kb_license.cache_path(home)
    try:
        changed_at: int | None = int(os.stat(path).st_mtime)
    except (OSError, ValueError, OverflowError):
        changed_at = None
    return LicenseCacheFault(file=path.relative_to(home).as_posix(), changed_at=changed_at)


@dataclass(frozen=True)
class LicenseState:
    """The license cache as the tick gate reads it."""

    status: str
    period_end: int | None
    grace_until: int | None
    paid_catalogue_entries_allowed: bool


@dataclass(frozen=True)
class EntitlementSnapshot:
    """Both entitlement records, read together."""

    license: LicenseState
    license_gated_packs: tuple[str, ...]
    sku_entitlements: tuple[str, ...]


def _shown_date(value: object) -> int | None:
    """``value`` when it is a whole-number date Settings can print, else None."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if _FIRST_SHOWN_DATE <= value <= _LAST_SHOWN_DATE else None


def _reported_status(cache: dict | None) -> str:
    """Only recognized labels from a cache the entry gate can read are displayable."""
    if cache is None:
        return "missing"
    if not kb_license.well_formed(cache):
        return "other"
    status = cache.get("status")
    return status if isinstance(status, str) and status in LICENSE_STATUSES else "other"


def license_status(home: Path) -> str:
    """Read the diagnostic label without inspecting packs or SKU entitlements."""
    return _reported_status(kb_license.read_cache(home))


def snapshot(home: Path, *, now: float) -> EntitlementSnapshot:
    """Read both records once: the license cache and the SKU entitlements.

    ``status`` is ``missing`` without a readable cache, the cached status
    when it is a known one, and ``other`` otherwise, whatever its type. A
    cache without the shape the gate reads (``license.well_formed``) is
    ``other`` with no dates: the gate reads it as no license. A date is
    reported only as a whole number of seconds from year 1 to year 9999
    UTC; any other value, however the gate reads it, is reported as no date.
    The entry answer is the tick gate's own (``license.entries_allowed``).
    """
    home = Path(home)
    cache = kb_license.read_cache(home)
    period_end: int | None = None
    grace_until: int | None = None
    status = _reported_status(cache)
    if kb_license.well_formed(cache):
        period_end, grace_until = _shown_date(cache.get("period_end")), _shown_date(cache["grace_until"])
    gated = license_gated_packs(home)
    license_state = LicenseState(
        status=status,
        period_end=period_end,
        grace_until=grace_until,
        paid_catalogue_entries_allowed=kb_license.entries_allowed(cache, now=int(now)),
    )
    return EntitlementSnapshot(
        license=license_state,
        license_gated_packs=tuple(gated),
        sku_entitlements=tuple(read_sku_entitlements(home)),
    )


__all__ = [
    "LICENSE_STATUSES",
    "EntitlementSnapshot",
    "EntryGate",
    "LicenseCacheFault",
    "LicenseState",
    "entry_gate",
    "has_sku_entitlement",
    "license_cache_fault",
    "license_gated_packs",
    "license_status",
    "read_sku_entitlements",
    "sku_entitlements_path",
    "snapshot",
]
