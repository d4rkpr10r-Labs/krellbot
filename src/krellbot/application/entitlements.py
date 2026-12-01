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
* Settings' Trust & billing (``GET /api/v1/entitlements``): both.

The one reader outside it is the CLI diagnostics line,
``doctor._license_status``, which still calls ``license.read_cache``.

This module only reads. It writes nothing, refreshes nothing and opens no
socket. ``license.py`` keeps the signature check and the cache writer;
``checkout`` keeps the SKU writers. No license key is ever read here: the
license cache holds only ``status``, ``period_end`` and ``grace_until``.

Lapse (roadmap decision 10, D10 in M28). An expiry and a missing cache reach
the tick through the license cache:

* packs from the paid catalogue open no new position once
  ``license.entries_allowed`` is false: after the grace date last verified
  here, for any status other than ``active`` or ``past_due``, or when no
  verified cache exists;
* the gate holds entries only. Exits and protective stops in the tick never
  consult it, and export and diagnostics never read this module;
* nothing is force-closed.

A refund does not reach the tick. It removes the SKU entitlement and leaves
the license cache as it was, so a refunded pack that is already armed keeps
opening new positions until the license lapses.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from krellbot import catalog as kb_catalog
from krellbot import license as kb_license

_SKU_ENTITLEMENTS_FILENAME = "sku-entitlements.json"

# License cache statuses reported as-is; anything else reads ``other``.
LICENSE_STATUSES: frozenset[str] = frozenset({"active", "past_due", "lapsed", "dead", "revoked"})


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
    """Read the license cache once for a tick's entry decisions."""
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


def _license_int(value: object) -> int | None:
    """Parse a cache timestamp the way ``license.entries_allowed`` does, or None."""
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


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


def snapshot(home: Path, *, now: float) -> EntitlementSnapshot:
    """Read both records once: the license cache and the SKU entitlements.

    ``status`` is ``missing`` without a readable cache, the cached status
    when it is a known one, and ``other`` otherwise. The entry answer is
    the tick gate's own (``license.entries_allowed``).
    """
    home = Path(home)
    cache = kb_license.read_cache(home)
    if cache is None:
        status = "missing"
    else:
        raw_status = cache.get("status")
        status = raw_status if isinstance(raw_status, str) and raw_status in LICENSE_STATUSES else "other"
    gated = license_gated_packs(home)
    license_state = LicenseState(
        status=status,
        period_end=None if cache is None else _license_int(cache.get("period_end")),
        grace_until=None if cache is None else _license_int(cache.get("grace_until")),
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
    "LicenseState",
    "entry_gate",
    "has_sku_entitlement",
    "license_gated_packs",
    "read_sku_entitlements",
    "sku_entitlements_path",
    "snapshot",
]
