"""Pack library listing and update (application service).

``list_installed(home)`` returns every installed or known pack classified
into one of five lifecycle buckets by :mod:`krellbot.application.packs`.

``update_pack(home, pack_id, new_version)`` refuses when the deployed
record's ``revision_id`` differs from the installed record's
``revision_id``. A refusal is a typed exception (``UpdateRefused``)
carrying a stable ``code`` and the two revision ids; no byte on disk is
changed when the refusal fires.

``list_catalogue(home)`` returns the last verified signed catalogue
metadata (free + paid entries) from the local cache. ``refresh_catalogue``
fetches and verifies a fresh signed envelope through the license
activation transport before rewriting that cache, and keeps the envelope
itself beside it (``catalogue_envelope_path``). ``browse_catalogue`` is
what the Packs browser reads: the store's verified answer, or, for any
other answer, the kept envelope's catalogue marked stale, only when it
verifies again with the keys the engine trusts now and lists exactly what
the cache lists.

``install_from_catalogue(home, pack_id)`` one-click installs a free
catalogue entry by writing a ``download_pending`` marker (with version
and permissions from the verified catalogue). Paid entries are refused
until activation redeem (M5.3) establishes entitlement. Already-local
packs return their existing classifier row without rewriting state.

There is no ``rollback_pack`` helper and no
``POST /api/v1/packs/rollback`` until a prior-revision store exists
(M5.4): list rows may still carry read-only ``rollback_ref`` metadata,
but install never claims a rollback action.

Lifecycle sidecar writers (production install/arm paths):

  * ``install_from_catalogue`` → ``*.download_pending.json``
  * ``mark_configured`` → ``*.configured.json`` (pack file present;
    used after disarm demotion and by install helpers that leave a
    pack ready but not armed)
  * ``mark_deployed`` → ``*.deployed.json`` (paper arm of a library
    pack under ``<home>/packs/``)
  * ``demote_deployed_to_configured`` → drop deployed, write configured
    (paper disarm of a library pack)

``list_installed`` / ``update_pack`` / ``install_from_catalogue`` /
marker writers read local metadata only; no network call is made.
``refresh_catalogue`` and ``browse_catalogue`` are the network path and
always take an injectable transport in tests.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from krellbot import journal
from krellbot import license as kb_license
from krellbot import paths as kb_paths
from krellbot.application import packs as app_packs

_LOG = logging.getLogger(__name__)

_EMPTY_CATALOGUE: dict[str, Any] = {
    "catalogue_version": "0",
    "packs": [],
}

# The store's signed catalogue envelope, kept beside the closed cache.
_CATALOGUE_ENVELOPE_FILENAME = "catalogue-envelope.json"
_CATALOGUE_ENVELOPE_SCHEMA = "1"

# Closed pack id shape for path construction — no separators or traversal.
_SAFE_PACK_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")


def _safe_pack_id_segment(pack_id: str) -> str:
    """Return a single path-segment pack id, or raise InstallRefused.

    Uses ``os.path.basename`` (CodeQL-recognized sanitizer) so directory
    components never reach a path expression, matching
    ``api.app._client_pack_basename``.
    """
    if not isinstance(pack_id, str) or not pack_id.strip():
        raise InstallRefused("invalid_request", "pack_id is required")
    raw = pack_id.strip()
    # CodeQL-recognized sanitizer: basename strips directory components.
    name = os.path.basename(raw)
    windows_drive = len(name) >= 2 and name[1] == ":" and name[0].isalpha()
    if (
        not name
        or name != raw
        or os.path.basename(name) != name
        or name in {".", ".."}
        or "/" in raw
        or "\\" in raw
        or "\x00" in raw
        or windows_drive
        or not _SAFE_PACK_ID.fullmatch(name)
    ):
        raise InstallRefused("invalid_request", "pack_id is required")
    return name


class InstallRefused(Exception):
    """``install_from_catalogue`` refused without changing any byte.

    The ``code`` attribute is one of:

      * ``"pack_not_found"`` — ``pack_id`` is absent from the verified
        catalogue cache.
      * ``"activation_required"`` — the entry is paid and local
        entitlement has not been established.
      * ``"invalid_request"`` — ``pack_id`` is missing or empty.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class UpdateRefused(Exception):
    """``update_pack`` refused the request without changing any byte.

    The ``code`` attribute is one of:

      * ``"deployed_revision_mismatch"`` — the deployed record's
        ``revision_id`` does not match the installed record's
        ``revision_id``. Carries ``deployed_revision_id`` and
        ``installed_revision_id`` attributes so the caller can
        render the rollback affordance deterministically.
      * ``"pack_not_found"`` — no installed pack file exists for the
        given ``pack_id``.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        deployed_revision_id: str | None = None,
        installed_revision_id: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.deployed_revision_id = deployed_revision_id
        self.installed_revision_id = installed_revision_id


def _read_one(path: Path) -> dict | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    return data


def _find_installed_pack_path(home: Path, pack_id: str) -> Path | None:
    """Locate the on-disk installed pack file for ``pack_id``, or None."""
    if not isinstance(pack_id, str) or not pack_id:
        return None
    for root in (
        home / "packs",
        home / "packs" / "community",
        home / "packs" / "catalog",
    ):
        candidate = root / f"{pack_id}.json"
        if candidate.is_file():
            return candidate
    return None


def list_installed(home: Path) -> list[dict[str, Any]]:
    """Return every pack the pack library should render, classified by bucket.

    The list is the union of five closed buckets, evaluated by the
    classifier in :mod:`krellbot.application.packs`. Each row has the
    closed shape ``{bucket, pack_id, version, permissions,
    rollback_ref}``. The classifier performs the bucket assignment;
    this function only reads its result.

    No network call is made. The cached catalog at
    ``<home>/catalog/catalog.json`` is consulted when present and is
    the only source for ``purchased`` rows.
    """
    return app_packs.list_packs(Path(home))


def update_pack(home: Path, pack_id: str, new_version: str) -> Path:
    """Update an installed pack to ``new_version``.

    Refuses with :class:`UpdateRefused` when the deployed record's
    ``revision_id`` does not match the installed file's
    ``revision_id``. The refusal is typed (``code`` attribute) and the
    installed file is left unchanged on disk.

    Returns the absolute path to the rewritten pack file when the
    update succeeds. The file is rewritten atomically through
    :func:`krellbot.paths.atomic_write` so a crash mid-write never
    leaves a half-written pack file on disk.
    """
    home = Path(home)
    if not isinstance(pack_id, str) or not pack_id:
        raise UpdateRefused("pack_not_found", "pack_id is required")
    if not isinstance(new_version, str) or not new_version:
        raise UpdateRefused("invalid_request", "new_version is required")

    pack_path = _find_installed_pack_path(home, pack_id)
    if pack_path is None:
        raise UpdateRefused(
            "pack_not_found",
            f"pack file not found for {pack_id!r}",
        )

    installed = _read_one(pack_path)
    if installed is None:
        raise UpdateRefused(
            "pack_not_found",
            f"pack file unreadable for {pack_id!r}",
        )

    installed_rev = app_packs.installed_revision_id(installed)

    deployed = _read_one(home / "packs" / f"{pack_id}.deployed.json")
    if deployed is not None:
        deployed_rev = deployed.get("revision_id")
        if isinstance(deployed_rev, str) and deployed_rev != installed_rev:
            raise UpdateRefused(
                "deployed_revision_mismatch",
                (
                    f"refusing to update {pack_id!r}: deployed revision "
                    f"{deployed_rev[:12]}… differs from installed revision "
                    f"{installed_rev[:12]}…; re-deploy before updating"
                ),
                deployed_revision_id=deployed_rev,
                installed_revision_id=installed_rev,
            )

    if not isinstance(installed, dict):
        raise UpdateRefused(
            "pack_not_found",
            f"pack file for {pack_id!r} is not a JSON object",
        )
    installed["version"] = new_version
    payload = (json.dumps(installed, sort_keys=True) + "\n").encode("utf-8")
    kb_paths.atomic_write(pack_path, payload)
    return pack_path


def list_catalogue(home: Path) -> dict[str, Any]:
    """Return the cached verified signed catalogue, or an empty document.

    Reads ``<home>/catalog/catalogue.json`` only. No network call. A
    missing or unreadable cache returns
    ``{"catalogue_version": "0", "packs": []}`` so the browse surface can
    render an explicit empty state without inventing entries.
    """
    cached = kb_license.read_catalogue_cache(Path(home))
    if cached is None:
        return dict(_EMPTY_CATALOGUE)
    return cached


def _catalogue_entry(home: Path, pack_id: str) -> dict[str, Any] | None:
    document = list_catalogue(home)
    packs = document.get("packs")
    if not isinstance(packs, list):
        return None
    for entry in packs:
        if isinstance(entry, dict) and entry.get("id") == pack_id:
            return entry
    return None


def _row_dict(row: app_packs.PackRow) -> dict[str, Any]:
    return {
        "bucket": row.bucket,
        "pack_id": row.pack_id,
        "version": row.version,
        "permissions": list(row.permissions),
        "rollback_ref": row.rollback_ref,
    }


def _packs_dir(home: Path) -> Path:
    return (Path(home) / "packs").resolve()


def _sidecar_target(home: Path, safe_id: str, suffix: str) -> Path:
    """Return ``<home>/packs/<safe_id><suffix>`` after basename confinement."""
    packs_dir = _packs_dir(home)
    packs_dir.mkdir(parents=True, exist_ok=True)
    filename = os.path.basename(f"{safe_id}{suffix}")
    target = (packs_dir / filename).resolve()
    if target.parent != packs_dir:
        raise InstallRefused("invalid_request", "pack_id is required")
    return target


def _unlink_sidecar(home: Path, safe_id: str, suffix: str) -> None:
    packs_dir = Path(home) / "packs"
    filename = os.path.basename(f"{safe_id}{suffix}")
    target = packs_dir / filename
    try:
        if target.resolve().parent != packs_dir.resolve():
            return
    except OSError:
        return
    try:
        target.unlink()
    except OSError:
        return


def _classify_or_raise(home: Path, safe_id: str) -> dict[str, Any]:
    row = app_packs.classify(home, safe_id)
    if row is None:
        raise InstallRefused(
            "pack_not_found",
            f"pack file not found for {safe_id!r}",
        )
    return _row_dict(row)


def is_library_pack_path(pack_path: Path | str) -> bool:
    """True when ``pack_path`` names a file under a pack-library root.

    Library roots are directories whose basename is ``packs``, ``community``,
    or ``catalog`` (i.e. ``<home>/packs/``, ``…/packs/community/``,
    ``…/packs/catalog/``). Draft paths and anything else return False.

    Path-only check: basename + parent-segment gate. No ``open``,
    ``resolve``, or ``read_text`` on the caller string — the arm path
    uses the armed record's ``pack_id`` and ``mark_deployed`` reads only
    under the trusted home via sanitized ids.
    """
    import os.path

    if type(pack_path) is not str and not isinstance(pack_path, os.PathLike):
        return False
    raw = str(pack_path)
    # CodeQL-recognized sanitizer: basename strips directory components.
    name = os.path.basename(raw)
    if not name or name in {".", ".."} or os.path.basename(name) != name:
        return False
    if not name.endswith(".json") or name.startswith("."):
        return False
    for suffix in (".deployed.json", ".configured.json", ".download_pending.json"):
        if name.endswith(suffix):
            return False
    parent_name = os.path.basename(os.path.dirname(os.path.normpath(raw)))
    return parent_name in {"packs", "community", "catalog"}


def mark_configured(
    home: Path,
    pack_id: str,
    *,
    permissions: list[str] | None = None,
    now: int | None = None,
) -> dict[str, Any]:
    """Write a ``configured`` sidecar for an installed library pack.

    Requires a pack file under ``packs/`` (or community/catalog). Does
    not remove a deployed record — deployed still wins classifier
    priority. Clears a stale ``download_pending`` marker when present.
    """
    home = Path(home)
    safe_id = _safe_pack_id_segment(pack_id)
    pack_path = _find_installed_pack_path(home, safe_id)
    if pack_path is None:
        raise InstallRefused(
            "pack_not_found",
            f"pack file not found for {safe_id!r}",
        )
    installed = _read_one(pack_path)
    if installed is None:
        raise InstallRefused(
            "pack_not_found",
            f"pack file unreadable for {safe_id!r}",
        )

    if permissions is None:
        raw_permissions = installed.get("permissions")
        if isinstance(raw_permissions, list) and all(isinstance(p, str) for p in raw_permissions):
            permissions = list(raw_permissions)
        else:
            permissions = []

    marker: dict[str, Any] = {
        "schema_version": "1",
        "pack_id": safe_id,
        "configured_at": int(time.time() if now is None else now),
        "permissions": list(permissions),
    }
    target = _sidecar_target(home, safe_id, ".configured.json")
    payload = (json.dumps(marker, sort_keys=True) + "\n").encode("utf-8")
    kb_paths.atomic_write(target, payload)
    _unlink_sidecar(home, safe_id, ".download_pending.json")
    return _classify_or_raise(home, safe_id)


def mark_deployed(
    home: Path,
    pack_id: str,
    *,
    permissions: list[str] | None = None,
    now: int | None = None,
) -> dict[str, Any]:
    """Write a ``deployed`` sidecar from the installed pack revision.

    Called by the paper arm path after a library pack is successfully
    armed. When a prior deployed record exists with a different
    ``revision_id``, that id is retained as ``prior_revision_id`` for
    the rollback affordance. Clears a stale ``download_pending`` marker.
    """
    home = Path(home)
    safe_id = _safe_pack_id_segment(pack_id)
    pack_path = _find_installed_pack_path(home, safe_id)
    if pack_path is None:
        raise InstallRefused(
            "pack_not_found",
            f"pack file not found for {safe_id!r}",
        )
    installed = _read_one(pack_path)
    if installed is None:
        raise InstallRefused(
            "pack_not_found",
            f"pack file unreadable for {safe_id!r}",
        )

    revision_id = app_packs.installed_revision_id(installed)
    version = installed.get("version") if isinstance(installed.get("version"), str) else None
    if permissions is None:
        raw_permissions = installed.get("permissions")
        if isinstance(raw_permissions, list) and all(isinstance(p, str) for p in raw_permissions):
            permissions = list(raw_permissions)
        else:
            permissions = []

    prior_revision_id: str | None = None
    existing = _read_one(home / "packs" / f"{safe_id}.deployed.json")
    if existing is not None:
        old_rev = existing.get("revision_id")
        if isinstance(old_rev, str) and old_rev and old_rev != revision_id:
            prior_revision_id = old_rev
        elif isinstance(existing.get("prior_revision_id"), str) and existing.get("prior_revision_id"):
            # Same revision re-arm: keep the previous prior if any.
            prior_revision_id = existing["prior_revision_id"]

    marker: dict[str, Any] = {
        "schema_version": "1",
        "pack_id": safe_id,
        "revision_id": revision_id,
        "deployed_at": int(time.time() if now is None else now),
        "permissions": list(permissions),
    }
    if isinstance(version, str) and version:
        marker["version"] = version
    if prior_revision_id is not None:
        marker["prior_revision_id"] = prior_revision_id

    target = _sidecar_target(home, safe_id, ".deployed.json")
    payload = (json.dumps(marker, sort_keys=True) + "\n").encode("utf-8")
    kb_paths.atomic_write(target, payload)
    _unlink_sidecar(home, safe_id, ".download_pending.json")
    return _classify_or_raise(home, safe_id)


def demote_deployed_to_configured(
    home: Path,
    pack_id: str,
    *,
    now: int | None = None,
) -> dict[str, Any] | None:
    """After disarm: drop the deployed sidecar and write configured.

    Returns the classifier row when the pack remains installed, or
    ``None`` when there is no library pack to demote (draft-only arms).
    Missing deployed markers are fine — still writes configured when
    the pack file exists so the library shows a post-arm setup state.
    """
    home = Path(home)
    try:
        safe_id = _safe_pack_id_segment(pack_id)
    except InstallRefused:
        return None
    if _find_installed_pack_path(home, safe_id) is None:
        return None
    _unlink_sidecar(home, safe_id, ".deployed.json")
    return mark_configured(home, safe_id, now=now)


def install_from_catalogue(home: Path, pack_id: str) -> dict[str, Any]:
    """One-click install a free catalogue pack into the local library.

    Looks up ``pack_id`` in the verified catalogue cache only (no
    network). Free entries write a ``download_pending`` marker carrying
    the catalogue version/permissions so the library can show
    bucket+version immediately. Paid entries raise
    :class:`InstallRefused` with ``activation_required``. Unknown ids
    raise ``pack_not_found``. When the pack is already local (any
    classifier bucket), returns the existing row without rewriting.
    """
    home = Path(home)
    # Sanitize request id before catalogue lookup (no FS join on it).
    pack_id = _safe_pack_id_segment(pack_id)

    entry = _catalogue_entry(home, pack_id)
    if entry is None:
        raise InstallRefused(
            "pack_not_found",
            f"catalogue entry not found for {pack_id!r}",
        )
    tier = entry.get("tier")
    if tier == "paid":
        # Live checkout (M21.1) or activation redeem may have recorded a
        # local SKU entitlement. Without it, refuse — never invent access.
        # Read through the one entitlement service.
        from krellbot.application import entitlements as kb_entitlements

        if not kb_entitlements.has_sku_entitlement(home, pack_id):
            raise InstallRefused(
                "activation_required",
                f"paid pack {pack_id!r} requires activation redeem before install",
            )
    elif tier != "free":
        raise InstallRefused(
            "pack_not_found",
            f"catalogue entry not installable for {pack_id!r}",
        )

    # Use the catalogue's own id (verified cache) for all FS ops so the
    # request string never reaches classify / path joins (CodeQL).
    catalog_id = entry.get("id")
    if not isinstance(catalog_id, str) or catalog_id != pack_id:
        raise InstallRefused("pack_not_found", "catalogue entry not found")
    safe_id = _safe_pack_id_segment(catalog_id)

    # Already-local check uses disk-listed rows only (ids from filenames),
    # never classify(user pack_id).
    for row in app_packs.list_packs(home):
        if row.get("pack_id") == safe_id and row.get("bucket") != app_packs.BUCKET_PURCHASED:
            return row

    packs_dir = _packs_dir(home)
    packs_dir.mkdir(parents=True, exist_ok=True)
    marker: dict[str, Any] = {
        "schema_version": "1",
        "pack_id": safe_id,
        "tier": "paid" if tier == "paid" else "free",
    }
    version = entry.get("version")
    if isinstance(version, str) and version:
        marker["version"] = version
    permissions = entry.get("permissions")
    if isinstance(permissions, list) and all(isinstance(p, str) for p in permissions):
        marker["permissions"] = list(permissions)
    else:
        marker["permissions"] = []

    # Path is packs_dir + sanitized basename only (no user directories).
    target = _sidecar_target(home, safe_id, ".download_pending.json")
    payload = (json.dumps(marker, sort_keys=True) + "\n").encode("utf-8")
    kb_paths.atomic_write(target, payload)

    # Classify with catalogue id only (not the raw request string).
    row = app_packs.classify(home, safe_id)
    if row is None:
        # Marker write succeeded; synthesise the closed row the UI expects.
        return {
            "bucket": app_packs.BUCKET_DOWNLOAD_PENDING,
            "pack_id": safe_id,
            "version": marker.get("version") if isinstance(marker.get("version"), str) else None,
            "permissions": list(marker["permissions"]),
            "rollback_ref": None,
        }
    return _row_dict(row)


def catalogue_envelope_path(home: Path) -> Path:
    """Return where the last verified signed catalogue envelope is kept.

    ``<home>/catalog/catalogue-envelope.json``, beside the closed cache
    (``license.catalogue_cache_path``). It holds the store's ``payload`` and
    ``sig`` exactly as they verified, and ``verified_at``: the second, by this
    computer's clock, that they verified. ``verified_at`` is bookkeeping, not
    signed.
    """
    return kb_license.catalogue_cache_path(home).with_name(_CATALOGUE_ENVELOPE_FILENAME)


class CatalogueUnavailable(Exception):
    """``browse_catalogue`` has nothing verified to show.

    The store gave no verified catalogue and no kept envelope can stand in
    for it. The ``code`` attribute is one of:

      * ``"rejected"`` — the store answered a signed envelope (a string
        ``payload`` and a string ``sig``) and verification refused it.
      * ``"unreachable"`` — anything else: the store could not be reached,
        its answer is not an envelope, or it verified but the cache could not
        hold it.
    """

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class BrowsedCatalogue:
    """A verified catalogue document, and whether it is the store's answer.

    ``stale`` is True when the store gave no verified catalogue and
    ``document`` comes from the kept envelope. ``verified_at`` is then when
    this computer verified that envelope from the store, in UTC
    (``YYYY-MM-DDTHH:MM:SSZ``). The store's own answer has ``stale`` False
    and no ``verified_at``.
    """

    document: dict[str, Any]
    stale: bool
    verified_at: str | None = None
    update_rejected: bool = False


class _StoreAnswer:
    """What the store's transport did during one catalogue fetch."""

    def __init__(self) -> None:
        self.failed = False  # the transport raised
        self.answered = False  # the transport returned
        # The answer, when it is an object with a string payload and a string
        # sig: the shape ``fetch_catalogue`` checks before it verifies.
        self.envelope: tuple[str, str] | None = None

    def record(self, response: object) -> None:
        self.answered = True
        if isinstance(response, dict):
            payload, sig = response.get("payload"), response.get("sig")
            if isinstance(payload, str) and isinstance(sig, str):
                self.envelope = (payload, sig)


class _RecordingTransport:
    """Calls the store transport unchanged and records the outcome."""

    def __init__(self, inner: Any, seen: _StoreAnswer) -> None:
        self._inner = inner
        self._seen = seen

    def _call(self, method: str, *args: Any, **kwargs: Any) -> Any:
        try:
            response = getattr(self._inner, method)(*args, **kwargs)
        except Exception:
            self._seen.failed = True
            raise
        self._seen.record(response)
        return response


class _RecordingGet(_RecordingTransport):
    def get(self, *args: Any, **kwargs: Any) -> Any:
        return self._call("get", *args, **kwargs)


class _RecordingPost(_RecordingTransport):
    # No ``get``: ``fetch_catalogue`` uses ``post`` exactly when the transport
    # has no ``get``, so the wrapper keeps that choice.
    def post(self, *args: Any, **kwargs: Any) -> Any:
        return self._call("post", *args, **kwargs)


def _keep_envelope(home: Path, envelope: tuple[str, str], verified_at: int) -> None:
    payload, sig = envelope
    body = {
        "schema_version": _CATALOGUE_ENVELOPE_SCHEMA,
        "payload": payload,
        "sig": sig,
        "verified_at": verified_at,
    }
    path = catalogue_envelope_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    kb_paths.atomic_write(path, (json.dumps(body, sort_keys=True) + "\n").encode("utf-8"))


def _fetch_and_keep(
    home: Path,
    transport: Any,
    url: str | None,
    now: int | None,
    seen: _StoreAnswer,
) -> dict[str, Any]:
    """Run ``fetch_catalogue`` through a recording transport, then keep the envelope.

    ``fetch_catalogue`` still does all it did: the request, the envelope
    check, the signature check and the rewrite of the closed cache. The
    envelope is written only after it returns, so only once it verified.
    Keeping it is for a later failure only: when it cannot be written, the
    verified answer is returned all the same, and the older kept envelope, if
    any, stays as it was. It then lists something other than the cache, so
    ``browse_catalogue`` does not serve it. The failure is logged once, as
    the error's class alone: its text can name the path.
    """
    from krellbot.application import license_activation

    client = transport or license_activation.UrllibJsonTransport()
    recorder = _RecordingGet(client, seen) if hasattr(client, "get") else _RecordingPost(client, seen)
    document = license_activation.fetch_catalogue(home, transport=recorder, url=url)
    if seen.envelope is not None:
        try:
            _keep_envelope(home, seen.envelope, int(time.time()) if now is None else int(now))
        except OSError as exc:
            _LOG.warning("catalogue envelope not kept: %s", type(exc).__name__)
    return document


def _kept_catalogue(home: Path) -> BrowsedCatalogue | None:
    """Return the kept envelope's catalogue, marked stale, if it can stand in for the store's.

    Both must hold, or there is no copy to serve (None):

      * The kept ``payload`` and ``sig`` verify again through
        ``license.verify_catalogue``, the check the store's answer passed,
        with the keys and release mode in force now.
      * The catalogue they verify to equals ``license.read_catalogue_cache``,
        which is what Install, the evidence view and the agent ``catalogue``
        tool act on. Both sides come out of the same normaliser
        (``license._normalize_catalogue``) and are compared as values: key
        order, spacing, escapes, unknown fields and a null or malformed value
        in place of an absent optional field make no difference; every field
        the normaliser keeps does, and so does the order of the packs (Install
        takes the first entry with an id) and of their permissions. A cache
        that is missing, unreadable or not a catalogue never equals.

    A kept file that is missing, unreadable or not UTF-8 JSON, a field missing
    or of the wrong type, an unknown ``schema_version``, or a ``verified_at``
    that is not a whole number of seconds since 1970 within the dates Python
    can hold also means None. Reads only; never writes or deletes.
    """
    try:
        kept = json.loads(catalogue_envelope_path(home).read_text(encoding="utf-8"))
        if not isinstance(kept, dict) or kept.get("schema_version") != _CATALOGUE_ENVELOPE_SCHEMA:
            return None
        payload, sig, verified_at = kept.get("payload"), kept.get("sig"), kept.get("verified_at")
        if not isinstance(payload, str) or not isinstance(sig, str):
            return None
        if type(verified_at) is not int or verified_at < 0:
            return None
        when = datetime.fromtimestamp(verified_at, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        document = kb_license.verify_catalogue(payload.encode("utf-8"), sig)
        # ``read_catalogue_cache`` can raise on a damaged cache (bytes that are
        # not UTF-8, packs that are not a list); the handler below covers it.
        if document != kb_license.read_catalogue_cache(home):
            return None
    except Exception:  # noqa: BLE001 - whatever is wrong, the copy is not served.
        return None
    return BrowsedCatalogue(document=document, stale=True, verified_at=when)


def refresh_catalogue(
    home: Path,
    *,
    transport: Any = None,
    url: str | None = None,
    now: int | None = None,
) -> dict[str, Any]:
    """Fetch, verify, cache, and return signed catalogue metadata.

    Delegates to :func:`krellbot.application.license_activation.fetch_catalogue`
    through a transport wrapper that only records what the store answered.
    A tampered envelope raises ``ValueError``, an answer that is not an
    envelope ``TypeError``, and a transport failure whatever the transport
    raised; none of them rewrites the cache or the kept envelope. A verified
    envelope is also kept at :func:`catalogue_envelope_path`, with ``now``
    (default: the clock) as ``verified_at``; if it cannot be written there,
    the verified document is still returned and the older kept envelope stays.
    """
    return _fetch_and_keep(Path(home), transport, url, now, _StoreAnswer())


def browse_catalogue(
    home: Path,
    *,
    transport: Any = None,
    url: str | None = None,
    now: int | None = None,
) -> BrowsedCatalogue:
    """Return the catalogue the Packs browser shows: the store's, or the kept copy.

    Asks the store as :func:`refresh_catalogue` does, so a verified answer
    rewrites the cache and the kept envelope and is returned fresh; when only
    the envelope cannot be kept, it is returned fresh all the same.

    Every other outcome follows one rule, whatever the store did: the
    transport raised (with ``UrllibJsonTransport``: unreachable, a timeout,
    an error status, or a body that is not a JSON object), it answered
    something that is not an object with a string ``payload`` and a string
    ``sig``, it answered such an envelope and verification refused it, or the
    answer verified but the cache could not be rewritten (``OSError``). The
    kept envelope's catalogue is then returned, marked stale, when it
    verifies again now and lists exactly what the cache lists
    (``_kept_catalogue``). Otherwise ``CatalogueUnavailable("rejected")`` if
    the store's envelope was refused, and ``CatalogueUnavailable("unreachable")``
    for anything else.

    Neither catalogue file is changed on that path. Only the refusal and
    fallback outcome go to the journal. A refused answer is never returned.
    An error raised before the store is asked propagates.
    """
    home = Path(home)
    seen = _StoreAnswer()
    try:
        document = _fetch_and_keep(home, transport, url, now, seen)
    except Exception as exc:
        if not (seen.failed or seen.answered):
            raise  # the store was never asked: not a store failure
        # After an envelope, verification raises ValueError or TypeError; an
        # OSError comes from the cache write, once the envelope has verified.
        refused = seen.envelope is not None and not isinstance(exc, OSError)
        kept = _kept_catalogue(home)
        if refused:
            # No store-controlled text or exception details belong in the journal.
            try:
                journal.append(
                    {
                        "ts": int(time.time()) if now is None else now,
                        "kind": "catalogue",
                        "venue": "-",
                        "pack": "-",
                        "bar_ts": 0,
                        "detail": {"code": "catalogue_update_rejected", "kept_copy": kept is not None},
                    },
                    home=home,
                )
            except OSError:
                _LOG.warning("Could not record catalogue rejection")
        if kept is None:
            raise CatalogueUnavailable("rejected" if refused else "unreachable") from None
        return replace(kept, update_rejected=refused)
    return BrowsedCatalogue(document=document, stale=False)


__all__ = [
    "BrowsedCatalogue",
    "CatalogueUnavailable",
    "InstallRefused",
    "UpdateRefused",
    "browse_catalogue",
    "catalogue_envelope_path",
    "demote_deployed_to_configured",
    "install_from_catalogue",
    "is_library_pack_path",
    "list_catalogue",
    "list_installed",
    "mark_configured",
    "mark_deployed",
    "refresh_catalogue",
    "update_pack",
]
