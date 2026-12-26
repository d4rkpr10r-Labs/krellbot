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
# A series' newest row, through the primary key.
_NEWEST = " FROM observation_v1 WHERE provider=? AND market_id=? ORDER BY sequence DESC LIMIT 1"
# A row's observation as bytes, so text that is not UTF-8 cannot fail the statement. Only text of at most ? bytes,
# the type ``append`` writes, is returned. SQLite reads a larger value to measure it, but never returns it.
_BOUNDED = "CASE WHEN typeof(sample)='text' AND length(CAST(sample AS BLOB)) <= ? THEN CAST(sample AS BLOB) END"
_LATEST_ROW = "SELECT sequence,observed_ms,next_due_ms,expires_ms,rules_digest,gap," + _BOUNDED + " AS sample" + _NEWEST


def _encoded(sample):
    """The exact text ``append`` stores for an observation."""
    return json.dumps(sample, sort_keys=True, allow_nan=False, separators=(",", ":"))


def _parsed(data):
    """A stored observation, or None unless its bytes are exactly the text ``append`` writes for what they hold."""
    try:
        sample = json.loads(data.decode()) if data else None
        return sample if sample is None or _encoded(sample).encode() == data else None
    except (ValueError, RecursionError):
        return None


class ObservationStore:
    @staticmethod
    def exists(home: Path) -> bool:
        return os.path.lexists(home / _ARCHIVE)

    def __init__(self, home: Path, *, read_only=False, timeout=5.0):
        self.home = home
        self.path = home / _ARCHIVE
        self.read_only = read_only
        # Seconds a connection waits for another connection's lock before SQLite reports the archive locked.
        self.timeout = timeout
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

        A crash leaves at most a temporary file, never a partial archive. One
        creator at a time puts an archive in place, and only where no file is: a
        file that got there first is kept and then checked. A journal left beside
        a removed archive is refused, because SQLite would roll its old pages
        into the new archive. A rival's live journal never blocks, because the
        rival's archive is already in place.
        """
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(dir=self.path.parent, prefix=self.path.name + ".", suffix=".tmp")
        os.close(fd)
        try:
            with closing(sqlite3.connect(temporary)) as conn:
                conn.execute(_SCHEMA)
            with TickLock(self.home, "observation-archive") as acquired:
                if os.path.lexists(self.path):
                    return
                if not acquired:
                    raise BlockingIOError("The capture archive is being created.")
                if any(os.path.lexists(f"{self.path}{suffix}") for suffix in ("-journal", "-wal")):
                    raise sqlite3.OperationalError("A journal from a removed capture archive is in the way.")
                try:
                    # Neither os.link nor os.rename on Windows replaces a file.
                    (os.rename if sys.platform == "win32" else os.link)(temporary, self.path)
                except OSError:
                    # Some drives have no hard links. A POSIX rename replaces a file, so
                    # check first. The lock keeps other creators out until the rename.
                    if not os.path.lexists(self.path):
                        os.rename(temporary, self.path)
        finally:
            with suppress(OSError):
                os.unlink(temporary)

    def _connect(self):
        # Never creates the file, so an archive that disappears is not restarted
        # empty. Only a writable connection rolls back a commit a crash interrupted.
        mode = "ro" if self.read_only else "rw"
        conn = sqlite3.connect(f"{self.path.resolve().as_uri()}?mode={mode}", uri=True, timeout=self.timeout)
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
        now_ms: int | None = None,
    ) -> bool:
        """Add the next row of a series. False, with nothing written, when the last row is not earlier.

        With ``now_ms``, a last row stamped after it cannot be real: the clock has stepped back
        since. The new row then follows it in sequence although its time is earlier, and a time
        the series already holds is refused.
        """
        if not provider or not market_id or type(observed_ms) is not int or observed_ms < 0:
            raise ValueError("Invalid observation identity.")
        if sample is None and not gap:
            raise ValueError("An absent observation requires a gap reason.")
        data = _encoded(sample) if sample is not None else None
        with closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            previous = self._last(conn, provider, market_id)
            stepped_back = now_ms is not None and previous is not None and previous["observed_ms"] > now_ms
            if previous and previous["observed_ms"] >= observed_ms and not stepped_back:
                return False
            if now_ms is not None:
                taken = conn.execute(
                    "SELECT 1 FROM observation_v1 WHERE provider=? AND market_id=? AND observed_ms=?",
                    (provider, market_id, observed_ms),
                ).fetchone()
                if taken:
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

    def latest_sample_or_gap(self, provider, market_id, gap, *, within):
        """The newest row that holds a sample or this gap among the series' last ``within`` rows, or None.

        The walk back from the newest row stops at the first such row, so it reads at most ``within`` rows.
        """
        if type(within) is not int or within < 1:
            raise ValueError("Invalid observation window.")
        with closing(self._connect()) as conn:
            head = self._last(conn, provider, market_id)
            if head is None or type(head["sequence"]) is not int:
                return None
            row = conn.execute(
                """SELECT * FROM observation_v1 WHERE provider=? AND market_id=? AND sequence>?
                   AND (sample IS NOT NULL OR gap=?) ORDER BY sequence DESC LIMIT 1""",
                (provider, market_id, head["sequence"] - within, gap),
            ).fetchone()
        if row is None:
            return None
        return {**row, "sample": json.loads(row["sample"]) if row["sample"] is not None else None}

    def latest_samples(self, keys, *, limit):
        """Each key's newest row: its time, gap and observation, in one short statement per key.

        The observation reads as None when the row holds none, holds more than ``limit`` bytes, which Python never
        receives, or holds anything but the text ``append`` writes. Such an observation never stops the other keys.
        """
        with closing(self._connect()) as conn:
            for key in keys:
                rows = conn.execute("SELECT observed_ms,gap," + _BOUNDED + _NEWEST, (limit, *key)).fetchall()
                observed, gap, data = rows[0] if rows else (None, None, None)
                yield key, observed, gap, _parsed(data)

    def latest_rows(self, keys, *, limit):
        """Each key's newest row, None for an empty series: the columns ``heads`` reads and the observation as
        ``latest_samples`` reads it, all from one statement, so a row added meanwhile never mixes in."""
        with closing(self._connect()) as conn:
            for key in keys:
                rows = conn.execute(_LATEST_ROW, (limit, *key)).fetchall()
                yield key, {**rows[0], "sample": _parsed(rows[0]["sample"])} if rows else None

    def history(self, provider, market_id, *, limit=None, samples_only=False):
        """Read the latest N in chronological order. Default to all observations, including gaps."""
        if limit is not None and (type(limit) is not int or not 1 <= limit <= 100_000):
            raise ValueError("Invalid observation window.")
        query = "SELECT * FROM observation_v1 WHERE provider=? AND market_id=?"
        if samples_only:
            query += " AND sample IS NOT NULL"
        with closing(self._connect()) as conn:
            rows = conn.execute(
                query + " ORDER BY sequence DESC LIMIT ?", (provider, market_id, -1 if limit is None else limit)
            )
            parsed = [
                {**row, "sample": json.loads(row["sample"]) if row["sample"] is not None else None} for row in rows
            ]
            parsed.reverse()
            return parsed
