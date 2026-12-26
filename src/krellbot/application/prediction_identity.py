"""Keep each Polymarket paper run on the one condition and outcome-token pair it is committed to (ADR 0619).

The pair is the comparison digest a check already records: the market ID, condition ID, protocol version and
the YES and NO token IDs of the market read.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal

from krellbot.domain.event_contract import POLYMARKET, PRODUCTION, EventContractId, strategy_owner
from krellbot.domain.event_prices import exact

MISMATCH = "market_identity_mismatch"
UNVERIFIED = "market_identity_unverified"
_PAIR = re.compile("[0-9a-f]{64}")
# Stored evidence that does not read as expected proves no pair.
_DAMAGED = (ValueError, KeyError, TypeError, AttributeError, ArithmeticError, RecursionError)
# Up to two different pairs a run's stored checks recorded, apart from checks refused for another or unproved pair.
_RECORDED = """SELECT DISTINCT json_extract(decision, '$.comparison.native_sha256') FROM prediction_ticks WHERE run_id = ?
    AND CASE WHEN json_valid(decision) THEN json_type(decision, '$.comparison.native_sha256') = 'text'
    AND coalesce(json_extract(decision, '$.reason'), '') NOT IN (?, ?) ELSE 0 END LIMIT 2"""
# The other runs of this market, and any row that no longer names its provider and market as text.
_OTHERS = """SELECT id, payload FROM prediction_runs WHERE id != ? AND CASE WHEN NOT json_valid(payload) THEN 1
    WHEN json_type(payload, '$.provider') IS NOT 'text' OR json_type(payload, '$.market_id') IS NOT 'text' THEN 1
    ELSE json_extract(payload, '$.provider') = 'polymarket' AND json_extract(payload, '$.market_id') = ? END"""


def _pair(value):
    if not isinstance(value, str) or not _PAIR.fullmatch(value):
        raise ValueError(UNVERIFIED)
    return value


def _checked(db, run_id, request_id):
    """The pair one stored check of the run recorded, or None if it recorded none: v1.0.0-beta.3 and earlier, and a
    check that stopped before it finished, record no comparison, and a book read under another token clears it."""
    row = db.execute(
        "SELECT decision FROM prediction_ticks WHERE run_id = ? AND request_id = ?", (run_id, request_id)
    ).fetchone()
    comparison = json.loads(row[0]).get("comparison")
    if comparison is None or comparison["native_sha256"] is None:
        return None
    return _pair(comparison["native_sha256"])


@exact
def _commitments(ledger, db, market):
    """Each strategy's live or filled orders and its holding in this market, from one pass over the ledger."""
    state = ledger._read(db)
    orders, held = {}, set()
    for order in state.orders.values():
        if order["market"] == market and (Decimal(order["filled"]) or order["status"] == "reserved"):
            orders.setdefault(order["owner"], []).append(order)
    for (owner, key), position in state.positions.items():
        # External inventory is keyed by market and leg, so it never counts here.
        if key == market and (Decimal(position["quantity"]) or Decimal(position["settled_quantity"])):
            held.add(owner)
    return orders, held


def _committed(db, run_id, orders, held, signal=None):
    """The pair a run saved without one is held to, or None if none was recorded, and whether it holds or ordered
    anything here.

    The checks behind its orders decide. When they recorded no pair, or it ordered nothing, every pair its checks
    recorded counts. A holding with no filled order, a missing or unreadable check, or two different pairs prove
    nothing (ValueError).
    """
    owner = strategy_owner(run_id)
    mine = orders.get(owner, [])
    if owner in held and not any(Decimal(o["filled"]) for o in mine):
        raise ValueError(UNVERIFIED)
    checks = [o["provenance"][key] for o in mine for key in ("decision_id", "intent_id")]
    if signal:
        checks.append(signal["decision_id"])
    pairs = {_checked(db, run_id, check) for check in checks} - {None}
    if not (mine and pairs):
        pairs |= {_pair(value) for (value,) in db.execute(_RECORDED, (run_id, MISMATCH, UNVERIFIED))}
    if len(pairs) > 1:
        raise ValueError(UNVERIFIED)
    return (pairs.pop() if pairs else None), bool(mine)


def bind(ledger, run, observed, save):
    """None when the run may act on a market read of this pair, else the reason it may not.

    A run keeps the pair it saved. A run saved without one is bound in one write transaction, so two first checks of
    a market cannot bind different pairs. A run that holds or ordered anything keeps the pair its records show,
    whatever the listing reads now, and no other run can block it. A run that committed nothing keeps the pair its
    checks recorded, and binds a pair only if no other run of the market keeps a different one or holds something
    whose pair cannot be proved: the runs of a market share its observed bids. With no pair recorded, a run takes
    the pair this check reads. No network read happens inside the transaction.
    """
    try:
        observed = _pair(observed)
        if "native_sha256" in run:
            return None if _pair(run["native_sha256"]) == observed else MISMATCH
    except ValueError:
        return UNVERIFIED
    market = EventContractId(POLYMARKET, PRODUCTION, run["market_id"]).instrument_id
    with ledger.store.transaction() as db:
        try:
            orders, held = _commitments(ledger, db, market)
            pair, committed = _committed(db, run["run_id"], orders, held, run.get("signal"))
            if not committed:
                if pair not in (None, observed):
                    return MISMATCH
                owners = orders.keys() | held
                for other_id, payload in db.execute(_OTHERS, (run["run_id"], run["market_id"])):
                    try:
                        other = json.loads(payload)
                    except (ValueError, RecursionError):
                        other = None
                    named = isinstance(other, dict) and (other.get("provider"), other.get("market_id"))
                    if named == (POLYMARKET, run["market_id"]) and "native_sha256" in other:
                        kept = _pair(other["native_sha256"])
                    elif strategy_owner(other_id) in owners:
                        # A run saved without a pair, or a damaged row, counts by what its strategy did here.
                        kept = _committed(db, other_id, orders, held)[0]
                    else:
                        continue
                    if kept not in (None, observed):
                        return MISMATCH
        except _DAMAGED:
            return UNVERIFIED
        pair = pair or observed
        save(db, {**run, "native_sha256": pair})
    run["native_sha256"] = pair
    return None if pair == observed else MISMATCH
