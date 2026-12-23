"""Paper health facts, without notification delivery or provider reads."""

from __future__ import annotations

import sqlite3
from decimal import Decimal

from krellbot import journal
from krellbot.application import alerts, markets, paper, prediction_runs, venue_capabilities
from krellbot.data.scheduled_venues import PUBLIC_CANDLE_HOSTS
from krellbot.domain.event_contract import strategy_owner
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
        ticks = alerts.current_arm_ticks(records, arm)
        # Paper health's own rule, so Run and Operations never read one run two ways.
        health, _ = alerts.paper_health_state(
            arm, ticks, timeframe_seconds=alerts.pack_timeframe_seconds(arm.pack_path), now=now
        )
        # A check dated after now means the clock moved. Nothing about the run can be trusted.
        future = bool(ticks) and ticks[-1]["ts"] > now
        scheduled = arm.venue in PUBLIC_CANDLE_HOSTS
        rows.append(
            {
                "venue": arm.venue,
                "market": arm.pair,
                "health": "clock_error" if future else health,
                "file_only": not scheduled,
                "next_ms": first if scheduled and not future else None,
            }
        )
    return rows


def _events(home, now_ms, first, period, capacity):
    if not (home / "run" / "prediction-runs.enabled").is_file():
        return None if prediction_runs._read_runs(home / "ops.sqlite") else []
    store = OperationalStore(home / "ops.sqlite")

    def project(db):
        # Read each provider's allocations once, at one snapshot.
        accounts = {}
        rows = []
        query = "SELECT id,payload FROM prediction_runs ORDER BY id"
        for key, raw in db.execute(query):
            run = prediction_runs._restore_run(raw)
            venue = run["provider"]
            if run["run_id"] != key or run["state"] not in ("paused", "armed", "stopped"):
                raise ValueError
            if venue not in accounts:
                accounts[venue] = prediction_runs._ledger(store, run).allocations(db)
            allocation = accounts[venue][strategy_owner(key)]
            # The scheduler's own test: armed, or holding a position or a reservation.
            eligible = run["state"] == "armed" or bool(allocation["positions"]) or bool(Decimal(allocation["reserved"]))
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
        ("spot", lambda: _spots(home, now_ms // 1000, first)),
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
