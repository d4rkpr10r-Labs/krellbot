"""A capital pool and currency are the smallest useful boundary for summing exposure."""

from __future__ import annotations

import sqlite3
from decimal import Decimal, Inexact, localcontext
from pathlib import Path

from krellbot.application import paper
from krellbot.application.prediction_runs import _restore_run
from krellbot.domain.event_contract import (
    LOCAL_PAPER,
    PRODUCTION,
    SETTLEMENT_CURRENCY,
    AccountRef,
    EventContractId,
    strategy_owner,
)
from krellbot.execution import family_risk
from krellbot.execution.event_contracts import PredictionPaperLedger, workstation_states
from krellbot.pack.venue_registry import paper_venues
from krellbot.storage.database import OperationalStore, StoreError
from krellbot.storage.read_only import read_sqlite_snapshot

# The event adapters' declared payoffs. pUSD is never converted or added to USD.
EVENT_UNITS = {"kalshi": SETTLEMENT_CURRENCY, "polymarket": "pUSD"}


def _amount(value: str) -> Decimal:
    amount = Decimal(value)
    if not amount.is_finite() or amount < 0:
        raise ValueError("invalid_amount")
    return amount


def _basis(positions: list[dict]) -> str | None:
    if any(p["cost_basis"] is None for p in positions):
        return None
    with localcontext() as context:
        context.prec = 128
        context.traps[Inexact] = True
        total = sum((_amount(p["cost_basis"]) for p in positions), Decimal(0))
    return format(total, "f")


def _spot(home: Path) -> list[dict]:
    status, arms, dropped = paper._capital_config(home)
    if status == paper.CAPITAL_CONFIG_UNREADABLE or dropped:
        raise ValueError("unreadable_config")
    # Each registered paper market's wallet is its own pool in its own quote, never pooled with USD.
    known = paper_venues(2)
    venues = {arm.venue for arm in arms if arm.mode == "paper"}
    venues.update(name for name in known if (home / "run" / f"paper-{name}.json").is_file())
    rows = []
    for venue in sorted(venues):
        if venue not in known:
            raise ValueError("unknown_venue")
        ledger = paper.project_paper_pnl_ledger(home, venue=venue)
        if ledger is None:
            raise ValueError("missing_ledger")
        wallets = {row["asset"]: row for row in ledger["wallet"]["rows"] if row["kind"] == "cash"}
        for quote in sorted(set(wallets) | {run["quote"] for run in ledger["runs"]}):
            if not quote:
                raise ValueError("unknown_quote")
            wallet = wallets.get(quote, {})
            cash = wallet.get("actual")
            positions = []
            after_fees = Decimal(0)
            checks = {wallet.get("status", "unchecked")}
            assets = set()
            for run in ledger["runs"]:
                if run["quote"] != quote:
                    continue
                assets.add(paper.base_quote(run["pair"])[0])
                checks.update((run["wallet_check"]["status"], run["quantity_check"]["status"]))
                verified = (
                    run["figures"]["status"] == "complete"
                    and run["wallet_check"]["status"] == run["quantity_check"]["status"] == "matches"
                )
                if not verified or run["fees"] is None or run["realized_pnl"] is None:
                    after_fees = None
                elif after_fees is not None:
                    after_fees += Decimal(run["realized_pnl"]) - _amount(run["fees"])
                if verified and not _amount(run["owned_qty"]):
                    continue
                positions.append(
                    {
                        "market": run["pair"],
                        "owner": run["pack_id"],
                        "side": run["base"],
                        "quantity": run["owned_qty"] if verified else None,
                        "cost_basis": run["cost_basis"] if verified else None,
                        "status": "open" if verified else "unknown",
                    }
                )
            coins = [row["status"] for row in ledger["wallet"]["rows"] if row["asset"] in assets]
            checks.update(coins)
            uncertain = ledger["skipped_fills"] or "mismatch" in coins or cash is None
            cost = None if uncertain else _basis(positions)
            check = "matches" if checks == {"matches"} and cost is not None else "unchecked"
            rows.append(
                {
                    "pool_id": "spot:" + venue,
                    "venue": venue,
                    "currency": quote,
                    "cash": cash,
                    "reserved": None,
                    "available": cash,
                    "open_cost": cost,
                    "realized_after_fees": None if after_fees is None else format(after_fees, "f"),
                    "status": "mismatch" if "mismatch" in checks else check,
                    "positions": positions,
                }
            )
    return rows


def event_allocations(home: Path) -> list[tuple[dict, dict]]:
    """Each prediction run with its funded ledger allocation, read at one SQLite snapshot.

    Damage raises; it never reads as no runs. Once prediction runs are
    enabled, a missing store or run table raises, and so do ledger
    allocations without a run record and a run whose funding or market
    differs from its allocation.
    """
    store = OperationalStore(home / "ops.sqlite")
    enabled = (home / "run" / "prediction-runs.enabled").is_file()

    def collect(db):
        tables = {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "ledger" not in tables and "prediction_runs" not in tables:
            return None
        pairs = []
        accounts = {}
        for provider in EVENT_UNITS:
            account = AccountRef(mode=LOCAL_PAPER, provider=provider, account="workstation")
            accounts[provider] = PredictionPaperLedger(store, account).allocations(db)
        if "prediction_runs" not in tables:
            if any(accounts.values()):
                raise ValueError("missing_run_records")
            return None
        for run_id, payload in db.execute("SELECT id,payload FROM prediction_runs ORDER BY id"):
            run = _restore_run(payload)
            provider = run["provider"]
            if run["run_id"] != run_id:
                raise ValueError("run_identity_mismatch")
            allocation = accounts[provider].pop(strategy_owner(run_id), None)
            if allocation is None or _amount(allocation["funding"]) != _amount(run["capital"]):
                raise ValueError("missing_funding")
            market = EventContractId(provider, PRODUCTION, run["market_id"]).instrument_id
            if any(p["market"] != market for p in allocation["positions"] + allocation["orders"]):
                raise ValueError("allocation_market_mismatch")
            pairs.append((run, allocation))
        if any(accounts.values()):
            raise ValueError("orphaned_allocation")
        return pairs

    result = read_sqlite_snapshot(store.path, collect, missing=None)
    if result is None and enabled:
        raise ValueError("missing_prediction_store")
    return result or []


def _events(home: Path) -> list[dict]:
    rows = []
    for run, allocation in event_allocations(home):
        provider = run["provider"]
        run_id = run["run_id"]
        positions = [
            {
                "market": run["market_id"],
                "owner": run_id,
                "side": p["leg"],
                "quantity": p["quantity"],
                "cost_basis": p["cost_basis"],
                "status": p["status"],
            }
            for p in allocation["positions"]
            if _amount(p["quantity"])
        ]
        rows.append(
            {
                "pool_id": f"event:{provider}:{run_id}",
                "venue": provider,
                "currency": EVENT_UNITS[provider],
                "cash": allocation["cash"],
                "reserved": allocation["reserved"],
                "available": allocation["available"],
                "open_cost": _basis(positions),
                "realized_after_fees": format(Decimal(allocation["realized_pnl"]) - _amount(allocation["fees"]), "f"),
                "status": "unresolved"
                if any(p["status"] == "unresolved" for p in allocation["positions"])
                else "recorded",
                "positions": positions,
            }
        )
    return rows


def paper_exposure(home: Path, *, observed: bool = True) -> dict:
    """Read independent paper ledgers without a cross-wallet total or synthetic price."""
    pools = []
    sources = {}
    for source, project in (("spot", _spot), ("events", _events)):
        try:
            pools.extend(project(Path(home)))
            sources[source] = "available"
        except (KeyError, OSError, ValueError, ArithmeticError, TypeError, AttributeError, sqlite3.Error, StoreError):
            sources[source] = "unavailable"
    from krellbot.application.forward import pools as forward_pools

    try:
        accounts = forward_pools(Path(home))
    except OSError:
        accounts = [None]
    # A home without forward paper accounts reads as before. One that cannot be read is unknown, never empty.
    if accounts:
        pools.extend(pool for pool in accounts if pool is not None)
        sources["forward"] = "unavailable" if None in accounts else "available"
    if observed:
        from krellbot.application.global_loss import value_pools

        value_pools(home, pools)
    return {"schema_version": "1", "mode": "paper", "sources": sources, "pools": pools}


def family_report(store: OperationalStore) -> dict:
    """The event family limits and their usage, read at a committed snapshot outside the writer lock.

    A home without an operational store reads as no limits and no usage. Nothing is written or migrated.
    """

    def read(conn):
        return family_risk.report(conn, workstation_states(store, conn))

    result = read_sqlite_snapshot(store.path, read, missing=None)
    return family_risk.report(None, ()) if result is None else result
