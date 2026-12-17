"""Bind each Polymarket paper market to its original condition and ordered token pair."""

from __future__ import annotations

import json

from krellbot.domain.event_contract import strategy_owner
from krellbot.predictions import tick_observations


def _historical(db, run_id):
    """Pre-binding runs recorded instrument evidence inline or in a digest-bound comparison sidecar."""
    for key, raw in db.execute(
        "SELECT request_id,decision FROM prediction_ticks WHERE run_id=? AND decision IS NOT NULL ORDER BY rowid",
        (run_id,),
    ):
        decision = tick_observations.read(db, run_id, key, raw)
        if decision.get("status") == "refused":
            continue
        observed = decision.get("comparison", {}).get("native_sha256")
        if observed:
            return observed
        if decision.get("status") in ("filled", "partial", "holding", "settled"):
            raise ValueError("missing_original_contract")
    return None


def bind(ledger, run, observed, save):
    """Persist before any market decision. Sibling allocations also share this market's bid cache."""
    if not observed:
        return False
    if "native_sha256" in run:
        return observed == run["native_sha256"]
    with ledger.store.transaction() as db:
        allocations = None
        # This first observation can race a sibling's first observation. A
        # write transaction orders the claims, without holding a lock over I/O.
        for key, raw in db.execute(
            """SELECT id,payload FROM prediction_runs
               WHERE json_extract(payload,'$.provider')='polymarket'
               AND json_extract(payload,'$.market_id')=?""",
            (run["market_id"],),
        ):
            try:
                peer = json.loads(raw)
                if "native_sha256" in peer:
                    if peer["native_sha256"] != observed:
                        return False
                else:
                    expected = _historical(db, key)
                    if expected is None:
                        # Older homes with no comparison must never have their
                        # existing holdings or waiting signal priced by guess.
                        if allocations is None:
                            allocations = ledger.allocations(db)
                        if peer.get("signal") or allocations[strategy_owner(key)]["positions"]:
                            return False
                    elif expected != observed:
                        return False
            except (ValueError, KeyError, TypeError, RecursionError, AttributeError):
                # An unverifiable historical attachment cannot supply a price or payout.
                return False
        pinned = {**run, "native_sha256": observed}
        save(db, pinned)
    run.update(pinned)
    return True
