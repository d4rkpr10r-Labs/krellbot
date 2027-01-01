"""Open paper inventory and cumulative results across local strategy ledgers.

The common measure is the basis of inventory still held, before fees.
A crypto last-fill mark and a contract payout are not comparable valuations.
"""

from __future__ import annotations

import sqlite3
from decimal import Decimal, Inexact, localcontext
from pathlib import Path

from krellbot import config, secrets
from krellbot.application import paper
from krellbot.application.prediction_runs import PredictionRuns
from krellbot.storage.database import StoreError

_READ_ERRORS = (ArithmeticError, KeyError, OSError, TypeError, ValueError, StoreError, sqlite3.Error)


def _spot_positions(home: Path, venue: str, paused: set[tuple[str, str, str]]) -> tuple[list[dict], bool]:
    ledger = paper.project_paper_pnl_ledger(home, venue=venue)
    if not ledger:
        return [], False
    wallet = ledger["wallet"]
    coins = {row["asset"]: row for row in wallet["rows"]}
    uncertain = bool(set(ledger["notes"]).intersection(paper._EXPOSURE_VENUE_NOTES))
    partial = uncertain
    rows = []
    for run in ledger["runs"]:
        # Use the same evidence that flags holdings in Exposure by asset.
        coin = coins.get(run["base"])
        checked = not (
            uncertain
            or paper._exposure_run_reasons(run, wallet_exists=wallet["exists"])
            or paper._exposure_coin_reasons(coin)
            or (coin and coin.get("shortfall") and Decimal(coin["shortfall"]) > 0)
        )
        partial |= not checked
        if not run["fills"]:
            continue
        key = (venue, run["pack_id"], run["pair"])
        state = "stopped" if not run["armed"] else "paused" if key in paused else "armed"
        rows.append(
            {
                "kind": "spot",
                "venue": venue,
                "market": run["pair"],
                "run_id": run["pack_id"],
                "state": state,
                "status": "open" if Decimal(run["owned_qty"]) else "closed",
                "quantity": run["owned_qty"],
                "unit": run["base"],
                "quote": run["quote"],
                "cost_basis": run["cost_basis"],
                "fees": run["fees"],
                "realized_pnl": run["realized_pnl"],
                "confirmed": checked,
            }
        )
    return rows, partial


def _contract_positions(home: Path) -> list[dict]:
    # Only strategy positions. External inventory on the account is repeated
    # for every owner and must never enter the totals, even once.
    rows = []
    runs = PredictionRuns(home, {}).status()["runs"]
    if not runs and (home / "run" / "prediction-runs.enabled").is_file():
        raise ValueError("missing_prediction_runs")
    for run in runs:
        venue = run["provider"]
        for position in run["account"]["positions"]:
            held = Decimal(position["quantity"]) > 0
            status = position["status"]
            rows.append(
                {
                    "kind": "event_contract",
                    "venue": venue,
                    "market": run["market_id"],
                    "run_id": run["run_id"],
                    "state": "exited" if status == "exited" and run["state"] != "stopped" else run["state"],
                    "status": "closed" if not held and status in {"open", "exited"} else status,
                    "quantity": position["quantity"],
                    "unit": position["leg"].upper(),
                    "quote": {"kalshi": "USD", "polymarket": "pUSD"}[venue],
                    "cost_basis": position["cost_basis"],
                    "fees": position["fees"],
                    "realized_pnl": position["realized_pnl"],
                    "confirmed": True,
                }
            )
    return rows


def _totals(rows: list[dict]) -> list[dict]:
    # Never mix currencies or treat a missing fee as zero. Sum before any
    # display rounding. Leave an unrepresentable total explicitly unknown.
    def total(group, key):
        if any(row[key] is None for row in group):
            return None
        with localcontext() as ctx:
            ctx.prec = 96
            ctx.traps[Inexact] = True
            try:
                return paper._chart_decimal(sum((Decimal(row[key]) for row in group), Decimal(0)))
            except ArithmeticError:
                return None

    by_quote: dict[str, list[dict]] = {}
    for row in rows:
        if row["confirmed"]:
            by_quote.setdefault(row["quote"], []).append(row)
    return [
        {
            "quote": quote,
            "cost_basis": total(group, "cost_basis"),
            "realized_pnl": total(group, "realized_pnl"),
            "fees": total(group, "fees"),
        }
        for quote, group in sorted(by_quote.items())
    ]


def project_paper_portfolio(home: Path) -> dict:
    """Read the same ownership ledgers as Run, including stopped strategies.

    Discover venues from local evidence, never the truncated history cards.
    No provider or wallet reads outside the workstation's paper stores.
    """
    incomplete = []
    rows = []
    try:
        arms = [arm for arm in config.load_config(home).armed if arm.mode == "paper"]
        paused = {(arm.venue, arm.pack_id, arm.pair) for arm in arms if arm.entries_paused}
        venues = {arm.venue for arm in arms}
        venues.update(
            record["venue"]
            for record in paper._read_journal_dicts(home)
            if record.get("kind") == "tick"
            and isinstance(record.get("venue"), str)
            and isinstance(record.get("detail"), dict)
            and paper._tick_mode(record["detail"]) == "paper"
        )
        venues.update(venue for venue in secrets.VENUES if (home / "run" / f"paper-{venue}.json").is_file())
        for venue in sorted(venues & secrets.VENUES):
            try:
                positions, partial = _spot_positions(home, venue, paused)
                rows.extend(positions)
                if partial:
                    incomplete.append(venue)
            except _READ_ERRORS:
                incomplete.append(venue)
    except _READ_ERRORS:
        incomplete.append("crypto")
    try:
        # Pack validation uses Decimal modulo for lot sizing. A caller's
        # low precision must not make a valid stored revision unreadable.
        with localcontext() as ctx:
            ctx.prec = 96
            rows.extend(_contract_positions(home))
    except _READ_ERRORS:
        incomplete.append("prediction_markets")
    return {"mode": "paper", "positions": rows, "totals": _totals(rows), "incomplete": incomplete}
