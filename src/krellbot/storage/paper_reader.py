"""One paper tick's preflight handle, for fresh ledger reads only."""

from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from pathlib import Path

from krellbot.storage.database import OperationalStore, StoreCorrupt, _classify_operational_error


def _if_present(path: Path) -> os.stat_result | None:
    try:
        return path.stat()
    except FileNotFoundError:
        return None


def _stamp(file: os.stat_result) -> tuple[int, int, int]:
    return file.st_size, file.st_mtime_ns, file.st_ctime_ns


class _PaperReadStore(OperationalStore):
    """Validate the main file independently of any cached or WAL pages."""

    def _validate_header(self, *, allow_empty: bool) -> None:
        if os.name == "nt":
            return super()._validate_header(allow_empty=allow_empty)
        # On POSIX, closing a raw descriptor can release another connection's
        # byte-range locks. Let SQLite's VFS manage this descriptor too.
        # A WAL page can mask damage to the main file. Only this one-shot
        # header probe bypasses the WAL. All ledger reads use normal locking.
        uri = self.path.absolute().as_uri() + "?mode=ro&immutable=1&cache=private"
        try:
            with closing(sqlite3.connect(uri, uri=True, isolation_level=None, timeout=0.05)) as probe:
                pages = probe.execute("PRAGMA page_count").fetchone()[0]
        except sqlite3.OperationalError as exc:
            raise _classify_operational_error(exc) from exc
        except sqlite3.DatabaseError as exc:
            raise StoreCorrupt("database header is not sqlite") from exc
        if not pages and not (allow_empty and self.path.stat().st_size == 0):
            raise StoreCorrupt("database header is not sqlite")


class PaperTickReader:
    """Borrow the preflight handle for reads, never for writes.

    No shared pool, row cache, cursor or read transaction survives a read.
    Construction inside tick_store_scope gives even the fallback stores the
    ordinary tick lifetime. Writers always have their own stores.
    """

    def __init__(self, path: Path) -> None:
        self._store = _PaperReadStore(path)
        self._wal_path = path.with_name(path.name + "-wal")
        try:
            before = _if_present(path)
            self._conn = self._store.connect()
            self._db = path.stat()
            self._wal = _if_present(self._wal_path)
        except OSError as exc:
            raise StoreCorrupt(f"paper preflight unavailable: {exc}") from exc
        if before is not None and not os.path.samestat(before, self._db):
            raise StoreCorrupt("operational store changed during preflight")
        self._existing = before is not None

    def for_path(self, path: Path) -> OperationalStore:
        """Recheck after callbacks. SQLite, not timestamps, supplies each fresh snapshot."""
        if path != self._store.path:
            raise StoreCorrupt("paper reader belongs to another home")
        try:
            # Use fresh Path.stat throughout, including on Windows where
            # directory entries may lack file IDs.
            current = path.stat()
            if not os.path.samestat(current, self._db) or current.st_size < 100:
                raise StoreCorrupt("operational store replaced or truncated during tick")
            if self._wal is None:
                return _PaperReadStore(path)
            wal = self._wal_path.stat()
        except OSError as exc:
            raise StoreCorrupt(f"paper reader unavailable: {exc}") from exc
        if not os.path.samestat(wal, self._wal):
            raise StoreCorrupt("operational WAL replaced during tick")
        if not self._existing or not self._db.st_ino or not self._wal.st_ino:
            return _PaperReadStore(path)
        if self._conn.in_transaction or _stamp(current) != _stamp(self._db) or _stamp(wal) != _stamp(self._wal):
            # Never borrow a transaction's snapshot. Revalidate a changed
            # database with the normal independent opener.
            return _PaperReadStore(path)
        # A same-size overwrite may not advance a timestamp.
        self._store._validate_header(allow_empty=False)
        return self._store
