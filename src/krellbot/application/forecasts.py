"""Predeclared local forecast cohorts independent of fills and account performance."""

from __future__ import annotations

import json
import re
import sqlite3
import time
from contextlib import closing, suppress
from pathlib import Path

from krellbot.application.markets import _MARKET_IDS
from krellbot.domain.event_contract import OPEN, PRODUCTION, SettlementPayout, settlement_payout
from krellbot.storage.database import OperationalStore, StoreError
from krellbot.storage.read_only import read_sqlite_snapshot

FIELDS = {"provider", "market_id", "horizon", "probability_yes", "source", "input_version", "as_of_ms", "expires_at_ms"}
HORIZONS = {"resolution": 0, "1h": 3_600_000, "24h": 86_400_000, "7d": 604_800_000}
# Proof that the event was still undecided after registration. Neither a close
# nor a settlement time can supply it: a result can be public before either.
EVIDENCE = {"undecided_ms": None, "not_open_ms": None}


def _valid(item, now):
    if not isinstance(item, dict) or not FIELDS <= item.keys():
        return False
    provider, market = item["provider"], item["market_id"]
    if (
        not isinstance(provider, str)
        or provider not in _MARKET_IDS
        or not isinstance(market, str)
        or not _MARKET_IDS[provider].fullmatch(market)
    ):
        return False
    if not all(
        isinstance(item[k], str) and item[k].isprintable() and item[k].strip() and len(item[k]) <= 256
        for k in ("source", "input_version")
    ):
        return False
    if not isinstance(item["horizon"], str) or item["horizon"] not in HORIZONS:
        return False
    start, end = item["as_of_ms"], item["expires_at_ms"]
    if type(start) is not int or type(end) is not int or not 0 <= start <= now < end <= start + 30 * 86400000:
        return False
    value = item["probability_yes"]
    if value is None:
        return (
            item.keys() == FIELDS | {"skip_reason"}
            and isinstance(item["skip_reason"], str)
            and bool(re.fullmatch("[a-z_]{1,64}", item["skip_reason"]))
        )
    return (
        item.keys() == FIELDS
        and isinstance(value, str)
        and bool(re.fullmatch(r"(0(\.[0-9]{1,18})?|1(\.0{1,18})?)", value))
    )


def _create(db):
    db.execute("""CREATE TABLE IF NOT EXISTS forecast_v1 (
        provider TEXT, market TEXT, horizon TEXT, declaration TEXT NOT NULL, outcome TEXT NOT NULL,
        PRIMARY KEY(provider,market,horizon)
    ) WITHOUT ROWID""")


def _insert(db, item, now, *, run_id=None, revision=None):
    _create(db)
    known = db.execute(
        "SELECT outcome FROM forecast_v1 WHERE provider=? AND market=?", (item["provider"], item["market_id"])
    )
    if any(json.loads(row[0])["outcome"] != "pending" for row in known):
        return False
    data = {**item, "declared_ms": now, "run_id": run_id, "pack_revision": revision}
    result = {"outcome": "pending", "outcome_ms": None, "target_yes": None, **EVIDENCE}
    cursor = db.execute(
        """INSERT INTO forecast_v1 VALUES (?,?,?,?,?)
        ON CONFLICT(provider,market,horizon) DO NOTHING""",
        (item["provider"], item["market_id"], item["horizon"], json.dumps(data, sort_keys=True), json.dumps(result)),
    )
    return cursor.rowcount == 1


def declare_arm(db, run, now):
    item = {k: run[k] for k in FIELDS - {"input_version", "horizon"}}
    item.update(horizon="resolution", input_version=run["pack"]["forecast"]["input_version"])
    return _insert(db, item, now, run_id=run["run_id"], revision=run["pack_revision"])


def _undecided(market):
    """The provider shows the market trading before its close, with no result or settlement."""
    return (
        market.lifecycle == OPEN
        and market.result == ""
        and market.settlement_value is None
        and market.settled_ts_ms is None
        and market.observed_at_ms < market.close_ts_ms
    )


def _evidence(old, declared, market):
    """Fold one provider reading into a row's proof that the event was undecided.

    Only an open reading after registration and later than the current proof
    extends it. The first reading in any other state freezes the proof. A
    reading in another state stamped at or before the proof conflicts with it,
    so the proof is discarded. A row stored without these fields is unproven.
    """
    at = market.observed_at_ms
    proof, stop = old.get("undecided_ms"), old.get("not_open_ms")
    if _undecided(market):
        if stop is None and at > declared and (proof is None or at > proof):
            proof = at
    else:
        if proof is not None and at <= proof:
            proof = None
        stop = at if stop is None else min(stop, at)
    return {"undecided_ms": proof, "not_open_ms": stop}


def _proven(declared, horizon, proof, market):
    """The whole lead time after registration must be covered by an undecided reading."""
    if proof is None or proof >= market.close_ts_ms:
        return False
    if market.settled_ts_ms is not None and proof >= market.settled_ts_ms:
        return False
    return declared < proof and declared + HORIZONS[horizon] <= proof


def _pending_updates(db, pair, market):
    rows = db.execute("SELECT horizon,declaration,outcome FROM forecast_v1 WHERE provider=? AND market=?", pair)
    updates = []
    for horizon, declaration, prior in rows.fetchall():
        declared = json.loads(declaration)["declared_ms"]
        old = json.loads(prior)
        if old["outcome"] != "pending" or market.observed_at_ms < declared:
            continue
        new = {**old, **_evidence(old, declared, market)}
        if new != old:
            updates.append((json.dumps(new, sort_keys=True), *pair, horizon))
    return updates


def note_market(store, market, now):
    """Record a paper tick's own fresh market reading as evidence for pending forecasts.

    Best effort: it never changes the tick. A reading that is not recorded only
    leaves a forecast unproven, so it can never create a binary target. The
    tick's ledger reuses this connection, so the evidence is written only
    outside any open transaction and its own transaction never stays open.
    """
    if market.id.environment != PRODUCTION or market.observed_at_ms > now:
        return
    pair = market.id.provider, market.id.market_ticker
    db = None
    try:
        db = store.connect()
        if db.in_transaction:
            return
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='forecast_v1'").fetchone():
            return
        if not _pending_updates(db, pair, market):
            return
        with store.transaction() as tx:
            tx.executemany(
                "UPDATE forecast_v1 SET outcome=? WHERE provider=? AND market=? AND horizon=?",
                _pending_updates(tx, pair, market),
            )
    except (StoreError, sqlite3.Error, OSError, ValueError, KeyError, TypeError, RecursionError):
        # SQLite can keep a transaction open after a failed COMMIT. It began
        # here, so end it before the tick's next ledger transaction.
        with suppress(sqlite3.Error):
            if db is not None and db.in_transaction:
                db.execute("ROLLBACK")


class ForecastRegistry:
    def __init__(self, home, *, clock_ms=None):
        self.path = Path(home) / "ops.sqlite"
        self.clock = clock_ms or (lambda: time.time_ns() // 1_000_000)

    def declare(self, item):
        now = self.clock()
        if not _valid(item, now):
            raise ValueError("Invalid forecast declaration.")
        store = OperationalStore(self.path)
        with closing(store.connect()), store.transaction() as db:
            return _insert(db, item, now)

    def rows(self):
        def read(db):
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='forecast_v1'").fetchone():
                return []
            return [
                {**EVIDENCE, **json.loads(declaration), **json.loads(outcome)}
                for declaration, outcome in db.execute(
                    "SELECT declaration,outcome FROM forecast_v1 ORDER BY provider,market,horizon"
                )
            ]

        return read_sqlite_snapshot(self.path, read, missing=[])

    def refresh(self, providers, body):
        if set(body) != {"provider", "market_id"}:
            raise ValueError("Outcome inputs are not accepted.")
        provider, market = body["provider"], body["market_id"]
        if not any(row["provider"] == provider and row["market_id"] == market for row in self.rows()):
            raise ValueError("Unknown forecast.")
        current = providers[provider].get_paper_market(market)
        if (current.id.provider, current.id.market_ticker) != (provider, market):
            raise ValueError("Wrong contract.")
        self.observe(current)

    def observe(self, market):
        """Only a local provider adapter passes a domain market. No caller-supplied outcomes."""
        now = self.clock()
        if market.id.environment != PRODUCTION or market.observed_at_ms > now:
            raise ValueError("Unverifiable outcome.")
        pair = market.id.provider, market.id.market_ticker
        payout = settlement_payout(market.payoff, market.settlement_observation())
        target = None
        status = "pending"
        if market.lifecycle == "finalized":
            if market.result in ("void", "cancelled", "canceled"):
                status = "void"
            elif isinstance(payout, SettlementPayout) and market.result in ("yes", "no"):
                status = "settled"
                target = "1" if market.result == "yes" else "0"
            else:
                status = "unresolved"
        store = OperationalStore(self.path)
        with closing(store.connect()), store.transaction() as db:
            _create(db)
            rows = db.execute(
                "SELECT horizon,declaration,outcome FROM forecast_v1 WHERE provider=? AND market=?", pair
            ).fetchall()
            if not rows:
                raise ValueError("No declared event.")
            for horizon, declaration, prior in rows:
                entry = json.loads(declaration)
                old = json.loads(prior)
                declared = entry["declared_ms"]
                if market.observed_at_ms < declared:
                    raise ValueError("Outcome precedes forecast.")
                if status == "pending":
                    # Evidence stops accumulating once an outcome is recorded.
                    if old["outcome"] != "pending":
                        continue
                    new = {**old, **_evidence(old, declared, market)}
                    if new == old:
                        continue
                else:
                    new = {
                        "outcome": status,
                        "outcome_ms": market.observed_at_ms,
                        "target_yes": target,
                        "close_ms": market.close_ts_ms,
                        "event_ticker": market.event_ticker,
                        **_evidence(old, declared, market),
                    }
                    if target is not None and not _proven(declared, horizon, new["undecided_ms"], market):
                        new.update(outcome="late", target_yes=None)
                    if old["outcome"] != "pending":
                        if (old["outcome"], old["target_yes"]) == (new["outcome"], new["target_yes"]):
                            continue
                        new.update(outcome="disputed", target_yes=None)
                db.execute(
                    "UPDATE forecast_v1 SET outcome=? WHERE provider=? AND market=? AND horizon=?",
                    (json.dumps(new, sort_keys=True), *pair, horizon),
                )
