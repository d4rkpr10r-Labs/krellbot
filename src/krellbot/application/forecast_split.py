"""Frozen, family-aware research splits with a one-way, explicit test reveal."""

from __future__ import annotations

import hashlib
import json
from contextlib import closing
from pathlib import Path

from krellbot.execution.family_risk import policy
from krellbot.storage.database import OperationalStore


def _identity(row):
    return row["provider"], row["market_id"], row["horizon"]


def _groups(links):
    # Policy groups may overlap. Collapse all components first, including
    # bridge events without any declarations in this registry.
    parent = {}

    def root(key):
        while key in parent:
            key = parent[key]
        return key

    for members in links:
        keys = {root(m) for m in members}
        if keys:
            leader = min(keys)
            for key in keys - {leader}:
                parent[key] = leader
    return root


def grouped_split(rows, *, cutoff_ms, embargo_ms, links=()):
    if type(cutoff_ms) is not int or type(embargo_ms) is not int or not 0 <= embargo_ms < cutoff_ms:
        raise ValueError("Invalid split boundary.")
    resolve = _groups(links)
    grouped = {}
    seen = set()
    for row in rows:
        key = _identity(row)
        if key in seen:
            raise ValueError("Duplicate forecast in split.")
        seen.add(key)
        ticker = row.get("event_ticker")
        group = resolve(row["provider"] + ":" + ticker) if ticker else ""
        grouped.setdefault(group, []).append({**row, "group": group or None})
    result = {"train": [], "test": [], "purged": []}
    for group, members in sorted(grouped.items()):
        held = any(
            r["declared_ms"] >= cutoff_ms
            or type(r.get("close_ms")) is not int
            or type(r.get("outcome_ms")) is not int
            or max(r["close_ms"], r["outcome_ms"]) >= cutoff_ms - embargo_ms
            for r in members
        )
        for row in sorted(members, key=_identity):
            end = row.get("outcome_ms")
            if not group or row["outcome"] != "settled" or row["probability_yes"] is None or type(end) is not int:
                bucket = "purged"
            elif held and min(row["declared_ms"], row["as_of_ms"]) >= cutoff_ms:
                bucket = "test"
            elif not held and max(end, row["close_ms"]) < cutoff_ms - embargo_ms:
                bucket = "train"
            else:
                bucket = "purged"
            result[bucket].append(row)
    return result


def past_inputs(row, frames):
    """Withhold settlement, later books, revisions and same-decision ticks."""
    limit = min(row["as_of_ms"], row["declared_ms"] - 1, row["close_ms"] - 1)
    for frame in frames:
        market = frame["market"]
        if (
            market["lifecycle"] != "open"
            or market.get("result")
            or market.get("settlement_value") is not None
            or market.get("settled_ts_ms") is not None
        ):
            continue
        book = frame["book"]
        if book is None:
            continue
        seen = frame["captured_at_ms"]
        if 0 <= market["observed_at_ms"] <= seen <= limit and 0 <= book["observed_at_ms"] <= seen:
            yield frame


def _read(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='forecast_holdout_v1'").fetchone():
        return None
    record = db.execute("SELECT payload,digest,revealed FROM forecast_holdout_v1 WHERE singleton=1").fetchone()
    if not record:
        raise ValueError("Incomplete holdout.")
    payload, digest, revealed = record
    if type(revealed) is not int or revealed not in (0, 1):
        raise ValueError("Invalid holdout state.")
    if hashlib.sha256(payload.encode()).hexdigest() != digest:
        raise ValueError("Inconsistent holdout.")
    return json.loads(payload), digest, bool(revealed)


def mask(db, rows):
    seal = _read(db)
    if seal is None or seal[2]:
        return rows
    data = seal[0]
    visible = {_identity(r) for r in data["train"]}
    return [
        row if _identity(row) in visible else {**row, "outcome": "withheld", "outcome_ms": None, "target_yes": None}
        for row in rows
    ]


def _snapshot(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='forecast_v1'").fetchone():
        return []
    return [
        {**json.loads(d), **json.loads(o)}
        for d, o in db.execute("SELECT declaration,outcome FROM forecast_v1 ORDER BY provider,market,horizon")
    ]


class FrozenSplit:
    def __init__(self, home):
        self.path = Path(home) / "ops.sqlite"

    def lock(self, cutoff_ms, *, embargo_ms):
        store = OperationalStore(self.path)
        with closing(store.connect()), store.transaction() as db:
            existing = _read(db)
            if existing:
                data, digest, revealed = existing
                if revealed or (data["cutoff_ms"], data["embargo_ms"]) != (cutoff_ms, embargo_ms):
                    raise ValueError("Forecast holdout already locked.")
            else:
                revision, limits = policy(db)
                split = grouped_split(
                    _snapshot(db), cutoff_ms=cutoff_ms, embargo_ms=embargo_ms, links=[g["events"] for g in limits]
                )
                if not split["test"] or not split["train"]:
                    raise ValueError("Need eligible independent training and test events.")
                from krellbot.application.forecast_scores import bind_benchmarks

                bind_benchmarks(self.path.parent, split)
                data = {
                    "version": 1,
                    "cutoff_ms": cutoff_ms,
                    "embargo_ms": embargo_ms,
                    "family_revision": revision,
                    **split,
                }
                payload = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)
                digest = hashlib.sha256(payload.encode()).hexdigest()
                db.execute(
                    "CREATE TABLE forecast_holdout_v1(singleton INTEGER PRIMARY KEY CHECK(singleton=1), payload TEXT, digest TEXT, revealed INTEGER)"
                )
                db.execute("INSERT INTO forecast_holdout_v1 VALUES(1,?,?,0)", (payload, digest))
            return {
                "train": data["train"],
                "sha256": digest,
                "counts": {k: len(data[k]) for k in ("train", "test", "purged")},
            }

    def reveal(self, expected):
        store = OperationalStore(self.path)
        with closing(store.connect()), store.transaction() as db:
            existing = _read(db)
            if not existing or existing[1] != expected:
                raise ValueError("Holdout identity mismatch.")
            data, digest, _ = existing
            db.execute("UPDATE forecast_holdout_v1 SET revealed=1 WHERE singleton=1")
            return {**data, "sha256": digest}
