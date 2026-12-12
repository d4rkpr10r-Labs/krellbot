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

* the tick's entry gate (``run.tick``): the license cache only;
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

A refund does not reach the tick. It removes the SKU entitlement and leaves
the license cache as it was, so a refunded pack that is already armed keeps
opening new positions until the license lapses.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from krellbot import catalog as kb_catalog
from krellbot import license as kb_license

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
    """The tick's entry gate: the license cache as read once for one tick."""

    __slots__ = ("_cache", "_now")

    def __init__(self, cache: dict | None, now: float) -> None:
        self._cache = cache
        self._now = now

    def blocks_entries(self, requires_license: bool) -> bool:
        """True when the license holds this arm's new entries.

        Only an arm whose record requires a license (a pack installed from
        the paid catalogue) is judged, so a free pack never evaluates the
        cache or the clock. Exits and stops are not gated here.
        """
        return requires_license and not kb_license.entries_allowed(self._cache, now=int(self._now))


def entry_gate(home: Path, *, now: float) -> EntryGate:
    """Read the license cache once for a tick's entry decisions.

    It never raises: a cache that cannot be read as one holds paid entries,
    as no cache does.
    """
    return EntryGate(kb_license.read_cache(home), now)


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
