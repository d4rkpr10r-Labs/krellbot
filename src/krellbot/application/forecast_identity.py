"""Polymarket forecast evidence, independent of the predicted probability or realised return."""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing

from krellbot.application.observation_store import ObservationStore
from krellbot.domain.event_contract import PRODUCTION, EventContractId
from krellbot.predictions import tick_observations
from krellbot.predictions.comparison import _digest, _summary
from krellbot.predictions.polymarket import valid_recorded_identity


def _open(market):
    return (
        market.lifecycle == "open"
        and market.observed_at_ms < market.close_ts_ms
        and not market.result
        and market.settled_ts_ms is None
        and market.settlement_value is None
    )


def _pin(market, digest):
    return {
        "native_sha256": digest,
        "event_ticker": market.event_ticker,
        "close_ms": market.close_ts_ms,
    }


def archived(home, entry):
    """Pin the last eligible decision frame now, before archive rotation or replacement."""
    from krellbot.predictions.replay import _check_tokens, _frame

    if not ObservationStore.exists(home):
        return {}
    market_id = entry["market_id"]
    through = min(entry["as_of_ms"], entry["declared_ms"] - 1)
    try:
        with closing(ObservationStore(home, read_only=True)._connect()) as db:
            found = db.execute(
                """SELECT observed_ms,sample,gap FROM observation_v1
                   WHERE provider='polymarket' AND market_id=? AND observed_ms<=?
                   ORDER BY observed_ms DESC LIMIT 1""",
                (market_id, through),
            ).fetchone()
        if not found or not found[1] or found[2] is not None:
            return {}
        data = json.loads(found[1])
        if (data["provider"], data["market_id"]) != ("polymarket", market_id):
            return {}
        (raw,) = data["observations"]
        _check_tokens([raw], market_id)
        frame = _frame(raw, EventContractId("polymarket", PRODUCTION, market_id))
        if _open(frame.market) and frame.market.observed_at_ms <= frame.at_ms == found[0] < frame.market.close_ts_ms:
            return _pin(frame.market, _digest(raw["instrument"]))
    except (ValueError, KeyError, TypeError, ArithmeticError, AttributeError, RecursionError, sqlite3.Error, OSError):
        # A missing book cannot prevent local declaration or authorise a label.
        pass
    return {}


def _paper(db, entry, market, digest):
    """The linked paper run can veto a label. Only a prior book proves an open observation."""
    from krellbot.application.prediction_runs import _restore_run

    run_id = entry["run_id"]
    if not run_id:
        return False
    (raw,) = db.execute("SELECT payload FROM prediction_runs WHERE id=?", (run_id,)).fetchone()
    run = _restore_run(raw)
    if any(run[k] != entry[k] for k in ("provider", "market_id", "pack_revision", "run_id")):
        raise ValueError
    if run.get("native_sha256", digest) != digest:
        raise ValueError
    for key, raw in db.execute(
        "SELECT request_id,decision FROM prediction_ticks WHERE run_id=? AND decision IS NOT NULL ORDER BY rowid",
        (run_id,),
    ):
        decision = tick_observations.read(db, run_id, key, raw)
        if decision.get("status") == "refused":
            continue
        trace = _summary(decision)
        if (
            not trace
            or decision["request_id"] != key
            or any(trace[k] != entry[k] for k in ("provider", "market_id", "pack_revision"))
            or trace["native_sha256"] != digest
            or trace["event"] != market.event_ticker
        ):
            raise ValueError
        if decision["comparison"]["books"] and entry["declared_ms"] <= trace["at_ms"] < min(
            market.observed_at_ms, market.close_ts_ms
        ):
            return True
    return False


def reconcile(db, entry, old, market, native, new):
    """Only consistent, earlier evidence can authenticate an outcome. Never learn from the winner."""
    if not valid_recorded_identity(native, entry["market_id"]):
        raise ValueError("Unverifiable Polymarket identity.")
    seen = old.get("native_seen_ms")
    if seen is not None and (
        market.observed_at_ms < seen or (new["outcome"] != "pending" and market.observed_at_ms == seen)
    ):
        raise ValueError("Outcome must follow the open observation.")
    digest = _digest(native)
    pin = _pin(market, digest)
    try:
        if any(k in old and old[k] != v for k, v in pin.items()):
            raise ValueError
        earlier = _paper(db, entry, market, digest)
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        new.update(outcome="disputed", target_yes=None)
        return
    if old.get("native_sha256") or earlier:
        new.update(pin)
    elif new["outcome"] == "settled":
        new.update(outcome="unresolved", target_yes=None)
    elif old["outcome"] == new["outcome"] == "pending" and _open(market):
        new.update(pin)


def project(entry, outcome):
    """Pre-binding labels remain in the database. They cannot enter a newly frozen sample."""
    if entry["provider"] == "polymarket" and outcome["outcome"] == "settled":
        digest = outcome.get("native_sha256")
        if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
            outcome.update(outcome="unresolved", target_yes=None)
    return {**entry, **outcome}
