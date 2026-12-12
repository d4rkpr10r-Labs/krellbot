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

* the tick's entry gate (``run.tick``): the license cache, and the ids of the
  packs installed from the paid catalogue (``license_gated_packs``, the list
  Settings shows). It never reads the SKU record;
* paid install (``pack_library.install_from_catalogue``): the SKU record only;
* the Packs view's entitlement lists (checkout and refund outcomes, through
  ``checkout.read_entitlements``): the SKU record only;
* Settings' Trust & billing (``GET /api/v1/entitlements``): both;
* Operations alerts (``alerts.collect``): only whether the license cache
  file is broken (``license_cache_fault``). The diagnostic Operations
  section collects alerts without that source, so it reads neither record.

The one reader outside it is the CLI diagnostics line,
``doctor._license_status``, which still calls ``license.read_cache``.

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

Which runs the gate judges. A pack installed from the paid catalogue is the
file ``packs/catalog/<id>.json`` that ``license_activation.install_catalog``
writes. The gate judges every run of it, paper or live, however it was armed:
the installed file by name or path, a saved draft of it (the workstation's
Run and live arm address drafts), an agent's snapshot of either, a copy of
the file anywhere but ``packs/community/``, and an arm record an older build
wrote without ``requires_license``. An arm is judged when

1. its record says ``requires_license``; or
2. its armed file lives under ``packs/catalog/``; or
3. where its armed file lives says nothing of its origin (a draft, a
   snapshot, a copy), and its pack id is the id of an installed paid pack.

A file under ``packs/community/`` is never judged by its id, and nor is any
pack whose id no installed paid pack has. A pack the person wrote under an
installed paid pack's id is judged as that pack: the tick cannot tell it from
an edited copy, so it fails closed, for new entries only. A ``packs/catalog/``
folder that cannot be listed gives no ids for that tick: runs that 1 or 2
judge stay judged, and no other pack is held for a fault that is not the
license's. The ids are read once, with the cache, before the tick's first
venue call.

A refund reaches the tick through the license. The store revokes the license
on a full refund, and the next verified refresh writes ``revoked`` here,
which holds every run of the refunded pack. The in-app refund
(``checkout.request_refund``) removes the SKU entitlement only and leaves
the license cache as it was, so under a license that still covers it a
refunded pack keeps opening new positions until the license lapses.
"""

from __future__ import annotations

import json
import os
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


def sku_entitlements_path(home: Path) -> Path:
    """Return the on-disk path of the local SKU entitlements record."""
    return Path(home) / "catalog" / _SKU_ENTITLEMENTS_FILENAME


class EntryGate:
    """The tick's entry gate: the license cache and the installed paid packs, read once for one tick."""

    __slots__ = ("_cache", "_home", "_now", "_paid_pack_ids")

    def __init__(self, cache: dict | None, now: float, *, home: Path, paid_pack_ids: Iterable[str]) -> None:
        self._cache = cache
        self._now = now
        self._home = Path(home)
        self._paid_pack_ids = frozenset(paid_pack_ids)

    def blocks_entries(self, requires_license: bool) -> bool:
        """True when the license holds the new entries of a run that needs it.

        A run that does not need a license never evaluates the cache or the
        clock. Exits and stops are not gated here.
        """
        return requires_license and not kb_license.entries_allowed(self._cache, now=int(self._now))

    def blocks_arm(self, armed: ArmedPack) -> bool:
        """True when the license holds this arm's new entries.

        The arm needs a license when it runs a pack installed from the paid
        catalogue, however it was armed (``runs_paid_catalogue_pack``).
        """
        return self.blocks_entries(self.runs_paid_catalogue_pack(armed))

    def runs_paid_catalogue_pack(self, armed: ArmedPack) -> bool:
        """True when ``armed`` runs a pack installed from the paid catalogue.

        Its record says so, its armed file lives under ``packs/catalog/``, or
        its armed file's location says nothing of its origin and its pack id
        is an installed paid pack's id. Never raises.
        """
        if armed.requires_license:
            return True
        paid = _paid_by_location(armed.pack_path, self._home)
        if paid is not None:
            return paid
        return armed.pack_id in self._paid_pack_ids


def _paid_by_location(pack_path: str, home: Path) -> bool | None:
    """What the armed file's location says of its origin, for the path the tick reads.

    True under ``packs/catalog/`` (``catalog.requires_license_for``), False
    under ``packs/community/``, and None when it says neither or the path
    cannot be resolved.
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


def _installed_paid_pack_ids(home: Path) -> frozenset[str]:
    """The ids ``license_gated_packs`` lists, or none when its folders cannot be listed."""
    try:
        return frozenset(license_gated_packs(home))
    except (OSError, ValueError, RuntimeError):
        return frozenset()


def entry_gate(home: Path, *, now: float) -> EntryGate:
    """Read, once for a tick's entry decisions, the license cache and the installed paid packs.

    It never raises for either: a cache that cannot be read as one holds paid
    entries, as no cache does, and folders that cannot be listed give no
    installed ids for this tick.
    """
    home = Path(home)
    return EntryGate(kb_license.read_cache(home), now, home=home, paid_pack_ids=_installed_paid_pack_ids(home))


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


def license_gated_packs(home: Path) -> list[str]:
    """Return the installed pack ids whose new entries the license gates."""
    home = Path(home)
    gated: list[str] = []
    for root in (home / "packs", home / "packs" / "community", home / "packs" / "catalog"):
        if not root.is_dir():
            continue
        for path in sorted(root.glob("*.json")):
            if path.is_file() and kb_catalog.requires_license_for(path, home) and path.stem not in gated:
                gated.append(path.stem)
    return sorted(gated)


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
    if cache is None:
        status = "missing"
    elif not kb_license.well_formed(cache):
        status = "other"
    else:
        raw_status = cache.get("status")
        status = raw_status if isinstance(raw_status, str) and raw_status in LICENSE_STATUSES else "other"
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
    "read_sku_entitlements",
    "sku_entitlements_path",
    "snapshot",
]
