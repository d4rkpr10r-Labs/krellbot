"""Append-only, local capture archive. Outside both operational ledgers."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path


class ObservationStore:
    @staticmethod
    def exists(home: Path) -> bool:
        return (home / "markets" / "observations-v1.sqlite3").is_file()

    def __init__(self, home: Path, *, read_only=False):
        self.path = home / "markets" / "observations-v1.sqlite3"
        self.read_only = read_only
        if self.path.exists() or read_only:
            with closing(self._connect(read_only=True)) as conn:
                conn.execute(
                    "SELECT sequence, observed_ms, next_due_ms, expires_ms, rules_digest, gap, sample FROM observation_v1 LIMIT 0"
                )
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS observation_v1 (
                provider TEXT NOT NULL, market_id TEXT NOT NULL, sequence INTEGER NOT NULL,
                observed_ms INTEGER NOT NULL, next_due_ms INTEGER NOT NULL, expires_ms INTEGER,
                rules_digest TEXT, gap TEXT, sample TEXT,
                PRIMARY KEY(provider,market_id,sequence),
                UNIQUE(provider,market_id,observed_ms)
            ) WITHOUT ROWID""")

    def _connect(self, *, read_only=False):
        if read_only or self.read_only:
            conn = sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)
        else:
            conn = sqlite3.connect(self.path)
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

    def at_or_before(self, provider, market_id, stamp):
        """Select one observed state including gaps, regardless of later archive length."""
        with closing(self._connect(read_only=True)) as conn:
            row = conn.execute(
                """SELECT * FROM observation_v1 WHERE provider=? AND market_id=? AND observed_ms<=?
                   ORDER BY observed_ms DESC LIMIT 1""",
                (provider, market_id, stamp),
            ).fetchone()
            if row is None:
                return None
            return {**row, "sample": json.loads(row["sample"]) if row["sample"] is not None else None}

    def from_sequence(self, provider, market_id, sequence, *, limit):
        """Read a bounded forward window, including gaps, anchored at an explicit local sequence."""
        if (
            type(sequence) is not int
            or not 1 <= sequence <= 2**53 - 1
            or type(limit) is not int
            or not 1 <= limit <= 64
        ):
            raise ValueError("Invalid archive window.")
        with closing(self._connect(read_only=True)) as conn:
            rows = conn.execute(
                """SELECT * FROM observation_v1 WHERE provider=? AND market_id=? AND sequence>=?
                   ORDER BY sequence LIMIT ?""",
                (provider, market_id, sequence, limit),
            )
            return [{**row, "sample": json.loads(row["sample"]) if row["sample"] is not None else None} for row in rows]

    def heads(self, keys):
        with closing(self._connect()) as conn:
            return {key: dict(row) for key in keys if (row := self._last(conn, *key))}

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
