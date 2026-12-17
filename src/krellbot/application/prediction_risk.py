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


def _category(value):
    return " ".join((value or "").casefold().split())


@exact
def entry_budget(
    db: sqlite3.Connection, runs: list[dict], category: str | None, now_ms: int, *, exclude_order: str | None = None
) -> EntryBudget:
    """Use the tightest active caps, including when a different pack opens risk.

    Fold committed ledger events rather than the most recent decision. Stopped
    allocations can still have unsettled positions, and a crash after matching
    can leave a run without a final tick receipt. A caller reserving or filling
    an order must use its existing write transaction.
    """
    active = [run["pack"]["risk"] for run in runs if run["state"] in ("armed", "paused")]
    daily = min((Decimal(r["daily_loss"]) for r in active if "daily_loss" in r), default=None)
    category_cap = min((Decimal(r["category_capital"]) for r in active if "category_capital" in r), default=None)
    if daily is None and category_cap is None:
        return EntryBudget()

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
    limits = []
    if daily is not None:
        # Every outstanding contract may settle at zero before midnight.
        limits.append((daily - losses - sum((amt for _, amt in exposure), _ZERO), "daily_loss_limit"))
    if category_cap is not None:
        # Unknown categories count against every category, including on old runs.
        used = sum(
            (amt for owner, amt in exposure if not target or not categories.get(owner) or categories[owner] == target),
            _ZERO,
        )
        limits.append((category_cap - used, "category_capital_limit"))
    remaining, reason = min(limits)
    return EntryBudget(max(_ZERO, remaining), reason)
