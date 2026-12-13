"""Predeclared local forecast cohorts independent of fills and account performance."""

from __future__ import annotations

import json
import re
import time
from contextlib import closing
from pathlib import Path

from krellbot.application.markets import _MARKET_IDS
from krellbot.domain.event_contract import PRODUCTION, SettlementPayout, settlement_payout
from krellbot.storage.database import OperationalStore
from krellbot.storage.read_only import read_sqlite_snapshot

FIELDS = {"provider", "market_id", "horizon", "probability_yes", "source", "input_version", "as_of_ms", "expires_at_ms"}
HORIZONS = {"resolution": 0, "1h": 3_600_000, "24h": 86_400_000, "7d": 604_800_000}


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
    result = {"outcome": "pending", "outcome_ms": None, "target_yes": None}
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
                {**json.loads(declaration), **json.loads(outcome)}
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
                    continue
                new = {
                    "outcome": status,
                    "outcome_ms": market.observed_at_ms,
                    "target_yes": target,
                    "close_ms": market.close_ts_ms,
                    "event_ticker": market.event_ticker,
                }
                cutoff = min(market.observed_at_ms, market.close_ts_ms, market.settled_ts_ms or market.close_ts_ms)
                if declared >= cutoff or declared + HORIZONS[horizon] > cutoff:
                    new.update(outcome="late", target_yes=None)
                if old["outcome"] != "pending":
                    if (old["outcome"], old["target_yes"]) == (new["outcome"], new["target_yes"]):
                        continue
                    new.update(outcome="disputed", target_yes=None)
                db.execute(
                    "UPDATE forecast_v1 SET outcome=? WHERE provider=? AND market=? AND horizon=?",
                    (json.dumps(new, sort_keys=True), *pair, horizon),
                )
