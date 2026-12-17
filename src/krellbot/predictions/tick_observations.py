"""Two durable representations for the same comparison evidence, readable together."""

from __future__ import annotations

import hashlib
import json

INLINE = "inline-v1"
SIDECAR = "sidecar-v1"


def _digest(sequence, run_id, request_id, decision, comparison):
    # Bind the exact payloads and their association, including relative insertion order.
    data = [SIDECAR, sequence, run_id, request_id, decision, comparison]
    return hashlib.sha256(json.dumps(data, separators=(",", ":")).encode()).hexdigest()


def attach(db, run_id, request_id, decision, comparison):
    """Persist within the same transaction as the decision and current run projection."""
    if not db.in_transaction:
        raise ValueError("comparison_requires_tick_transaction")
    db.execute("""CREATE TABLE IF NOT EXISTS prediction_tick_observations(
        sequence INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id TEXT NOT NULL, request_id TEXT NOT NULL,
        format TEXT NOT NULL, comparison TEXT NOT NULL, sha256 TEXT,
        UNIQUE(run_id, request_id),
        FOREIGN KEY(run_id, request_id) REFERENCES prediction_ticks(run_id, request_id)
    )""")
    row = db.execute(
        """INSERT INTO prediction_tick_observations(run_id,request_id,format,comparison)
        VALUES(?,?,?,?)""",
        (run_id, request_id, SIDECAR, comparison),
    )
    sequence = row.lastrowid
    db.execute(
        "UPDATE prediction_tick_observations SET sha256=? WHERE sequence=?",
        (_digest(sequence, run_id, request_id, decision, comparison), sequence),
    )


def read(db, run_id, request_id, raw):
    """Unannotated historical decisions stay unannotated. Never assume an attachment is valid."""
    decision = json.loads(raw)
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='prediction_tick_observations'"
    ).fetchone():
        return decision
    row = db.execute(
        """SELECT sequence,format,comparison,sha256 FROM prediction_tick_observations
                       WHERE run_id=? AND request_id=?""",
        (run_id, request_id),
    ).fetchone()
    if row is None:
        return decision
    sequence, version, data, checksum = row
    if (
        version != SIDECAR
        or not isinstance(decision, dict)
        or "comparison" in decision
        or decision.get("request_id") != request_id
        or checksum != _digest(sequence, run_id, request_id, raw, data)
    ):
        raise ValueError("invalid_comparison_attachment")
    return {**decision, "comparison": json.loads(data)}
