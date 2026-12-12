"""Pack lifecycle classifier (application service).

The dashboard's pack library renders one row per pack with a closed
shape: ``bucket``, ``pack_id``, ``version``, ``permissions``, and
``rollback_ref``. ``bucket`` is one of five closed lifecycle states:

    deployed           - a deployed record exists for this pack id
                         (written by ``pack_library.mark_deployed`` on
                         paper arm of a library pack)
    configured         - a configured record exists but no deployed one
                         (written by ``pack_library.mark_configured`` on
                         catalog/community install and on disarm demotion)
    installed          - a pack file exists at <home>/packs/<id>.json
                         (or community/), but no configured or deployed
                         record
    download_pending   - a download-pending marker exists for this id
                         (written by ``pack_library.install_from_catalogue``;
                         no pack file on disk)
    purchased          - the cached catalog lists the id but no local
                         state exists yet

The classifier is the single source of truth for this mapping. The
dashboard's ``PackLibrary`` component renders the rows it returns; the
rollback affordance is gated on the presence of ``rollback_ref``.

Buckets are evaluated in priority order: ``deployed`` > ``configured``
> ``installed`` > ``download_pending`` > ``purchased``. The first match
wins, so a pack with a deployed record is reported as ``deployed`` even
if a configured record and an installed pack file also exist on disk.

No network call happens here. The classifier reads only the local
filesystem under ``<home>``. The catalog is read from
``<home>/catalog/catalog.json`` when present; the absence of that file
simply means no ``purchased`` rows are reported.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path

_PACK_SIDECAR_SUFFIXES = (
    ".deployed.json",
    ".configured.json",
    ".download_pending.json",
)

# The most of one pack folder file the Packs list reads. A pack is a small
# JSON object (Krellbot's own are under 2 KB), and Krellbot already holds a
# pack to this size elsewhere (``agent.core.MAX_PACK_BYTES``; a community
# pack body is at most 1,000,000 bytes). These files are read on every
# Packs list request and every alert pass, the scheduled tick's included,
# so a larger file is skipped unread, like any other file that is not a pack.
MAX_PACK_FILE_BYTES = 1024 * 1024


# Chunk size for bounded reads and for a file growing beyond its stated size.
_READ_CHUNK_BYTES = 64 * 1024


def read_regular_file(path: str | os.PathLike[str], max_bytes: int | None) -> bytes | None:
    """The bytes of ``path``, or ``None`` unless it is a regular file of at most ``max_bytes``.

    A link is followed, as ``open`` follows it. Anything that is not then a
    regular file (a folder, a FIFO, a socket, a device, a dangling link),
    and a file larger than ``max_bytes``, is never opened, so a read can
    neither wait for a writer nor run without end. A file that cannot be
    read, that grows past ``max_bytes`` while it is read, whose read would
    block (``EAGAIN``), or that is larger than one read can ask for (a
    sparse file at the 8 EiB a file offset reaches) reads as ``None`` too.
    ``max_bytes`` of ``None`` sets no limit. The workstation's start reads
    its stored jobs with it too (``api.jobs``).
    """
    try:
        info = os.stat(path)
        if not stat.S_ISREG(info.st_mode) or (max_bytes is not None and info.st_size > max_bytes):
            return None
        # O_NONBLOCK: a file swapped for a FIFO after the check opens without waiting.
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    except (OSError, ValueError):
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or (max_bytes is not None and info.st_size > max_bytes):
            return None
        chunks: list[bytes] = []
        total = 0
        # ``os.read``, never a buffered read, which answers ``None`` where a read would block.
        while max_bytes is None or total <= max_bytes:
            if max_bytes is None:
                wanted = max(info.st_size + 1 - total, _READ_CHUNK_BYTES)
            else:
                # A large job budget must not allocate that budget for every tiny file.
                wanted = min(_READ_CHUNK_BYTES, max_bytes + 1 - total)
            chunk = os.read(fd, wanted)
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
    except (OSError, OverflowError):
        return None
    finally:
        os.close(fd)
    return b"".join(chunks) if max_bytes is None or total <= max_bytes else None


def _json_object(raw: bytes | None) -> dict | None:
    """``raw`` as a UTF-8 JSON object, or ``None``.

    Bytes that are not UTF-8, broken JSON, JSON nested past the parser's
    depth or with a number past its digit limit, and JSON that is not an
    object all read as ``None``.
    """
    if raw is None:
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        return None
    return data if isinstance(data, dict) else None


def _safe_pack_id_name(pack_id: str) -> str | None:
    """Return a single path-segment pack id, or None if unsafe.

    Uses ``os.path.basename`` (CodeQL-recognized sanitizer) so directory
    components never reach a path expression under ``<home>/packs/``.
    """
    import os.path

    if type(pack_id) is not str or not pack_id:
        return None
    # CodeQL-recognized sanitizer: basename strips directory components.
    name = os.path.basename(pack_id)
    if not name or name in {".", ".."}:
        return None
    if os.path.basename(name) != name:
        return None
    return name


def _open_under_dir(base_dir: str, filename: str) -> dict | None:
    """Read JSON from ``base_dir/filename`` with CodeQL-recognized guards.

    ``filename`` must already be a single path segment (basename). Uses
    ``os.path.normpath`` + ``startswith`` containment — the idiom CodeQL
    documents for ``py/path-injection`` — then ``open`` on the checked path.
    """
    import os.path

    if type(filename) is not str or not filename:
        return None
    # CodeQL-recognized sanitizer: basename strips directory components.
    name = os.path.basename(filename)
    if not name or name in {".", ".."} or os.path.basename(name) != name:
        return None
    if not name.endswith(".json") or name.startswith("."):
        return None
    base_path = os.path.realpath(base_dir)
    fullpath = os.path.normpath(os.path.join(base_path, name))
    if fullpath != base_path and not fullpath.startswith(base_path + os.sep):
        return None
    return _json_object(read_regular_file(fullpath, MAX_PACK_FILE_BYTES))


BUCKET_DEPLOYED = "deployed"
BUCKET_CONFIGURED = "configured"
BUCKET_INSTALLED = "installed"
BUCKET_DOWNLOAD_PENDING = "download_pending"
BUCKET_PURCHASED = "purchased"

ALL_BUCKETS: tuple[str, ...] = (
    BUCKET_DEPLOYED,
    BUCKET_CONFIGURED,
    BUCKET_INSTALLED,
    BUCKET_DOWNLOAD_PENDING,
    BUCKET_PURCHASED,
)


def _canonical_json(pack: dict) -> bytes:
    """Canonical v1 JSON for revision-id derivation.

    Same scheme as ``krellbot.application.strategy``: sorted keys,
    ``(",", ":")`` separators, UTF-8. The classifier is intentionally
    consistent with the strategy draft service so a pack's deployed
    revision_id matches what the strategy store would have produced.
    """
    return json.dumps(pack, sort_keys=True, separators=(",", ":")).encode("utf-8")


def installed_revision_id(pack: dict) -> str:
    """sha256 of the canonical v1 JSON of an installed pack dict."""
    return hashlib.sha256(_canonical_json(pack)).hexdigest()


@dataclass(frozen=True)
class PackRow:
    """Closed-shape row returned to the dashboard.

    ``rollback_ref`` is non-None only for ``bucket == "deployed"`` packs
    that have a ``prior_revision_id`` in their deployed record. For
    every other bucket it is ``None``.
    """

    bucket: str
    pack_id: str
    version: str | None
    permissions: list[str]
    rollback_ref: dict | None


def _read_json(path: Path, max_bytes: int | None = None) -> dict | None:
    """Read JSON from a trusted fixed path (catalog, etc.).

    A file that cannot be read as a UTF-8 JSON object reads as ``None``, as
    in ``_open_under_dir``: anything but a regular file (a folder, a FIFO, a
    socket, a device, a dangling link), a file the user cannot read or one
    larger than ``max_bytes``, bytes that are not UTF-8, broken JSON, or JSON
    that is not an object (``_json_object``).
    """
    return _json_object(read_regular_file(path, max_bytes))


def _read_pack_sidecar(home: Path, pack_id: str, suffix: str) -> dict | None:
    """Read ``<home>/packs/<basename(pack_id)><suffix>``.

    Matches ``api.app._client_pack_basename``: basename the full filename,
    then open only after ``normpath`` + ``startswith`` containment under
    the trusted packs directory (CodeQL-documented path-injection idiom).
    """
    import os.path

    if type(pack_id) is not str or not pack_id:
        return None
    if suffix not in _PACK_SIDECAR_SUFFIXES:
        return None
    # CodeQL-recognized sanitizer: basename strips directory components.
    # Basename the full filename (id + closed suffix), same shape as
    # ``_client_pack_basename`` returning a ``*.json`` name.
    name = os.path.basename(pack_id + suffix)
    if not name or name in {".", ".."} or os.path.basename(name) != name:
        return None
    if not name.endswith(suffix) or name.startswith("."):
        return None
    packs_dir = os.path.join(str(home), "packs")
    return _open_under_dir(packs_dir, name)


def _deployed_record(home: Path, pack_id: str) -> dict | None:
    return _read_pack_sidecar(home, pack_id, ".deployed.json")


def _configured_record(home: Path, pack_id: str) -> dict | None:
    return _read_pack_sidecar(home, pack_id, ".configured.json")


def _download_pending_marker(home: Path, pack_id: str) -> dict | None:
    return _read_pack_sidecar(home, pack_id, ".download_pending.json")


def _installed_pack(home: Path, pack_id: str) -> dict | None:
    """Return the parsed pack dict from one of the installed roots, if any."""
    import os.path

    if type(pack_id) is not str or not pack_id:
        return None
    # CodeQL-recognized sanitizer: basename strips directory components.
    name = os.path.basename(pack_id + ".json")
    if not name or name in {".", ".."} or os.path.basename(name) != name:
        return None
    if not name.endswith(".json") or name.startswith("."):
        return None
    home_s = str(home)
    for rel in ("packs", os.path.join("packs", "community"), os.path.join("packs", "catalog")):
        data = _open_under_dir(os.path.join(home_s, rel), name)
        if data is not None:
            return data
    return None


def _permissions_from(value: object) -> list[str]:
    """Coerce a permissions field to a list of strings.

    Defensive parsing only — the classifier never crashes on a bad
    shape, because the dashboard renders this field directly.
    """
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if isinstance(item, (str, int, float, bool))]


def _rollback_ref_for(deployed: dict) -> dict | None:
    """Build a closed rollback_ref dict from a deployed record, or None.

    The dashboard renders the Rollback button only when this returns a
    dict. The shape is closed: it carries the prior revision id and
    the pack id, nothing else.
    """
    prior = deployed.get("prior_revision_id")
    if not isinstance(prior, str) or not prior:
        return None
    pack_id = deployed.get("pack_id")
    if not isinstance(pack_id, str) or not pack_id:
        return None
    return {
        "pack_id": pack_id,
        "prior_revision_id": prior,
    }


def _catalog_packs(home: Path) -> list[dict]:
    """Return the cached catalog's pack list, or [] when no cache exists."""
    catalog = _read_json(home / "catalog" / "catalog.json")
    if catalog is None:
        return []
    packs = catalog.get("packs")
    if not isinstance(packs, list):
        return []
    return [p for p in packs if isinstance(p, dict)]


def _row_from_deployed(home: Path, pack_id: str, deployed: dict) -> PackRow:
    pack = _installed_pack(home, pack_id)
    version = None
    if isinstance(deployed.get("version"), str):
        version = deployed["version"]
    if version is None and pack is not None and isinstance(pack.get("version"), str):
        version = pack["version"]
    permissions = _permissions_from(deployed.get("permissions"))
    if not permissions and pack is not None:
        permissions = _permissions_from(pack.get("permissions"))
    return PackRow(
        bucket=BUCKET_DEPLOYED,
        pack_id=pack_id,
        version=version,
        permissions=permissions,
        rollback_ref=_rollback_ref_for(deployed),
    )


def _row_from_configured(pack_id: str, configured: dict, pack: dict | None) -> PackRow:
    version = None
    if isinstance(pack, dict) and isinstance(pack.get("version"), str):
        version = pack["version"]
    permissions = _permissions_from(configured.get("permissions"))
    if not permissions and pack is not None:
        permissions = _permissions_from(pack.get("permissions"))
    return PackRow(
        bucket=BUCKET_CONFIGURED,
        pack_id=pack_id,
        version=version,
        permissions=permissions,
        rollback_ref=None,
    )


def _row_from_installed(pack_id: str, pack: dict) -> PackRow:
    version = pack.get("version") if isinstance(pack.get("version"), str) else None
    return PackRow(
        bucket=BUCKET_INSTALLED,
        pack_id=pack_id,
        version=version,
        permissions=_permissions_from(pack.get("permissions")),
        rollback_ref=None,
    )


def _row_from_purchased(entry: dict) -> PackRow | None:
    pack_id = entry.get("id")
    if not isinstance(pack_id, str) or not pack_id:
        return None
    version = entry.get("version") if isinstance(entry.get("version"), str) else None
    return PackRow(
        bucket=BUCKET_PURCHASED,
        pack_id=pack_id,
        version=version,
        permissions=_permissions_from(entry.get("permissions")),
        rollback_ref=None,
    )


def _row_from_download_pending(pack_id: str, marker: dict | None = None) -> PackRow:
    """Build a download_pending row; prefer version/permissions from the marker."""
    version = None
    permissions: list[str] = []
    if isinstance(marker, dict):
        raw_version = marker.get("version")
        if isinstance(raw_version, str):
            version = raw_version
        permissions = _permissions_from(marker.get("permissions"))
    return PackRow(
        bucket=BUCKET_DOWNLOAD_PENDING,
        pack_id=pack_id,
        version=version,
        permissions=permissions,
        rollback_ref=None,
    )


def _pack_folder_files(home: Path) -> list[tuple[Path, dict | None]]:
    """Every ``*.json`` file in the pack folders, in lookup order, with its JSON object or ``None``.

    Lists ``<home>/packs``, then ``packs/community``, then
    ``packs/catalog``, each in sorted order. ``None`` marks a file that
    cannot be read as a JSON object of at most ``MAX_PACK_FILE_BYTES``
    (``_read_json``). A folder that is missing, is not a folder or cannot
    be listed lists nothing.
    """
    home = Path(home)
    files: list[tuple[Path, dict | None]] = []
    for root in (
        home / "packs",
        home / "packs" / "community",
        home / "packs" / "catalog",
    ):
        try:
            if not root.is_dir():
                continue
            paths = sorted(root.glob("*.json"))
        except OSError:
            continue
        for path in paths:
            files.append((path, _read_json(path, MAX_PACK_FILE_BYTES)))
    return files


def installed_pack_files(home: Path) -> list[tuple[str, dict]]:
    """Every installed ``*.json`` file as ``(file name, JSON object)``, in lookup order.

    Lists ``<home>/packs``, then ``packs/community``, then
    ``packs/catalog``, each in sorted order, and reads every ``*.json``
    file found there that holds a JSON object; any other file there is
    skipped (``skipped_pack_files`` names it). That root order is the one
    ``_installed_pack`` (the Packs row) tries ``<id>.json`` in, so the
    first entry named ``<id>.json`` is the file the row reads. Paths come
    only from the listing, never from a caller's id, so a requested id
    can be matched against these names and ids without reaching a path
    expression.
    """
    return [(path.name, data) for path, data in _pack_folder_files(home) if data is not None]


def _changed_at(path: Path) -> int | None:
    """When ``path`` last changed, in whole seconds, or ``None`` once it is gone.

    A link's target's time; a dangling link's own time; 0 when it cannot
    be told.
    """

    try:
        info = os.lstat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except (OSError, ValueError):
        return 0
    try:
        info = os.stat(path)
    except (OSError, ValueError):
        pass
    try:
        return max(0, int(info.st_mtime))
    except (ValueError, OverflowError):
        return 0


def skipped_pack_files(home: Path) -> list[tuple[str, int]]:
    """Every ``*.json`` file the Packs list skips: ``(path under the home, last change)``.

    The ``*.json`` files in the pack folders that ``installed_pack_files``
    leaves out because they cannot be read as a JSON object, in its order;
    the path is ``/``-separated (``packs/community/x.json``). Only regular
    files are opened, so a FIFO, socket or device there is named unread.
    A file whose name starts with a dot is never named: a Packs row never
    reads one (``_installed_pack``), and such files are an editor's lock
    (``.#x.json``) or the AppleDouble file macOS writes beside a copy
    (``._x.json``), not packs. Read afresh on each call, as the Packs list
    reads the folders on every request, so a file fixed or removed is named
    no more, and one removed while it is read is not named. Nothing is
    written, moved or deleted.
    """
    home = Path(home)
    skipped: list[tuple[str, int]] = []
    for path, data in _pack_folder_files(home):
        if data is not None or path.name.startswith("."):
            continue
        changed_at = _changed_at(path)
        if changed_at is not None:
            skipped.append((path.relative_to(home).as_posix(), changed_at))
    return skipped


def installed_packs(home: Path) -> dict[str, dict]:
    """Every installed pack file's JSON object, keyed by its ``id``.

    Reads the files ``installed_pack_files`` lists; the first file naming
    an id wins. Paths come only from the listing, never from a caller's
    id, so a requested id can be matched against the keys without
    reaching a path expression.
    """
    installed: dict[str, dict] = {}
    for _name, data in installed_pack_files(home):
        pack_id = data.get("id")
        if not isinstance(pack_id, str) or not pack_id:
            continue
        # First match wins (packs/ then community/ then catalog/),
        # mirroring the resolution order in the dashboard arm
        # affordance.
        installed.setdefault(pack_id, data)
    return installed


def collect_pack_ids(home: Path) -> list[str]:
    """Return every pack id the classifier knows about, in stable order.

    The dashboard relies on a deterministic ordering so React keys stay
    stable across renders. Order is: ``deployed`` first, then
    ``configured``, then ``installed``, then ``download_pending``,
    then ``purchased``; within each bucket, sorted by id.
    """
    home = Path(home)
    catalog_packs = _catalog_packs(home)
    purchased_ids = sorted(
        {
            entry["id"]
            for entry in catalog_packs
            if isinstance(entry, dict) and isinstance(entry.get("id"), str) and entry["id"]
        }
    )

    installed = installed_packs(home)

    deployed_ids = sorted(pack_id for pack_id in installed if _deployed_record(home, pack_id) is not None)
    installed_ids = sorted(installed.keys())

    # ``download_pending`` ids are the download markers that do NOT have
    # an installed file on disk. A pending download for an installed
    # pack is meaningless (the pack is already there).
    try:
        markers = list((home / "packs").glob("*.download_pending.json"))
    except OSError:
        markers = []
    pending_ids = sorted(
        candidate
        for candidate in (path.stem.removesuffix(".download_pending") for path in markers)
        if candidate and candidate not in installed
    )

    # ``configured`` ids: installed pack with a configured record and
    # NO deployed record (deployed wins by priority).
    configured_ids = sorted(
        pack_id
        for pack_id in installed
        if pack_id not in deployed_ids and _configured_record(home, pack_id) is not None
    )

    # Strip ``installed_ids`` of any that are also configured or deployed,
    # because the priority order means they report the higher bucket.
    installed_only_ids = sorted(
        pack_id for pack_id in installed_ids if pack_id not in deployed_ids and pack_id not in configured_ids
    )

    purchased_only = sorted(pack_id for pack_id in purchased_ids if pack_id not in installed)

    return deployed_ids + configured_ids + installed_only_ids + pending_ids + purchased_only


def classify(home: Path, pack_id: str) -> PackRow | None:
    """Classify one pack id into a PackRow.

    Returns ``None`` only when the pack id is unknown to every state
    source. The dashboard treats ``None`` as "do not render this id".
    """
    home = Path(home)
    safe_id = _safe_pack_id_name(pack_id)
    if safe_id is None:
        return None
    pack_id = safe_id
    deployed = _deployed_record(home, pack_id)
    if deployed is not None:
        return _row_from_deployed(home, pack_id, deployed)

    pack = _installed_pack(home, pack_id)
    configured = _configured_record(home, pack_id)
    if configured is not None:
        return _row_from_configured(pack_id, configured, pack)

    if pack is not None:
        return _row_from_installed(pack_id, pack)

    pending = _download_pending_marker(home, pack_id)
    if pending is not None:
        return _row_from_download_pending(pack_id, pending)

    # Fall back to the cached catalog (purchased). A catalog entry is
    # the only state source that lives outside ``<home>/packs/``.
    for entry in _catalog_packs(home):
        if entry.get("id") == pack_id:
            return _row_from_purchased(entry)

    return None


def list_packs(home: Path) -> list[dict]:
    """Return every pack row the dashboard should render.

    Stable order: ``deployed`` → ``configured`` → ``installed`` →
    ``download_pending`` → ``purchased``; within each bucket by id.
    """
    out: list[dict] = []
    for pack_id in collect_pack_ids(home):
        row = classify(home, pack_id)
        if row is None:
            continue
        out.append(
            {
                "bucket": row.bucket,
                "pack_id": row.pack_id,
                "version": row.version,
                "permissions": list(row.permissions),
                "rollback_ref": row.rollback_ref,
            }
        )
    return out


__all__ = [
    "ALL_BUCKETS",
    "BUCKET_CONFIGURED",
    "BUCKET_DEPLOYED",
    "BUCKET_DOWNLOAD_PENDING",
    "BUCKET_INSTALLED",
    "BUCKET_PURCHASED",
    "MAX_PACK_FILE_BYTES",
    "PackRow",
    "classify",
    "collect_pack_ids",
    "installed_pack_files",
    "installed_packs",
    "installed_revision_id",
    "list_packs",
    "read_regular_file",
    "skipped_pack_files",
]
