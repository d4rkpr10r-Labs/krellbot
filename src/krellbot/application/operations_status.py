"""Paper health facts, without notification delivery or provider reads."""

from __future__ import annotations

import sqlite3
from decimal import Decimal

from krellbot.application import alerts, markets, paper, prediction_runs, venue_capabilities
from krellbot.application.manual_status import manual_facts, manual_status
from krellbot.data.scheduled_venues import PUBLIC_CANDLE_HOSTS
from krellbot.domain.event_contract import strategy_owner
from krellbot.pack.venue_registry import PUBLIC_MARKETS
from krellbot.service.container import TICK_PERIOD_SECONDS
from krellbot.storage.database import OperationalStore, StoreError
from krellbot.storage.read_only import read_sqlite_snapshot

# A domain whose records raise one of these reads as unknown.
_UNREADABLE = (
    KeyError,
    ValueError,
    TypeError,
    AttributeError,
    ArithmeticError,
    RecursionError,
    OSError,
    sqlite3.Error,
    StoreError,
)
# A run saved but not yet funded holds nothing, as ``ledger.snapshot(owner)`` reads it.
_UNFUNDED = {"positions": [], "reserved": "0"}


def _read_spots(home):
    status, arms, dropped = paper._capital_config(home)
    if status == paper.CAPITAL_CONFIG_UNREADABLE or dropped:
        raise ValueError
    paper_arms = [arm for arm in arms if arm.mode == "paper"]
    # Paper health's own reader, so Run and Operations never read one run two ways.
    records = alerts.read_journal_records(home) if paper_arms else []
    return [(arm, alerts.current_arm_ticks(records, arm)) for arm in paper_arms]


def _spots(runs, now, first):
    rows = []
    for arm, ticks in runs:
        # Paper health's own rule, so Run and Operations never read one run two ways.
        health, _ = alerts.paper_health_state(
            arm, ticks, timeframe_seconds=alerts.pack_timeframe_seconds(arm.pack_path), now=now
        )
        # A check dated after now means the clock moved. Nothing about the run can be trusted.
        future = bool(ticks) and ticks[-1]["ts"] > now
        # The scheduler fetches every public candle venue, and each registered
        # public paper market (registry v2) by its one pair, as the capabilities say.
        scheduled = arm.venue in PUBLIC_CANDLE_HOSTS or PUBLIC_MARKETS.get(arm.venue) == arm.pair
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


def _read_events(home):
    if not (home / "run" / "prediction-runs.enabled").is_file():
        return None if prediction_runs._read_runs(home / "ops.sqlite") else []
    store = OperationalStore(home / "ops.sqlite")

    def read(db):
        # No runs, as the scheduler reads them.
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='prediction_runs'").fetchone():
            return []
        # Read each provider's allocations once, at one snapshot.
        accounts = {}
        runs = []
        for key, raw in db.execute("SELECT id,payload FROM prediction_runs ORDER BY id"):
            run = prediction_runs._restore_run(raw)
            venue = run["provider"]
            if run["run_id"] != key or run["state"] not in ("paused", "armed", "stopped"):
                raise ValueError
            if venue not in accounts:
                accounts[venue] = prediction_runs._ledger(store, run).allocations(db)
            runs.append((run, accounts[venue].get(strategy_owner(key), _UNFUNDED)))
        return runs

    return read_sqlite_snapshot(store.path, read, missing=[])


def _events(runs, now_ms, first, period, capacity):
    rows = []
    for run, allocation in runs:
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
                "venue": run["provider"],
                "market": run["market_id"],
                "eligible": eligible,
                "health": health,
                "last_ms": ts if ts and ts <= now_ms else None,
                "next_ms": None,
            }
        )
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


def snapshot(home, *, clock_ms, scheduler):
    read = {}
    for domain, reader in (("spot", _read_spots), ("events", _read_events)):
        try:
            read[domain] = reader(home)
        except _UNREADABLE:
            read[domain] = None
    # Dated after every read, so a check saved during the read is never in the
    # future. A check saved before the clock stepped back still is.
    accounts = manual_facts(home)
    now_ms = clock_ms()
    enabled = (scheduler or {}).get("enabled")
    first = venue_capabilities._next_tick(now_ms // 1000, scheduler) * 1000 if enabled is True else None
    period = TICK_PERIOD_SECONDS * 1000
    capacity = prediction_runs.MAX_SCHEDULED_RUNS
    offline = markets.prediction_offline()
    result = {
        "schema_version": 1,
        "as_of_ms": now_ms,
        "manual": manual_status(accounts, now_ms),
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
        ("spot", lambda runs: _spots(runs, now_ms // 1000, first)),
        ("events", lambda runs: _events(runs, now_ms, None if offline else first, period, capacity)),
    ):
        try:
            result[domain] = None if read[domain] is None else project(read[domain])
        except _UNREADABLE:
            result[domain] = None
    return result
