"""Home backup and restore for `$KRELLBOT_HOME`.

A `.tar.gz` archive that captures every regular file under the data home
except secrets and private event replay inputs. The schema is small:

- ``ARCHIVE_SCHEMA = "1"``
- ``EXCLUDE`` — operator authorization never travels. The literal lives
  in ``application.live_gate`` so the filename appears in only one source.
- ``EXCLUDE_DIRS = ("logs",)`` — log volume is not part of the home.
- ``EXCLUDE_SUFFIXES = (".lock", ".bak", "-wal", "-shm", "-journal")`` — locks, sqlite siblings, journal markers.

``ops.sqlite`` and the observation archive are captured separately with
SQLite's online backup API so a concurrent writer cannot tear either copy.

The freeze record (``run/entry-freeze.json``) is archived without its kill
switch history, the generations of the home's restore and of its releases:
they are the home's own, and an older build's restore, which copies the
archive's files as they are, can leave them in the new home. They are
dropped from a staged copy (``live_gate.drop_saved_freeze_history``), so the
home's own record is never written, and the manifest describes the bytes
archived. Restore holds also travel without the source account's agreements
or journal extent. Even a build that copies files unchanged must leave the
destination on hold until its own account has been compared.

The archive is deterministic: same home + same ``now`` → byte-identical
archive. Members are written with ``mtime=0``, ``uid=gid=0``,
``uname/gname=""``, and ``mode=0o600``. The archive file itself is
created with mode ``0o600``.

Restore is fail-closed:

- refuses to write into a non-empty ``home`` (``home_not_empty``)
- rejects absolute paths, ``..`` components, links, and devices in the
  archive (``archive_corrupt``)
- rejects a manifest whose ``schema`` is not ``"1"`` (``archive_schema``)
- rejects a member set that does not equal the manifest set (``archive_corrupt``)
- refuses to capture files whose bytes contain a private-key marker or
  a ``kb_live_<20+alnum>`` token (``secret_detected``)
- after restore, verifies the ledger rows sha matches the manifest,
  removing the restored home on mismatch (``archive_corrupt``).
- the saved home's kill switch history (the generations of its restore and
  its releases), which an archive an older build made can still carry,
  leaves the freeze record before anything moves into the home
  (``live_gate.drop_saved_freeze_history``).
- after a successful restore, every live arm is marked ``entries_paused``
  and the kill switch is engaged so nothing sends until the operator
  releases both.

The returned manifest is::

    {"schema": "1", "created_at": <now>,
     "files": [{"path", "sha256", "size"}, ...],
     "ops_rows": <int|None>,
     "ops_rows_sha256": <str|None>}
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import os
import posixpath
import re
import sqlite3
import sys
import tarfile
import tempfile
import threading
from contextlib import closing
from pathlib import Path

from krellbot.storage import backup as _sqlite_backup
from krellbot.storage.database import OperationalStore

ARCHIVE_SCHEMA = "1"
EXCLUDE = ()
EXCLUDE_DIRS = ("logs",)
EXCLUDE_SUFFIXES = (".lock", ".bak", "-wal", "-shm", "-journal")

try:
    from krellbot.application.live_gate import AUTH_FILE as _AUTH_FILE

    EXCLUDE = (_AUTH_FILE,)
except (ImportError, AttributeError):
    EXCLUDE = ()

_OPS_FILENAME = "ops.sqlite"
_OBSERVATIONS_FILENAME = "markets/observations-v1.sqlite3"
_KB_LIVE_RE = re.compile(rb"kb_live_[A-Za-z0-9]{20,}")
_PRIVATE_KEY_RE = re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----")

# Consume paired backslashes first. A literal "\\u006b" in JSON is not a k.
_JSON_ASCII = re.compile(rb"\\\\|\\u00([0-7][a-fA-F0-9])")

_IS_WINDOWS = sys.platform == "win32"


class BackupError(RuntimeError):
    """Refusal during create or restore. ``code`` is one of:

    - ``home_missing``
    - ``secret_detected``
    - ``observation_snapshot_unavailable``
    - ``archive_corrupt``
    - ``home_not_empty``
    - ``archive_schema``
    """

    def __init__(self, code: str, message: str = ""):
        self.code = code
        super().__init__(message or code)


def _posix_relpath(home: Path, path: Path) -> str:
    """Return the POSIX relative path from ``home`` to ``path``."""
    rel = path.resolve().relative_to(home.resolve())
    return rel.as_posix()


def _release_store_handle(store: OperationalStore | None) -> None:
    """Close the cached sqlite connection on ``store`` and reset its
    thread-local. ``OperationalStore.connect`` caches the
    ``sqlite3.Connection`` in ``store._local.conn``; on Windows the
    OS-level file handle can outlive the Python object reference and
    cause ``tempfile.TemporaryDirectory`` cleanup to fail with
    PermissionError [WinError 32]. Dropping the conn + thread-local
    forces the handle to close deterministically before tempdir
    cleanup runs. Safe no-op on POSIX.
    """
    if store is None:
        return
    try:
        conn = getattr(getattr(store, "_local", None), "conn", None)
        if conn is not None:
            conn.close()
    except (sqlite3.Error, OSError):
        pass
    try:
        store._local = threading.local()
    except (AttributeError, TypeError):
        pass


def _is_excluded(rel: str) -> bool:
    if rel in EXCLUDE:
        return True
    parts = rel.split("/")
    for p in parts[:-1]:
        if p in EXCLUDE_DIRS:
            return True
    name = parts[-1]
    for suf in EXCLUDE_SUFFIXES:
        if name.endswith(suf):
            return True
    return False


def _iter_capture_files(home: Path) -> list[Path]:
    """Walk ``home`` and return regular files in POSIX-sorted order.

    Skips EXCLUDE / EXCLUDE_DIRS / EXCLUDE_SUFFIXES and symlinks.
    """
    if not home.exists():
        raise BackupError("home_missing", f"home does not exist: {home}")
    if not home.is_dir():
        raise BackupError("home_missing", f"home is not a directory: {home}")

    out: list[Path] = []
    for root, dirs, files in os.walk(home, followlinks=False):
        root_path = Path(root)
        rel_dir = _posix_relpath(home, root_path)
        keep_dirs = []
        for d in dirs:
            full = root_path / d
            if full.is_symlink():
                continue
            rel = posixpath.join(rel_dir, d) if rel_dir != "." else d
            # Private forecasts and raw recording text stay on the original workstation.
            if rel.casefold() == "event-replays" or d in EXCLUDE_DIRS:
                continue
            keep_dirs.append(d)
        dirs[:] = keep_dirs

        for f in sorted(files):
            full = root_path / f
            if full.is_symlink():
                continue
            rel = posixpath.join(rel_dir, f) if rel_dir != "." else f
            if not full.is_file():
                continue
            if _is_excluded(rel):
                continue
            out.append(full)
    out.sort(key=lambda p: _posix_relpath(home, p))
    return out


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _bytes_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _detect_secret(data: bytes) -> bool:
    if _PRIVATE_KEY_RE.search(data) or _KB_LIVE_RE.search(data):
        return True
    if b"\\u00" not in data:
        return False
    # Both marker alphabets are ASCII. Scan one layer of escaped bytes too,
    # including JSONL and duplicate object keys, without parsing the file or
    # changing the bytes used for hashing, archiving or restore.
    decoded = bytearray()
    start = 0
    for match in _JSON_ASCII.finditer(data):
        if match[1] is None:
            continue
        decoded.extend(data[start : match.start()])
        decoded.append(int(match[1], 16))
        start = match.end()
    if not start:
        return False
    decoded.extend(data[start:])
    return bool(_PRIVATE_KEY_RE.search(decoded) or _KB_LIVE_RE.search(decoded))


def _archived_freeze_record(data: bytes) -> bytes:
    """The home's freeze record ``data`` as a backup archives it: without its kill switch history.

    The history is dropped from a staged copy
    (``live_gate.drop_saved_freeze_history``), so the home's own record is
    never written. Every other key is kept, and a record that cannot be read
    is archived as it is. ``OSError`` from the staged copy propagates.
    """
    from krellbot.application.live_gate import _generation_path, drop_saved_freeze_history

    with tempfile.TemporaryDirectory(prefix="krellbot-backup-") as td:
        staged = Path(td)
        path = _generation_path(staged)
        path.parent.mkdir(parents=True)
        path.write_bytes(data)
        drop_saved_freeze_history(staged)
        return path.read_bytes()


def _observation_snapshot(path: Path) -> bytes:
    """Read committed pages without creating a missing archive or recovering a hot journal."""
    try:
        with tempfile.TemporaryDirectory() as td:
            snapshot = Path(td) / path.name
            with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=0)) as source:
                # Pin a read transaction before backup. An exclusive writer must
                # fail this read, not leave backup retrying SQLITE_BUSY forever.
                source.execute("BEGIN")
                source.execute("SELECT 1 FROM observation_v1 LIMIT 1").fetchall()
                with closing(sqlite3.connect(snapshot)) as dest:
                    source.backup(dest)
            return snapshot.read_bytes()
    except sqlite3.Error as exc:
        raise BackupError("observation_snapshot_unavailable", _OBSERVATIONS_FILENAME) from exc


def create(home: Path, out: Path, *, now: int) -> dict:
    """Capture ``home`` into a tar.gz at ``out``. Returns the manifest.

    Raises ``BackupError(secret_detected)`` if a captured file's bytes
    contain a private-key marker or ``kb_live_<20+alnum>`` token. The
    message names the relative path. No archive is written on refusal.

    The freeze record is archived without its kill switch history
    (:func:`_archived_freeze_record`); the manifest and the secret check
    see the bytes archived.
    """
    from krellbot.application.live_gate import _generation_path

    files = _iter_capture_files(home)
    manifest_files: list[dict] = []
    captures: list[tuple[str, bytes]] = []
    # Compared without case: where the file system ignores it, the live gate reads the record under any case.
    freeze_rel = _generation_path(Path()).as_posix().casefold()

    for path in files:
        rel = _posix_relpath(home, path)
        if rel == _OPS_FILENAME:
            # Inspect the online snapshot, not the raw main file: committed
            # pages (including secrets) may still live only in the WAL.
            continue
        if rel.casefold() == _OBSERVATIONS_FILENAME:
            data = _observation_snapshot(path)
        else:
            data = path.read_bytes()
        if rel.casefold() == freeze_rel:
            data = _archived_freeze_record(data)
        if _detect_secret(data):
            raise BackupError("secret_detected", rel)
        # Check the original bytes for secrets before removing account evidence.
        if _is_restore_hold(Path(rel)):
            data = _without_saved_agreement(data)
            if _detect_secret(data):
                raise BackupError("secret_detected", rel)
        sha = _bytes_sha256(data)
        manifest_files.append({"path": rel, "sha256": sha, "size": len(data)})
        captures.append((rel, data))

    ops_rows: int | None = None
    ops_rows_sha256: str | None = None
    snap_bytes: bytes | None = None
    ops_sqlite_path = home / _OPS_FILENAME
    if ops_sqlite_path.is_file():
        with tempfile.TemporaryDirectory() as td:
            snap_path = Path(td) / _OPS_FILENAME
            try:
                _sqlite_backup.online_backup(ops_sqlite_path, snap_path)
            except sqlite3.DatabaseError:
                # A malformed database cannot yield a snapshot, but still
                # preserves the prior typed refusal for marker-bearing bytes.
                # Non-secret SQLite failures retain their original exception.
                if _detect_secret(ops_sqlite_path.read_bytes()):
                    raise BackupError("secret_detected", _OPS_FILENAME) from None
                raise
            snap_bytes = snap_path.read_bytes()
            if _detect_secret(snap_bytes):
                raise BackupError("secret_detected", _OPS_FILENAME)
            sha = _bytes_sha256(snap_bytes)
            manifest_files.append({"path": _OPS_FILENAME, "sha256": sha, "size": len(snap_bytes)})
            manifest_files.sort(key=lambda e: e["path"])
            try:
                store = OperationalStore(snap_path)
                try:
                    rows = store.read_ledger()
                    ops_rows = len(rows)
                    ops_rows_sha256 = _bytes_sha256(json.dumps([list(r) for r in rows], sort_keys=True).encode("utf-8"))
                finally:
                    _release_store_handle(store)
            except (OSError, RuntimeError, ValueError, TypeError):
                ops_rows = None
                ops_rows_sha256 = None

    manifest = {
        "schema": ARCHIVE_SCHEMA,
        "created_at": int(now),
        "files": manifest_files,
        "ops_rows": ops_rows,
        "ops_rows_sha256": ops_rows_sha256,
    }
    manifest_bytes = json.dumps(manifest, sort_keys=True).encode("utf-8")

    if out.exists():
        out.unlink()
    out.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(out), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "wb") as raw:
            with (
                gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as gz_fileobj,
                tarfile.open(fileobj=gz_fileobj, mode="w") as tf,
            ):
                _add_member(tf, "manifest.json", manifest_bytes)
                if snap_bytes is not None:
                    # Archive exactly the bytes hashed and inspected above;
                    # writers may have committed again since that capture.
                    _add_member(tf, f"files/{_OPS_FILENAME}", snap_bytes)
                for rel, data in captures:
                    _add_member(tf, f"files/{rel}", data)
            raw.flush()
            try:
                os.fsync(raw.fileno())
            except OSError:
                pass
    except BaseException:
        try:
            out.unlink()
        except OSError:
            pass
        raise
    if not _IS_WINDOWS:
        os.chmod(out, 0o600)
    return manifest


def _add_member(tf: tarfile.TarFile, name: str, data: bytes) -> None:
    info = tarfile.TarInfo(name=name)
    info.size = len(data)
    info.mtime = 0
    info.uid = 0
    info.gid = 0
    info.uname = ""
    info.gname = ""
    info.mode = 0o600
    tf.addfile(info, io.BytesIO(data))


def _safe_member_name(name: str) -> str:
    if name.startswith("/") or "\\" in name:
        raise BackupError("archive_corrupt", f"unsafe member name: {name!r}")
    if name.startswith("..") or "/../" in name or name.endswith("/.."):
        raise BackupError("archive_corrupt", f"unsafe member name: {name!r}")
    parts = name.split("/")
    if any(p == "" for p in parts):
        raise BackupError("archive_corrupt", f"unsafe member name: {name!r}")
    return name


def _install_restored_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("wb") as out:
        data = source.read_bytes()
        if out.write(data) != len(data):
            raise OSError("incomplete restore write")
    if not _IS_WINDOWS:
        os.chmod(target, 0o600)


def _is_restore_hold(relative: Path) -> bool:
    name = relative.name.casefold()
    return (
        relative.parent.as_posix().casefold() == "run" and name.startswith("restore-hold-") and name.endswith(".json")
    )


def _without_saved_agreement(raw: bytes) -> bytes:
    """Keep the hold, never the source account's comparison. Damaged holds stay unreadable."""
    from krellbot.application.live_gate import _parse_restore_hold

    hold = _parse_restore_hold(raw)
    if hold is None or (not hold.agreed and hold.journal is None):
        return raw
    record = json.loads(raw.decode("utf-8"))
    record.update(agreed=[], journal=None)
    return json.dumps(record, sort_keys=True).encode("utf-8")


def _discard_saved_agreement(path: Path) -> None:
    """Sanitize a verified staging file from an older backup before installing it."""
    raw = path.read_bytes()
    data = _without_saved_agreement(raw)
    if data != raw and path.write_bytes(data) != len(data):
        raise OSError("incomplete staged restore hold")


def _fence_restored_home(home: Path, *, now: int) -> None:
    """Pause every live arm and engage the kill switch on a restored home.

    Restored archives must not resume live sends. The operator releases
    entry pause and the kill switch explicitly before anything can place.
    """
    from krellbot.application.live_gate import engage_restore_fence
    from krellbot.config import load_config, save_config

    cfg = load_config(home)
    changed = False
    for armed in cfg.armed:
        if armed.mode == "live" and not armed.entries_paused:
            armed.entries_paused = True
            changed = True
    if changed:
        save_config(home, cfg)
    engage_restore_fence(home, now=int(now))


def restore(archive: Path, home: Path) -> dict:
    """Restore ``archive`` into ``home``. Returns the manifest.

    Raises ``BackupError`` and leaves ``home`` untouched on any refusal.
    On success, fences the restored home: every live arm is
    ``entries_paused`` and the kill switch is engaged.
    """
    if home.exists():
        if home.is_dir():
            try:
                next(home.iterdir())
                raise BackupError("home_not_empty", f"target home is not empty: {home}")
            except StopIteration:
                pass
        else:
            raise BackupError("home_not_empty", f"target home exists and is not a directory: {home}")

    with tempfile.TemporaryDirectory(prefix="krellbot-restore-") as td:
        staged = Path(td) / "staged"
        staged.mkdir(parents=True, exist_ok=True)

        try:
            with tarfile.open(archive, "r:gz") as tf:
                members = tf.getmembers()
                for m in members:
                    if m.type not in (tarfile.REGTYPE, tarfile.AREGTYPE):
                        raise BackupError("archive_corrupt", f"non-regular member: {m.name!r}")
                    _safe_member_name(m.name)

                manifest_member = None
                file_members: list[tarfile.TarInfo] = []
                for m in members:
                    if m.name == "manifest.json":
                        if manifest_member is not None:
                            raise BackupError("archive_corrupt", "duplicate manifest.json")
                        manifest_member = m
                    elif m.name.startswith("files/"):
                        file_members.append(m)
                    else:
                        raise BackupError("archive_corrupt", f"unexpected top-level member: {m.name!r}")

                if manifest_member is None:
                    raise BackupError("archive_corrupt", "manifest.json is missing")
                f = tf.extractfile(manifest_member)
                manifest_raw = f.read() if f else b""
                try:
                    manifest = json.loads(manifest_raw.decode("utf-8"))
                except (ValueError, RecursionError) as exc:
                    raise BackupError("archive_corrupt", f"manifest.json is not valid JSON: {exc}") from exc
                if not isinstance(manifest, dict):
                    raise BackupError("archive_corrupt", "manifest.json is not an object")
                schema = manifest.get("schema")
                if schema != ARCHIVE_SCHEMA:
                    raise BackupError("archive_schema", f"unsupported schema: {schema!r}")
                manifest_files = manifest.get("files")
                if not isinstance(manifest_files, list):
                    raise BackupError("archive_corrupt", "manifest.files is not a list")

                # Match each file to exactly one inventory row, independent of archive order.
                by_path = {}
                for entry in manifest_files:
                    if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
                        raise BackupError("archive_corrupt", "invalid manifest file entry")
                    rel = entry["path"]
                    if rel in by_path:
                        raise BackupError("archive_corrupt", "duplicate manifest path")
                    if type(entry.get("size")) is not int or entry["size"] < 0:
                        raise BackupError("archive_corrupt", "invalid manifest file size")
                    by_path[rel] = entry
                manifest_paths = by_path.keys()
                member_paths = {m.name[len("files/") :] for m in file_members}
                if len(member_paths) != len(file_members):
                    raise BackupError("archive_corrupt", "duplicate archive file")

                if manifest_paths != member_paths:
                    raise BackupError(
                        "archive_corrupt",
                        f"manifest/member-set mismatch: extra={member_paths - manifest_paths}, missing={manifest_paths - member_paths}",
                    )

                for m in file_members:
                    rel = m.name[len("files/") :]
                    _safe_member_name(rel)
                    target = staged / rel
                    target.parent.mkdir(parents=True, exist_ok=True)
                    fh = tf.extractfile(m)
                    if fh is None:
                        raise BackupError("archive_corrupt", f"member body missing: {m.name!r}")
                    data = fh.read()
                    if _detect_secret(data):
                        raise BackupError("secret_detected", rel)
                    entry = by_path[rel]
                    expected_sha = entry.get("sha256")
                    expected_size = entry.get("size")
                    if expected_sha is None:
                        raise BackupError("archive_corrupt", f"manifest entry incomplete for {rel}")
                    if len(data) != expected_size:
                        raise BackupError("archive_corrupt", f"size mismatch for {rel}")
                    actual_sha = _bytes_sha256(data)
                    if actual_sha != expected_sha:
                        raise BackupError("archive_corrupt", f"sha mismatch for {rel}")
                    # Distinct manifest names may resolve to one file on this filesystem.
                    # Refuse the archive instead of replacing an already verified member.
                    with open(target, "xb") as out:
                        out.write(data)
                        out.flush()
                        try:
                            os.fsync(out.fileno())
                        except OSError:
                            pass
        except (tarfile.ReadError, OSError, ValueError) as exc:
            raise BackupError("archive_corrupt", f"archive could not be opened: {exc}") from exc

        ops_sqlite = staged / _OPS_FILENAME
        if ops_sqlite.is_file():
            store = None
            try:
                store = OperationalStore(ops_sqlite)
                rows = store.read_ledger()
                rows_json = json.dumps([list(r) for r in rows], sort_keys=True).encode("utf-8")
                actual_sha = _bytes_sha256(rows_json)
                expected_sha = manifest.get("ops_rows_sha256")
                if expected_sha is not None and actual_sha != expected_sha:
                    raise BackupError(
                        "archive_corrupt",
                        f"ops.sqlite rows sha mismatch: expected {expected_sha}, got {actual_sha}",
                    )
            except BackupError:
                raise
            except Exception as exc:
                raise BackupError("archive_corrupt", f"ops.sqlite could not be opened: {exc}") from exc
            finally:
                _release_store_handle(store)

        # The saved home's restore and releases are not this home's. An archive this build makes carries
        # neither (:func:`_archived_freeze_record`), but an older build's can: they leave the staged freeze
        # record before anything moves into the home, so no stop of this restore can leave them there.
        from krellbot.application.live_gate import drop_saved_freeze_history

        drop_saved_freeze_history(staged)
        # Inspect actual names after extraction, including Windows normalization.
        for folder in staged.iterdir():
            if folder.name.casefold() != "run" or not folder.is_dir():
                continue
            for path in folder.iterdir():
                if _is_restore_hold(path.relative_to(staged)) and path.is_file():
                    _discard_saved_agreement(path)

        if home.exists() and not list(home.iterdir()) and (staged.exists()):
            home.rmdir()

        if home.exists():
            raise BackupError("home_not_empty", f"target home already exists: {home}")
        home.mkdir(parents=True, exist_ok=False)

        # Install the config only after the holds, even if copying stops.
        def fail_copy(error: OSError) -> None:
            raise error

        config_files = []
        for root, dirs, files in os.walk(staged, onerror=fail_copy):
            rel = Path(root).relative_to(staged)
            for d in dirs:
                d_target = home / rel / d
                d_target.mkdir(parents=True, exist_ok=True)
                if not _IS_WINDOWS:
                    os.chmod(d_target, 0o700)
            for f in files:
                if not rel.parts and f.casefold() == "config.json":
                    config_files.append(f)
                else:
                    _install_restored_file(staged / rel / f, home / rel / f)
        for name in config_files:
            _install_restored_file(staged / name, home / name)

        fence_now = manifest.get("created_at")
        if type(fence_now) is not int:
            import time as _time

            fence_now = int(_time.time())
        _fence_restored_home(home, now=fence_now)

    return manifest


def verify_home(home: Path, manifest: dict) -> list[str]:
    """Return a list of mismatches between ``home`` and the manifest.

    Empty list means every captured file matches the manifest sha256 and
    size. The signature only checks the file subset the manifest lists;
    it does not surface extra files (e.g. the operator authorization
    record) since those are explicitly excluded. A home whose freeze record
    keeps kill switch history differs there from its own backup, which
    leaves the history out. The same applies to restore holds with saved
    account agreements or journal extents.
    """
    diffs: list[str] = []
    manifest_files = manifest.get("files")
    if not isinstance(manifest_files, list):
        return ["manifest.files is not a list"]
    for entry in manifest_files:
        if not isinstance(entry, dict):
            diffs.append("manifest entry is not an object")
            continue
        rel = entry.get("path")
        expected_sha = entry.get("sha256")
        expected_size = entry.get("size")
        if not isinstance(rel, str):
            diffs.append("manifest entry missing path")
            continue
        target = Path(home) / rel
        if not target.is_file():
            diffs.append(f"missing: {rel}")
            continue
        actual_size = target.stat().st_size
        try:
            recorded_size = int(expected_size) if type(expected_size) in (int, str) else -1
        except ValueError:
            recorded_size = -1
        if recorded_size != actual_size:
            diffs.append(f"size mismatch: {rel}")
            continue
        actual_sha = _file_sha256(target)
        if actual_sha != expected_sha:
            diffs.append(f"sha mismatch: {rel}")
    return diffs
