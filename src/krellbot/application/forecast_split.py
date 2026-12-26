"""Frozen, family-aware research splits with a one-way, explicit test reveal."""

from __future__ import annotations

import hashlib
import json
from contextlib import closing
from pathlib import Path

from krellbot.application.forecasts import EVIDENCE, HORIZONS, _decided_ms, _pairs, _records
from krellbot.execution.family_risk import saved_links
from krellbot.storage.database import OperationalStore

# Everything a market reading added to a record. While the holdout is sealed, a
# record outside training shows none of it, and all such records look alike.
_OBSERVED = frozenset({"outcome", "outcome_ms", "target_yes", "close_ms", "event_ticker", "events", *EVIDENCE})
_WITHHELD = {"outcome": "withheld", "outcome_ms": None, "target_yes": None, **EVIDENCE}
_PARTS = ("train", "test", "purged")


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


def _scorable(row):
    """A settled forecast whose stored proof still meets the registry's lead-time rule.

    A record without that proof, such as one written before the registry kept
    evidence, is unverified and never scored.
    """
    lead, declared, decided = HORIZONS.get(row["horizon"]), row["declared_ms"], _decided_ms(row)
    if row.get("outcome") != "settled" or row.get("target_yes") not in ("0", "1") or lead is None:
        return False
    if not isinstance(row.get("probability_yes"), str):
        return False
    if any(type(row.get(k)) is not int for k in ("outcome_ms", "close_ms", "undecided_ms")):
        return False
    if decided is not None and (type(decided) is not int or decided <= declared):
        return False
    proof = row["undecided_ms"]
    return declared < proof < row["close_ms"] and declared + lead <= proof


def grouped_split(rows, *, cutoff_ms, embargo_ms, links=()):
    if type(cutoff_ms) is not int or type(embargo_ms) is not int or not 0 <= embargo_ms < cutoff_ms:
        raise ValueError("Invalid split boundary.")
    rows = list(rows)
    events = {}
    for row in rows:
        key = row.get("provider"), row.get("market_id"), row.get("horizon")
        if not all(isinstance(part, str) for part in key) or any(
            type(row.get(k)) is not int for k in ("declared_ms", "as_of_ms")
        ):
            raise ValueError("Invalid forecast record.")
        if key in events:
            raise ValueError("Duplicate forecast in split.")
        # A record with an outcome joins every event its readings named. A record
        # saved before readings kept them has only its outcome's event.
        ticker, named = row.get("event_ticker"), row.get("events", [])
        events[key] = []
        if isinstance(ticker, str) and ticker:
            if not isinstance(named, list) or not all(isinstance(name, str) and name for name in named):
                raise ValueError("Invalid forecast record.")
            events[key] = [row["provider"] + ":" + name for name in (ticker, *named)]
    resolve = _groups([*links, *events.values()])
    grouped = {}
    for row in rows:
        names = events[_identity(row)]
        group = resolve(names[0]) if names else ""
        grouped.setdefault(group, []).append({**row, "group": group or None})
    result = {part: [] for part in _PARTS}
    for group, members in sorted(grouped.items()):
        held = any(
            r["declared_ms"] >= cutoff_ms
            or type(r.get("close_ms")) is not int
            or type(r.get("outcome_ms")) is not int
            or max(r["close_ms"], r["outcome_ms"]) >= cutoff_ms - embargo_ms
            for r in members
        )
        for row in sorted(members, key=_identity):
            if not group or not _scorable(row):
                bucket = "purged"
            elif held and min(row["declared_ms"], row["as_of_ms"]) >= cutoff_ms:
                bucket = "test"
            elif not held and max(row["outcome_ms"], row["close_ms"]) < cutoff_ms - embargo_ms:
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


def _sealed(data):
    """The stored cohort has the shape this version writes."""
    if not isinstance(data, dict) or data.get("version") != 1:
        return False
    if any(type(data.get(k)) is not int for k in ("cutoff_ms", "embargo_ms", "family_revision")):
        return False
    return all(
        isinstance(data.get(part), list)
        and all(
            isinstance(row, dict) and all(isinstance(row.get(k), str) for k in ("provider", "market_id", "horizon"))
            for row in data[part]
        )
        for part in _PARTS
    )


def _read(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='forecast_holdout_v1'").fetchone():
        return None
    record = db.execute("SELECT payload,digest,revealed FROM forecast_holdout_v1 WHERE singleton=1").fetchone()
    if not record:
        raise ValueError("Incomplete holdout.")
    payload, digest, revealed = record
    if type(revealed) is not int or revealed not in (0, 1):
        raise ValueError("Invalid holdout state.")
    if type(payload) is not str or hashlib.sha256(payload.encode()).hexdigest() != digest:
        raise ValueError("Inconsistent holdout.")
    try:
        data = json.loads(payload)
    except RecursionError as exc:
        raise ValueError("Inconsistent holdout.") from exc
    if not _sealed(data):
        raise ValueError("Inconsistent holdout.")
    return data, digest, bool(revealed)


def mask(db, rows):
    """While sealed, a record outside training shows only its declaration."""
    seal = _read(db)
    if seal is None or seal[2]:
        return rows
    visible = {_identity(r) for r in seal[0]["train"]}
    return [
        row if _identity(row) in visible else {**{k: v for k, v in row.items() if k not in _OBSERVED}, **_WITHHELD}
        for row in rows
    ]


class FrozenSplit:
    def __init__(self, home):
        self.path = Path(home) / "ops.sqlite"

    def lock(self, cutoff_ms, *, embargo_ms):
        if type(cutoff_ms) is not int or type(embargo_ms) is not int or not 0 <= embargo_ms < cutoff_ms:
            raise ValueError("Invalid split boundary.")
        store = OperationalStore(self.path)
        with closing(store.connect()), store.transaction() as db:
            existing = _read(db)
            if existing:
                data, digest, revealed = existing
                if revealed or (data["cutoff_ms"], data["embargo_ms"]) != (cutoff_ms, embargo_ms):
                    raise ValueError("Forecast holdout already locked.")
            else:
                # Links from every saved revision, so removing one later never splits a group.
                revision, links = saved_links(db)
                try:
                    split = grouped_split(_records(db), cutoff_ms=cutoff_ms, embargo_ms=embargo_ms, links=links)
                except (KeyError, TypeError, AttributeError, RecursionError) as exc:
                    raise ValueError("Unreadable forecast registry.") from exc
                # The refusal can say that no later forecast was scorable, but nothing more.
                if not split["test"] or not split["train"]:
                    raise ValueError("Need eligible independent training and test events.")
                from krellbot.application.forecast_scores import bind_benchmarks

                bind_benchmarks(self.path.parent, split, _pairs(db))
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
            # How the held rows divide between test and purged depends on their
            # outcomes, so only their total is shown before the reveal.
            return {
                "train": data["train"],
                "sha256": digest,
                "counts": {"train": len(data["train"]), "held": len(data["test"]) + len(data["purged"])},
            }

    def reveal(self, expected):
        store = OperationalStore(self.path)
        with closing(store.connect()), store.transaction() as db:
            existing = _read(db)
            if not existing or type(expected) is not str or existing[1] != expected:
                raise ValueError("Holdout identity mismatch.")
            data, digest, _ = existing
            db.execute("UPDATE forecast_holdout_v1 SET revealed=1 WHERE singleton=1")
            return {**data, "sha256": digest}
