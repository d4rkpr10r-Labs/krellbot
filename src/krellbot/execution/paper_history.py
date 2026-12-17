"""Paper entry identity shared by revision Apply and the pre-buy check."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

MAX_ROWS = 32768
MAX_RECORD_BYTES = 65536
MAX_HISTORY_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class StrategyIntents:
    """What the Outbox holds for one strategy on one pair (``_strategy_intents``)."""

    bars: list[SimpleNamespace]
    last_entry_bar: int | None
    coids: frozenset[str]


def entry_history(home: Path, *, pack_id: str, pair: str, venue: str) -> StrategyIntents | None:
    """Read one bounded snapshot. Never infer absence from a truncated window."""
    path = home / "ops.sqlite"
    try:
        path.stat()
    except FileNotFoundError:
        # A first paper order creates the operational store.
        return StrategyIntents([], None, frozenset())
    except OSError:
        return None
    rows = []
    remaining = MAX_HISTORY_BYTES
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.05)) as db:
            # Bound visited rows too. Filtering by kind before LIMIT would
            # scan an arbitrarily long ledger without a kind index.
            cursor = db.execute(
                """
                SELECT id, CASE WHEN length(CAST(kind AS BLOB)) <= 128 THEN kind END, CASE WHEN length(CAST(payload AS BLOB)) <= ? THEN payload END
                FROM ledger ORDER BY id DESC LIMIT ?
            """,
                (MAX_RECORD_BYTES, MAX_ROWS + 1),
            )
            for index, (row_id, kind, payload) in enumerate(cursor):
                if index == MAX_ROWS or not isinstance(kind, str) or not isinstance(payload, str):
                    return None
                remaining -= len(payload.encode("utf-8"))
                if remaining < 0:
                    return None
                if kind in ("outbox", "intent_resolved"):
                    rows.append((row_id, kind, payload))
    except (sqlite3.Error, OSError, UnicodeError, RuntimeError):
        return None
    return collect_intents(rows, pack_id=pack_id, pair=pair, venue=venue)


def collect_intents(rows: list[tuple[int, str, str]], *, pack_id: str, pair: str, venue: str) -> StrategyIntents | None:
    bars: set[int] = set()
    entry_bars: set[int] = set()
    coids: set[str] = set()
    resolved: dict[str, int] = {}
    for row_id, kind, payload in rows:
        if kind == "intent_resolved":
            try:
                key = json.loads(payload)["coid"]
                if not isinstance(key, str) or not key.strip():
                    return None
                resolved[key] = max(row_id, resolved.get(key, -1))
            except (ValueError, TypeError, KeyError, RecursionError):
                return None
    for row_id, kind, payload in rows:
        if kind != "outbox":
            continue
        try:
            record = json.loads(payload)
            coid = record.get("coid")
            if not isinstance(coid, str) or not coid.strip():
                return None
            coids.add(coid)
            if record.get("mode") == "live":
                continue
            origin = record.get("venue")
            if isinstance(origin, str) and origin and origin != venue:
                continue
            if record.get("sent") is False:
                if resolved.get(coid, -1) > row_id:
                    continue
                return None
            if record.get("sent") is not True:
                return None
            body = json.loads(record["body"])
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            return None
        if not isinstance(body, dict):
            return None
        symbol = body.get("pair")
        if isinstance(symbol, str) and symbol and symbol != pair:
            continue
        if body.get("kind") not in ("entry", "exit", "stop"):
            return None
        if body["kind"] == "entry":
            owner = body.get("pack_id")
            if (
                not isinstance(owner, str)
                or not owner.strip()
                or symbol != pair
                or type(body.get("bar_ts")) is not int
                or body["bar_ts"] < 0
                or not isinstance(body.get("pack_version"), str)
                or not body["pack_version"].strip()
                or (origin is not None and origin != venue)
            ):
                return None
        if body.get("pack_id") != pack_id or body.get("pair") != pair:
            continue
        bar_ts = body.get("bar_ts")
        if not isinstance(bar_ts, int) or isinstance(bar_ts, bool):
            continue
        bars.add(bar_ts)
        recorded_venue = record.get("venue")
        if body.get("kind") == "entry" and (not isinstance(recorded_venue, str) or recorded_venue == venue):
            entry_bars.add(bar_ts)
    return StrategyIntents(
        bars=[SimpleNamespace(ts_ms=ts) for ts in sorted(bars)],
        last_entry_bar=max(entry_bars, default=None),
        coids=frozenset(coids),
    )
