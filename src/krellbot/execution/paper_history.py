"""Paper entry identity shared by revision Apply and the pre-buy check."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from krellbot.storage.database import OperationalStore
from krellbot.venues.paper import UntimedFill

MAX_ROWS = 32768
MAX_RECORD_BYTES = 65536
MAX_HISTORY_BYTES = 8 * 1024 * 1024

# The owner context ``run._intent_identity`` adds to every order body since v0.9.9.
_IDENTITY = ("pack_id", "pack_version", "bar_ts")


@dataclass(frozen=True)
class StrategyIntents:
    """What the Outbox holds for one strategy on one pair (``_strategy_intents``).

    ``attributed`` holds the entries on this venue and pair whose bodies name
    a strategy, version and bar, of any strategy: the buys the history
    explains. An order body written before v0.9.9 names none of them; its id
    is in ``coids`` only.
    """

    bars: list[SimpleNamespace]
    last_entry_bar: int | None
    coids: frozenset[str]
    attributed: frozenset[str] = frozenset()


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


def _named(value: object) -> bool:
    """A name as the order index keys one: text that is not blank (``storage.database._ORDER_SCOPE``)."""
    return isinstance(value, str) and value.strip() != ""


def collect_intents(rows: list[tuple[int, str, str]], *, pack_id: str, pair: str, venue: str) -> StrategyIntents | None:
    """The history of ``pack_id`` on ``venue`` and ``pair`` in ``rows``, or ``None`` when it cannot be trusted.

    A pending order with no later resolution, and any row this build could
    not have written (unreadable JSON, a repeated key, a blank venue or pair,
    an entry whose strategy, version or bar is missing or not of its type),
    make it ``None``. A resolution only settles an order's outcome: a
    resolved entry is still on record, with its bar.

    Bodies written before v0.9.9 name no strategy, version or bar. Such an
    order, of whichever strategy, is not evidence of this strategy's bars and
    holds nothing here. A buy it made is in the paper wallet, under an id
    ``attributed`` does not hold, and ``unexplained_buys`` finds it while it
    may be a buy of the bar being decided.
    """
    # Never-sent holds (``run.UNLINKED_SELL_KIND``, ``run.UNLISTED_STOP_KIND``): no order at a venue.
    from krellbot.run import UNLINKED_SELL_KIND, UNLISTED_STOP_KIND

    bars: set[int] = set()
    entry_bars: set[int] = set()
    coids: set[str] = set()
    attributed: set[str] = set()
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
            # No venue at all: a row from before v0.9.6, of any venue.
            origin = record.get("venue")
            if "venue" in record and not _named(origin):
                return None
            if origin is not None and origin != venue:
                continue
            sent = record.get("sent")
            if sent is False:
                if resolved.get(coid, -1) <= row_id:
                    return None
            elif sent is not True:
                return None
            body = json.loads(record["body"], object_pairs_hook=_unique_fields)
        except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
            return None
        if not isinstance(body, dict):
            return None
        if sent is False and body.get("kind") in (UNLINKED_SELL_KIND, UNLISTED_STOP_KIND):
            continue
        if body.get("kind") not in ("entry", "exit", "stop"):
            return None
        symbol = body.get("pair")
        if "pair" in body and not _named(symbol):
            return None
        if symbol is not None and symbol != pair:
            continue
        if not any(key in body for key in _IDENTITY):
            continue
        if body["kind"] == "entry":
            if (
                not _named(body.get("pack_id"))
                or symbol != pair
                or type(body.get("bar_ts")) is not int
                or body["bar_ts"] < 0
                or not _named(body.get("pack_version"))
            ):
                return None
            attributed.add(coid)
        if body.get("pack_id") != pack_id or symbol != pair:
            continue
        bar_ts = body.get("bar_ts")
        if not isinstance(bar_ts, int) or isinstance(bar_ts, bool):
            continue
        bars.add(bar_ts)
        if body["kind"] == "entry":
            entry_bars.add(bar_ts)
    return StrategyIntents(
        bars=[SimpleNamespace(ts_ms=ts) for ts in sorted(bars)],
        last_entry_bar=max(entry_bars, default=None),
        coids=frozenset(coids),
        attributed=frozenset(attributed),
    )


def unexplained_buys(history: StrategyIntents, fills: Iterable, *, pair: str, since_ms: int) -> set[str]:
    """Order ids of paper buys on ``pair`` made at or after ``since_ms`` that ``history`` does not attribute.

    A bar is decided once it has opened, so a buy of a bar is made at or
    after the bar's open (the paper wallet stamps a fill with the clock,
    ``Fill.ts_ms``). One made before ``since_ms`` is no buy of a bar that
    opens there or later; a buy with no known time could be any, as one the
    wallet holds no time for, or one that is not a whole number of
    milliseconds above 0 (``venues.paper.UntimedFill``). The caller still
    accepts what its own journal names (``run.reconcile.stop_fill_history``).
    """
    found = set()
    for fill in fills:
        if fill.pair != pair or fill.side != "buy" or fill.coid in history.attributed:
            continue
        made = getattr(fill, "ts_ms", None)
        if isinstance(fill, UntimedFill) or not isinstance(made, int) or made >= since_ms:
            found.add(fill.coid)
    return found


def bar_decided_again(last_entry_bar: int | None, bar_ts: int, timeframe_ms: int | None) -> bool:
    """True when the bar opening at ``bar_ts`` is the last entry's bar, or closed by the time that one opened.

    Bars only advance, so deciding such a bar decides one the history has
    passed already. A bar of a coarser timeframe that opened before the last
    entry's bar and closes after it opened is a new decision. Without the
    timeframe, any bar that opens by the last entry's bar is held.
    """
    if last_entry_bar is None:
        return False
    if timeframe_ms is None:
        return bar_ts <= last_entry_bar
    return bar_ts == last_entry_bar or bar_ts + timeframe_ms <= last_entry_bar
