"""Run a local probability-edge strategy against public event-contract books."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from contextlib import closing
from decimal import Decimal
from pathlib import Path

from krellbot.domain.event_contract import (
    LOCAL_PAPER,
    PRODUCTION,
    AccountRef,
    EventContractId,
    OrderProvenance,
    strategy_owner,
    trading_eligibility,
)
from krellbot.domain.event_prices import EventContractBook
from krellbot.execution.event_contracts import OutcomeBooks, PredictionPaperLedger
from krellbot.predictions.edge import choose_entry, parse_run
from krellbot.predictions.fees import FeeUnavailable
from krellbot.predictions.public_http import PredictionReadError
from krellbot.run.lock import TickLock
from krellbot.storage.database import OperationalStore

MAX_AGE_MS = 60_000
_REQUEST = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _ledger(store, run):
    account = AccountRef(mode=LOCAL_PAPER, provider=run["provider"], account="workstation")
    return PredictionPaperLedger(store, account)


def _read_runs(path):
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("PRAGMA query_only=ON")
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='prediction_runs'").fetchone():
            return []
        return [json.loads(row[0]) for row in db.execute("SELECT payload FROM prediction_runs ORDER BY id")]


def _book(provider, run, now):
    raw = provider.get_book(run["market_id"])
    if raw["provider"] != run["provider"] or raw["market_id"] != run["market_id"]:
        raise ValueError("book_identity_mismatch")
    stamp = raw["observed_at_ms"]
    if type(stamp) is not int or not 0 <= now() - stamp <= MAX_AGE_MS:
        raise ValueError("stale_book")

    def native(leg):
        def levels(side):
            return [(Decimal(row["price"]), Decimal(row["quantity"])) for row in raw[leg + "_" + side]]

        return EventContractBook.from_yes_coordinate(bids=levels("bids"), asks=levels("asks"))

    yes = native("yes")
    return (OutcomeBooks(yes, native("no")) if run["provider"] == "polymarket" else yes), stamp


class PredictionRuns:
    def __init__(self, home, providers, *, clock_ms=None):
        self.home = Path(home)
        self.path = self.home / "ops.sqlite"
        self.providers = providers
        self.now = clock_ms or (lambda: time.time_ns() // 1_000_000)

    def _view(self, run, store):
        return {**run, "account": _ledger(store, run).snapshot(strategy_owner(run["run_id"]))}

    def status(self):
        if not (self.home / "run" / "prediction-runs.enabled").is_file():
            return {"runs": []}
        store = OperationalStore(self.path)
        return {"runs": [self._view(run, store) for run in _read_runs(self.path)]}

    def command(self, action: str, body: dict):
        if action not in ("arm", "tick", "pause", "resume", "stop") or not isinstance(body, dict):
            raise ValueError("Invalid prediction paper command.")
        run_id = body.get("run_id")
        owner = strategy_owner(run_id)
        request_id = body.get("request_id")
        if action == "tick" and (not isinstance(request_id, str) or not _REQUEST.fullmatch(request_id)):
            raise ValueError("Supply a bounded, unique request_id for this tick.")
        if action != "arm" and set(body) != ({"run_id", "request_id"} if action == "tick" else {"run_id"}):
            raise ValueError("Unexpected prediction paper command fields.")
        with TickLock(self.home, "prediction-" + run_id) as acquired:
            if not acquired:
                raise ValueError("Another prediction command is still running.")
            store = OperationalStore(self.path)
            with closing(store.connect()) as db:
                db.execute("CREATE TABLE IF NOT EXISTS prediction_runs (id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
                db.execute("""CREATE TABLE IF NOT EXISTS prediction_ticks
                    (run_id TEXT NOT NULL, request_id TEXT NOT NULL, decision TEXT, PRIMARY KEY(run_id, request_id))""")
                row = db.execute("SELECT payload FROM prediction_runs WHERE id=?", (run_id,)).fetchone()
                run = json.loads(row[0]) if row else None
                if action == "arm":
                    config = parse_run(body, self.now())
                    if run and any(run[k] != v for k, v in config.items()):
                        raise ValueError("This run ID already has a different strategy.")
                    run = run or {**config, "state": "armed", "last_decision": None, "last_check_ms": 0}
                    # Persist identity first. Funding is idempotent on the same allocation.
                    (self.home / "run" / "prediction-runs.enabled").touch(exist_ok=True)
                    self._save(db, run)
                    _ledger(store, run).fund(owner, Decimal(run["capital"]))
                elif run is None:
                    raise ValueError("Unknown prediction run.")
                elif action == "tick":
                    return self._tick(store, db, run, request_id)
                else:
                    if run["state"] == "stopped" and action != "stop":
                        raise ValueError("A stopped run cannot resume.")
                    run["state"] = {"pause": "paused", "resume": "armed", "stop": "stopped"}[action]
                    self._save(db, run)
                return self._view(run, store)

    @staticmethod
    def _save(db, run):
        db.execute("INSERT OR REPLACE INTO prediction_runs VALUES (?,?)", (run["run_id"], _json(run)))

    def _tick(self, store, db, run, request_id):
        owner = strategy_owner(run["run_id"])
        ledger = _ledger(store, run)
        ledger.fund(owner, Decimal(run["capital"]))
        params = (run["run_id"], request_id)
        existing = db.execute(
            "SELECT decision FROM prediction_ticks WHERE run_id=? AND request_id=?", params
        ).fetchone()
        if existing and existing[0] is not None:
            return {**self._view(run, store), "last_decision": json.loads(existing[0])}
        # A committed request marker precedes all reads and simulated fills.
        # Recover a previous, interrupted request from its ledger evidence;
        # a retry never issues a second order on the same request.
        db.execute("INSERT OR IGNORE INTO prediction_ticks VALUES (?,?,NULL)", params)
        if existing:
            orders = ledger.snapshot(owner)["orders"]
            order = next((o for o in orders if o["provenance"]["intent_id"] == request_id), None)
            if order and order["status"] in ("reserved", "needs_reconcile"):
                order = ledger.cancel(owner=owner, coid=order["coid"])
            decision = {"status": order["status"] if order else "refused", "reason": "interrupted_tick", "order": order}
        else:
            try:
                decision = self._decide(run, ledger, owner, request_id)
            except PredictionReadError as exc:
                decision = {"status": "refused", "reason": exc.code}
            except (ValueError, KeyError, ArithmeticError, TypeError, OverflowError) as exc:
                reason = str(exc)
                decision = {
                    "status": "refused",
                    "reason": reason if re.fullmatch(r"[a-z_]{1,80}", reason) else "invalid_market_data",
                }
        decision["request_id"] = request_id
        run.update(last_decision=decision, last_check_ms=self.now())
        with store.transaction() as tx:
            tx.execute(
                "UPDATE prediction_ticks SET decision=? WHERE run_id=? AND request_id=?", (_json(decision), *params)
            )
            self._save(tx, run)
        return self._view(run, store)

    def _decide(self, run, ledger, owner, request_id):
        client = self.providers[run["provider"]]
        market = client.get_paper_market(run["market_id"])
        if market.id != EventContractId(run["provider"], PRODUCTION, run["market_id"]):
            raise ValueError("market_identity_mismatch")
        if not 0 <= self.now() - market.observed_at_ms <= MAX_AGE_MS:
            raise ValueError("stale_market")
        position = ledger.observe(market, owner=owner)
        if position["status"] != "no_position":
            status = position["status"]
            return {
                "status": "holding" if status == "open" else status,
                "reason": "observe_position",
                "position": position,
            }
        if run["state"] != "armed":
            return {"status": "no_trade", "reason": "entries_" + run["state"]}
        eligible = trading_eligibility(market, now_ms=self.now())
        if not eligible.eligible:
            return {"status": "refused", "reason": eligible.reasons[0]}
        if not run["as_of_ms"] <= self.now() < run["expires_at_ms"]:
            return {"status": "refused", "reason": "forecast_expired"}
        fees = client.get_paper_fees(run["market_id"])
        if isinstance(fees, FeeUnavailable):
            return {"status": "refused", "reason": "fee_schedule_unavailable"}
        book, stamp = _book(client, run, self.now)
        account = ledger.snapshot(owner)
        if account["orders"] and any(o["status"] in ("reserved", "needs_reconcile") for o in account["orders"]):
            return {"status": "refused", "reason": "previous_order_needs_reconciliation"}
        choice = choose_entry(run, market, book, fees, Decimal(account["available"]), self.now())
        if choice["status"] != "trade":
            return choice
        created = self.now()
        revision = hashlib.sha256(
            _json(
                {
                    k: run[k]
                    for k in (
                        "provider",
                        "market_id",
                        "quantity",
                        "capital",
                        "minimum_edge",
                        "probability_yes",
                        "source",
                        "as_of_ms",
                        "expires_at_ms",
                    )
                }
            ).encode()
        ).hexdigest()
        provenance = OrderProvenance(owner, run["run_id"], revision, request_id, request_id)
        fresh, when = _book(client, run, self.now)
        now = self.now()
        if now >= run["expires_at_ms"]:
            return {"status": "refused", "reason": "forecast_expired"}
        order = ledger.execute(
            market=market,
            book=fresh,
            book_observed_ms=when,
            created_ms=created,
            now_ms=now,
            max_age_ms=MAX_AGE_MS,
            provenance=provenance,
            intent=choice["intent"],
            quantity=Decimal(choice["quantity"]),
            limit_price=Decimal(choice["limit_price"]),
            fees=fees,
        )
        return {**choice, "status": order["status"], "order": order, "decision_book_ms": stamp}


def tick_scheduled_predictions(home, *, providers=None, clock_ms=None):
    """Visit at most two runs per scheduler invocation, least recently checked first."""
    from krellbot.application.markets import prediction_offline, prediction_providers

    if not (Path(home) / "run" / "prediction-runs.enabled").is_file() or prediction_offline():
        return 0
    runs = [
        r
        for r in _read_runs(Path(home) / "ops.sqlite")
        if r["state"] == "armed"
        or (r["last_decision"] or {}).get("status") in ("holding", "partial", "filled", "unresolved", "pending")
    ]
    if not runs:
        return 0
    svc = PredictionRuns(home, providers if providers is not None else prediction_providers(), clock_ms=clock_ms)
    rc = 0
    for run in sorted(runs, key=lambda r: (r["last_check_ms"], r["run_id"]))[:2]:
        try:
            svc.command("tick", {"run_id": run["run_id"], "request_id": f"scheduled-{svc.now() // 60000}"})
        except ValueError:
            rc = 1
    return rc
