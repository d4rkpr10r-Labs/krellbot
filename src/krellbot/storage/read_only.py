"""Read a checkpointed or active operational database without initializing it."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import TypeVar

T = TypeVar("T")


def read_sqlite_snapshot(path: Path, reader: Callable[[sqlite3.Connection], T], *, missing: T) -> T:
    if not path.is_file():
        return missing
    wal = path.with_name(path.name + "-wal")
    try:
        logged = wal.stat().st_size > 0
    except FileNotFoundError:
        logged = False
    uri = path.resolve().as_uri()

    def read(mode: str) -> T:
        with closing(sqlite3.connect(uri + "?" + mode, uri=True)) as db:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
            return reader(db)

    # Immutable reads do not create empty WAL/SHM files. An active WAL
    # requires a locking reader to see committed frames. A checkpoint racing
    # an immutable read may transiently invalidate its view, so retry locked.
    if not logged:
        try:
            return read("immutable=1")
        except sqlite3.DatabaseError:
            pass
    return read("mode=ro")
