"""Paper health facts, without notification delivery or provider reads."""

from __future__ import annotations

import sqlite3
from decimal import Decimal

from krellbot import journal
from krellbot.application import alerts, markets, paper, prediction_runs, venue_capabilities
from krellbot.application.manual_status import manual_status
from krellbot.data.scheduled_venues import PUBLIC_CANDLE_HOSTS
from krellbot.domain.event_contract import strategy_owner
from krellbot.pack.venue_registry import PUBLIC_MARKETS
from krellbot.service.container import TICK_PERIOD_SECONDS
from krellbot.storage.database import OperationalStore, StoreError
from krellbot.storage.read_only import read_sqlite_snapshot


def _spots(home, now, first):
    status, arms, dropped = paper._capital_config(home)
    if status == paper.CAPITAL_CONFIG_UNREADABLE or dropped:
        raise ValueError
    paper_arms = [arm for arm in arms if arm.mode == "paper"]
    records = journal.read_records_lenient(home) if paper_arms else []
    rows = []
    for arm in paper_arms:
        latest = next(
            (
                tick
                for tick in reversed(alerts.current_arm_ticks(records, arm))
                if tick["detail"].get("mode") == "paper"
            ),
            None,
        )
        stamp = latest["ts"] if latest else None
        health = "waiting"
        if stamp is not None:
            detail = latest["detail"]
            reason = detail.get("reason")
            seconds = alerts.pack_timeframe_seconds(arm.pack_path)
            if stamp > now:
                health, stamp = "clock_error", None
            elif reason == "fetch_error":
                health = "feed_error"
            elif reason in ("check_incomplete", "no_candles"):
                health = reason
            elif detail.get("ensure_stop_failed"):
                health = "stop_error"
            elif not seconds:
                health = "unknown"
            elif not alerts.candle_is_fresh(bar_ts_ms=latest.get("bar_ts"), read_at=now, timeframe_seconds=seconds):
                health = "stale"
            elif detail.get("intent_refused") or detail.get("entries_blocked"):
                health = "held"
            else:
                health = "checked"
        scheduled = arm.venue in PUBLIC_CANDLE_HOSTS or PUBLIC_MARKETS.get(arm.venue) == arm.pair
        rows.append(
            {
                "venue": arm.venue,
                "market": arm.pair,
                "health": health,
                "file_only": not scheduled,
                "last_ms": int(1000 * stamp) if stamp else None,
                "next_ms": first if scheduled else None,
            }
        )
    return rows


def _events(home, now_ms, first, period, capacity):
    if not (home / "run" / "prediction-runs.enabled").is_file():
        return None if prediction_runs._read_runs(home / "ops.sqlite") else []
    store = OperationalStore(home / "ops.sqlite")

    def project(db):
        # Read each account once and skip exactly the paused or stopped
        # allocations with no remaining position or reservation.
        states = {}
        rows = []
        query = "SELECT id,payload FROM prediction_runs ORDER BY id"
        for key, raw in db.execute(query):
            run = prediction_runs._restore_run(raw)
            venue = run["provider"]
            if run["run_id"] != key or run["state"] not in ("paused", "armed", "stopped"):
                raise ValueError
            if venue not in states:
                states[venue] = prediction_runs._ledger(store, run)._read(db)
            owner = strategy_owner(key)
            account = states[venue]
            if owner not in account.funding:
                raise ValueError
            eligible = (
                run["state"] == "armed"
                or any(who == owner for who, _ in account.positions)
                or any(Decimal(o["reservation"]) for o in account.pending(owner))
            )
            ts = run["last_check_ms"]
            if type(ts) is not int or ts < 0:
                raise ValueError
            decision = run["last_decision"] or {}
            if ts > now_ms:
                health = "clock_error"
            elif not eligible:
                health = run["state"]
            elif not ts:
                health = "waiting"
            elif decision.get("status") == "refused":
                health = "refused"
            else:
                health = "checked"
            rows.append(
                {
                    "venue": venue,
                    "market": run["market_id"],
                    "eligible": eligible,
                    "health": health,
                    "last_ms": ts if ts and ts <= now_ms else None,
                    "next_ms": None,
                }
            )
        if not rows:
            raise ValueError
        active = sorted((row for row in rows if row["eligible"]), key=lambda r: r["last_ms"] or 0)
        if not any(row["health"] == "clock_error" for row in active):
            # Match the engine's least-recently-checked order. SQL order breaks ties.
            for i, row in enumerate(active):
                if first:
                    row["next_ms"] = first + i // capacity * period
                if (
                    row["health"] == "checked"
                    and now_ms - row["last_ms"] > ((len(active) + capacity - 1) // capacity + 1) * period
                ):
                    row["health"] = "stale"
        return rows

    return read_sqlite_snapshot(store.path, project, missing=None)


def snapshot(home, *, now_ms, scheduler):
    enabled = (scheduler or {}).get("enabled")
    first = venue_capabilities._next_tick(now_ms // 1000, scheduler) * 1000 if enabled is True else None
    period = TICK_PERIOD_SECONDS * 1000
    capacity = prediction_runs.MAX_SCHEDULED_RUNS
    offline = markets.prediction_offline()
    result = {
        "schema_version": 1,
        "as_of_ms": now_ms,
        "manual": manual_status(home, now_ms),
        "schedule": {
            "enabled": enabled,
            "installed": (scheduler or {}).get("installed"),
            "error": bool((scheduler or {}).get("last_error")),
            "capacity": capacity,
            "offline": offline,
            "next_tick_ms": first,
            "period_ms": period,
        },
    }
    for domain, project in (
        ("spot", lambda: _spots(home, now_ms / 1000, first)),
        ("events", lambda: _events(home, now_ms, None if offline else first, period, capacity)),
    ):
        try:
            result[domain] = project()
        except (
            KeyError,
            ValueError,
            TypeError,
            AttributeError,
            ArithmeticError,
            RecursionError,
            OSError,
            sqlite3.Error,
            StoreError,
        ):
            result[domain] = None
    return result
