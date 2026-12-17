"""Paper entry identity shared by revision Apply and the pre-buy check."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from krellbot.storage.database import OperationalStore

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
    try:
        limits = (venue, pair, MAX_ROWS, MAX_RECORD_BYTES, MAX_HISTORY_BYTES)
        rows = OperationalStore(path, order_history_limits=limits).read_ledger()
    except (sqlite3.Error, OSError, ValueError, RuntimeError):
        return None
    return collect_intents(rows, pack_id=pack_id, pair=pair, venue=venue)


def _unique_fields(fields: list[tuple[str, object]]) -> dict:
    result = dict(fields)
    if len(result) != len(fields):
        raise ValueError("duplicate order field")
    return result


def collect_intents(rows: list[tuple[int, str, str]], *, pack_id: str, pair: str, venue: str) -> StrategyIntents | None:
    bars: set[int] = set()
    entry_bars: set[int] = set()
    coids: set[str] = set()
    resolved: dict[str, int] = {}
    for row_id, kind, payload in rows:
        if kind == "intent_resolved":
            try:
                key = json.loads(payload, object_pairs_hook=_unique_fields)["coid"]
                if not isinstance(key, str) or not key.strip():
                    return None
                resolved[key] = max(row_id, resolved.get(key, -1))
            except (ValueError, TypeError, KeyError, RecursionError):
                return None
    for row_id, kind, payload in rows:
        if kind != "outbox":
            continue
        try:
            record = json.loads(payload, object_pairs_hook=_unique_fields)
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
            body = json.loads(record["body"], object_pairs_hook=_unique_fields)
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
