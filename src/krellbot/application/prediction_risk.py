"""Shared entry limits for isolated local prediction allocations."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from decimal import Decimal

from krellbot.domain.event_contract import EXTERNAL_OWNER, strategy_owner
from krellbot.domain.event_prices import exact
from krellbot.execution.event_contracts import KIND

_DAY_MS = 86_400_000
_ZERO = Decimal(0)


@dataclass(frozen=True)
class EntryBudget:
    remaining: Decimal | None = None
    reason: str | None = None

    def refusal(self, debit: Decimal) -> str | None:
        return self.reason if self.remaining is not None and debit > self.remaining else None


def _limits_exist(db: sqlite3.Connection) -> bool:
    return (
        db.execute("SELECT 1 FROM sqlite_master WHERE name='prediction_entry_limits' AND type='table'").fetchone()
        is not None
    )


def persist_entry_limits(db: sqlite3.Connection, run: dict) -> None:
    """Keep active caps even if the separately presented run later cannot be read."""
    risk = run["pack"]["risk"]
    daily, category = risk.get("daily_loss"), risk.get("category_capital")
    if daily is None and category is None:
        return
    db.execute("""
        CREATE TABLE IF NOT EXISTS prediction_entry_limits (
            run_id TEXT PRIMARY KEY, daily_loss TEXT, category_capital TEXT
        )
    """)
    if run["state"] == "stopped":
        db.execute("DELETE FROM prediction_entry_limits WHERE run_id=?", (run["run_id"],))
    else:
        db.execute("INSERT OR REPLACE INTO prediction_entry_limits VALUES (?,?,?)", (run["run_id"], daily, category))


def entry_limits(db: sqlite3.Connection) -> tuple[Decimal | None, Decimal | None]:
    if not _limits_exist(db):
        return None, None
    rows = list(db.execute("SELECT daily_loss, category_capital FROM prediction_entry_limits"))
    daily = min((Decimal(amount) for amount, _ in rows if amount is not None), default=None)
    category = min((Decimal(amount) for _, amount in rows if amount is not None), default=None)
    return daily, category


def _category(value):
    if not isinstance(value, str) or len(value) > 128 or not value.isprintable():
        return ""
    return " ".join(value.casefold().split())


@exact
def entry_budget(
    db: sqlite3.Connection,
    runs: list[dict],
    category: str | None,
    now_ms: int,
    limits: tuple[Decimal | None, Decimal | None],
    *,
    exclude_order: str | None = None,
) -> EntryBudget:
    """Use the tightest active caps, including when a different pack opens risk.

    Fold committed ledger events rather than the most recent decision. Stopped
    allocations can still have unsettled positions, and a crash after matching
    can leave a run without a final tick receipt. A caller reserving or filling
    an order must use its existing write transaction.
    """
    daily, category_cap = limits

    categories = {strategy_owner(r["run_id"]): _category(r.get("category")) for r in runs}
    target = _category(category)
    positions = {}
    orders = {}
    losses = _ZERO
    for (payload,) in db.execute("SELECT payload FROM ledger WHERE kind=? ORDER BY id", (KIND,)):
        row = json.loads(payload)
        owner = row["owner"]
        if owner == EXTERNAL_OWNER or row["account"][1:] != ["workstation", 0]:
            continue
        order = row.get("order")
        if order:
            orders[order["coid"]] = order
        if "position" not in row:
            continue
        p = row["position"]
        key = owner, p["market"]
        old = positions.get(key, {})
        positions[key] = p
        posted = row.get("posted_ms", order["book_observed_ms"] if order else p["observed_ms"])
        if posted // _DAY_MS == now_ms // _DAY_MS:
            # Gross losses and fees consume today's allowance. Gains do not
            # replenish it. Settlement corrections count only the new delta.
            losses += max(_ZERO, Decimal(old.get("realized_pnl", "0")) - Decimal(p["realized_pnl"]))
            losses += Decimal(p["fees"]) - Decimal(old.get("fees", "0"))

    exposure = [(owner, Decimal(p["cost_basis"])) for (owner, _), p in positions.items()]
    exposure.extend(
        (o["owner"], Decimal(o["reservation"]))
        for o in orders.values()
        if o["status"] == "reserved" and o["coid"] != exclude_order
    )
    remaining_caps = []
    if daily is not None:
        # Every outstanding contract may settle at zero before midnight.
        remaining_caps.append((daily - losses - sum((amt for _, amt in exposure), _ZERO), "daily_loss_limit"))
    if category_cap is not None:
        # Unknown categories count against every category, including on old runs.
        used = sum(
            (amt for owner, amt in exposure if not target or not categories.get(owner) or categories[owner] == target),
            _ZERO,
        )
        remaining_caps.append((category_cap - used, "category_capital_limit"))
    remaining, reason = min(remaining_caps)
    return EntryBudget(max(_ZERO, remaining), reason)
