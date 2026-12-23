"""Append-only, local capture archive. Outside both operational ledgers."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
from contextlib import closing, suppress
from pathlib import Path

from krellbot.run.lock import TickLock

_ARCHIVE = Path("markets") / "observations-v1.sqlite3"
_SCHEMA = """CREATE TABLE observation_v1 (
    provider TEXT NOT NULL, market_id TEXT NOT NULL, sequence INTEGER NOT NULL,
    observed_ms INTEGER NOT NULL, next_due_ms INTEGER NOT NULL, expires_ms INTEGER,
    rules_digest TEXT, gap TEXT, sample TEXT,
    PRIMARY KEY(provider,market_id,sequence),
    UNIQUE(provider,market_id,observed_ms)
) WITHOUT ROWID"""


class ObservationStore:
    @staticmethod
    def exists(home: Path) -> bool:
        return os.path.lexists(home / _ARCHIVE)

    def __init__(self, home: Path, *, read_only=False):
        self.home = home
        self.path = home / _ARCHIVE
        self.read_only = read_only
        if not read_only and not self.exists(home):
            self._create()
        # Whatever is at the archive path must already be an archive. An empty or
        # damaged file is refused here and never initialized in place.
        with closing(self._connect()) as conn:
            conn.execute(
                "SELECT sequence, observed_ms, next_due_ms, expires_ms, rules_digest, gap, sample FROM observation_v1 LIMIT 0"
            )

    def _create(self):
        """Initialize a new archive under a unique temporary name, then put it in place.

        A crash leaves at most a temporary file, never a partial archive. A file
        that another process put at the archive path first is kept and then
        checked: neither os.link nor os.rename on Windows replaces one.
        """
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(dir=self.path.parent, prefix=self.path.name + ".", suffix=".tmp")
        os.close(fd)
        try:
            with closing(sqlite3.connect(temporary)) as conn:
                conn.execute(_SCHEMA)
            try:
                (os.rename if sys.platform == "win32" else os.link)(temporary, self.path)
            except FileExistsError:
                pass
            except OSError:
                # Some drives have no hard links. There, one creator at a time checks and renames.
                with TickLock(self.home, "observation-archive") as acquired:
                    if not acquired:
                        raise BlockingIOError("The capture archive is being created.") from None
                    if not os.path.lexists(self.path):
                        os.rename(temporary, self.path)
        finally:
            with suppress(OSError):
                os.unlink(temporary)

    def _connect(self):
        # Never creates the file, so an archive that disappears is not restarted
        # empty. Only a writable connection rolls back a commit a crash interrupted.
        mode = "ro" if self.read_only else "rw"
        conn = sqlite3.connect(f"{self.path.resolve().as_uri()}?mode={mode}", uri=True)
        conn.row_factory = sqlite3.Row
        return conn

    def append(
        self,
        provider,
        market_id,
        *,
        sample: dict | None,
        observed_ms: int,
        rules_digest: str | None,
        next_due_ms: int,
        expires_ms: int | None,
        gap: str | None = None,
    ) -> bool:
        if not provider or not market_id or type(observed_ms) is not int or observed_ms < 0:
            raise ValueError("Invalid observation identity.")
        if sample is None and not gap:
            raise ValueError("An absent observation requires a gap reason.")
        data = (
            json.dumps(sample, sort_keys=True, allow_nan=False, separators=(",", ":")) if sample is not None else None
        )
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            previous = self._last(conn, provider, market_id)
            if previous and previous["observed_ms"] >= observed_ms:
                return False
            sequence = previous["sequence"] + 1 if previous else 1
            conn.execute(
                "INSERT INTO observation_v1 VALUES (?,?,?,?,?,?,?,?,?)",
                (provider, market_id, sequence, observed_ms, next_due_ms, expires_ms, rules_digest, gap, data),
            )
            return True

    @staticmethod
    def _last(conn, provider, market_id):
        return conn.execute(
            """SELECT sequence,observed_ms,next_due_ms,expires_ms,rules_digest,gap FROM observation_v1
               WHERE provider=? AND market_id=? ORDER BY sequence DESC LIMIT 1""",
            (provider, market_id),
        ).fetchone()

    def heads(self, keys):
        with closing(self._connect()) as conn:
            return {key: dict(row) for key in keys if (row := self._last(conn, *key))}

    def history(self, provider, market_id):
        with closing(self._connect()) as conn:
            rows = conn.execute(
                "SELECT * FROM observation_v1 WHERE provider=? AND market_id=? ORDER BY sequence",
                (provider, market_id),
            )
            return [{**row, "sample": json.loads(row["sample"]) if row["sample"] is not None else None} for row in rows]
