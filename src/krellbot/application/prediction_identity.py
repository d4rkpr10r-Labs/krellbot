"""Keep each Polymarket paper run on the condition and outcome-token pair it trades (ADR 0619).

A pair is the digest a check's comparison already records for its market read: the market ID, condition ID, protocol
version and YES and NO token IDs. Reads that differ only in protocol version name the same pair: under either version
the adapter reads the same condition's order books and result for the same two token IDs.
"""

from __future__ import annotations

import json
import re
from contextlib import suppress
from decimal import Decimal

from krellbot.application import global_loss
from krellbot.domain.event_contract import POLYMARKET, PRODUCTION, EventContractId, strategy_owner
from krellbot.domain.event_prices import exact
from krellbot.predictions.comparison import _digest

MISMATCH = "market_identity_mismatch"
UNVERIFIED = "market_identity_unverified"
HELD = "market_held_by_another_run"
# The protocol versions the adapter reads (predictions/polymarket.py, _identity).
_VERSIONS = ("v1", "v2")
_PAIR = re.compile("[0-9a-f]{64}")
# Stored evidence that does not read as expected proves no pair.
_DAMAGED = (ValueError, KeyError, TypeError, AttributeError, ArithmeticError, RecursionError)


def _pair(value):
    if not isinstance(value, str) or not _PAIR.fullmatch(value):
        raise ValueError(UNVERIFIED)
    return value


def _names(native_ids):
    """The digests of this read's condition and token IDs under each protocol version."""
    return {_digest({**native_ids, "version": version}) for version in _VERSIONS}


@exact
def _holdings(ledger, db, market):
    """Each strategy's filled or in-flight orders in this market, and the strategies with an open position in it, from
    one pass over the ledger."""
    state = ledger._read(db)
    orders, held = {}, set()
    for order in state.orders.values():
        if order["market"] == market and (Decimal(order["filled"]) or order["status"] == "reserved"):
            orders.setdefault(order["owner"], []).append(order)
    for (owner, key), position in state.positions.items():
        # External inventory is keyed by market and leg, so it never counts here.
        if key == market and Decimal(position["quantity"]):
            held.add(owner)
    return orders, held


def _confirmed(db, run_id, request_id):
    """The pair one stored check confirmed: its market read's, kept through each book read of that check.

    None if it confirmed none: v1.0.0-beta.3 and earlier record no comparison, an interrupted check's outcome has none,
    and a book read under another pair clears it. A missing or unfinished check proves nothing (TypeError).
    """
    row = db.execute(
        "SELECT decision FROM prediction_ticks WHERE run_id = ? AND request_id = ?", (run_id, request_id)
    ).fetchone()
    comparison = json.loads(row[0]).get("comparison")
    if not comparison or comparison["native_sha256"] is None or not comparison["books"]:
        return None
    return _pair(comparison["native_sha256"])


def _evidence(db, run_id, orders, holds, signal=None):
    """The pair a run's own buying, or its waiting decision, confirmed, or None if they confirmed none.

    Only the checks behind its filled or in-flight orders here, and the one that made its waiting decision, count. A
    position without a filled order, a missing or unreadable check, or two different pairs prove nothing (ValueError).
    """
    if holds and not any(Decimal(order["filled"]) for order in orders):
        raise ValueError(UNVERIFIED)
    checks = {order["provenance"][key] for order in orders for key in ("decision_id", "intent_id")}
    if signal is not None:
        checks.add(signal["decision_id"])
    pairs = {_confirmed(db, run_id, check) for check in checks} - {None}
    if len(pairs) > 1:
        raise ValueError(UNVERIFIED)
    return pairs.pop() if pairs else None


def _kept(db, run_id, market_id, orders, holds):
    """The pair another run keeps: the one it saved, else the one its own records confirm, else None."""
    row = db.execute("SELECT payload FROM prediction_runs WHERE id = ?", (run_id,)).fetchone()
    try:
        other = json.loads(row[0]) if row else None
    except (ValueError, TypeError, RecursionError):
        other = None
    named = isinstance(other, dict) and (other.get("provider"), other.get("market_id")) == (POLYMARKET, market_id)
    if named and "native_sha256" in other:
        return _pair(other["native_sha256"])
    # A run saved before pairs, or a missing or damaged row, counts by what its strategy did here.
    return _evidence(db, run_id, orders, holds)


def keep(store, run, pair, save):
    """Save the pair a book read of this check confirmed, if the run keeps none yet.

    The caller saves it before the decision or order that read supports, so an interrupted check never leaves either
    without it.
    """
    if pair is not None and "native_sha256" not in run:
        with store.transaction() as db:
            save(db, {**run, "native_sha256": pair})
        run["native_sha256"] = pair


def check(ledger, run, native_ids, save):
    """None when this check may act on a listing that reads these token IDs, else its refusal.

    A run acts only on a listing of the pair it keeps. A run saved without one keeps the pair its own buying or waiting
    decision confirmed, saved here, or none until a book read confirms one (keep). Whatever it keeps, it is refused
    while another run holds this market, or has an order in flight here, under a pair this read does not name or one
    that run's records cannot prove: the runs of a market share its observed bids. A run that holds nothing never
    refuses another. No network read happens here.
    """
    owner = strategy_owner(run["run_id"])
    market = EventContractId(POLYMARKET, PRODUCTION, run["market_id"]).instrument_id
    db = ledger.store.connect()
    try:
        names = _names(native_ids)
        orders, held = _holdings(ledger, db, market)
        if "native_sha256" in run:
            pair = _pair(run["native_sha256"])
        else:
            pair = _evidence(db, run["run_id"], orders.get(owner, []), owner in held, run.get("signal"))
    except _DAMAGED:
        return {"status": "refused", "reason": UNVERIFIED}
    keep(ledger.store, run, pair, save)
    if pair is not None and pair not in names:
        return {"status": "refused", "reason": MISMATCH}
    holders = held | {who for who, mine in orders.items() if any(o["status"] == "reserved" for o in mine)}
    for other in sorted(holders - {owner}):
        other_id = other.removeprefix("strategy:")
        try:
            kept = _kept(db, other_id, run["market_id"], orders.get(other, []), other in held)
        except _DAMAGED:
            kept = None
        if kept not in names:
            return {"status": "refused", "reason": HELD, "held_by": other_id}
    return None


def withdraw(home, market_id, side, now_ms):
    """Withdraw a held side's last bid as an unknown price at that bid's own time (ADR 0606).

    The side's next read replaces it, however long its book has gone unchanged. If it cannot be saved, the bid ages out.
    """
    with suppress(OSError, ValueError):
        _, _, at = global_loss.read_mark(home, POLYMARKET, market_id, side, now_ms=now_ms, age=0)
        if at is not None:
            global_loss.record_mark(home, POLYMARKET, market_id, side, None, at)
