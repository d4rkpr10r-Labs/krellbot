"""Run a local probability-edge strategy against public event-contract books."""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import time
from contextlib import closing, nullcontext
from dataclasses import asdict
from decimal import Decimal
from pathlib import Path

from krellbot.application import global_loss, live_gate, prediction_identity
from krellbot.application.prediction_risk import EntryBudget, entry_budget, entry_limits, persist_entry_limits
from krellbot.domain.event_contract import (
    LOCAL_PAPER,
    PRODUCTION,
    AccountRef,
    EventContractId,
    OrderProvenance,
    settlement_evidence_error,
    strategy_owner,
    trading_eligibility,
)
from krellbot.domain.event_prices import EventContractBook, intent_is_buy
from krellbot.domain.paper_actions import transition
from krellbot.execution import family_risk
from krellbot.execution.event_contracts import OutcomeBooks, PredictionPaperLedger
from krellbot.pack.event_contract import RUN_FIELDS, pack_from_run
from krellbot.predictions.comparison import observe_book, observe_market
from krellbot.predictions.edge import MAX_AGE_MS, decide, decide_exit, prepare_arm, require_current_forecast
from krellbot.predictions.fees import FeeSchedule, FeeUnavailable
from krellbot.predictions.public_http import PredictionReadError
from krellbot.run.lock import TickLock
from krellbot.storage.database import OperationalStore, StoreError
from krellbot.storage.read_only import read_sqlite_snapshot

MAX_SCHEDULED_RUNS = 2
_REQUEST = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}")


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _ledger(store, run):
    account = AccountRef(mode=LOCAL_PAPER, provider=run["provider"], account="workstation")
    return PredictionPaperLedger(store, account)


def _revision(pack):
    # Same canonical JSON as draft revisions. The closed prediction schema
    # has no editor/layout fields.
    return hashlib.sha256(_json(pack).encode("utf-8")).hexdigest()


def _restore_run(payload):
    run = json.loads(payload)
    if "pack" not in run and "pack_revision" not in run:
        # Earlier releases persisted the form fields. Historical orders keep
        # their recorded provenance; new decisions use the versioned pack.
        run["pack"] = pack_from_run({key: run[key] for key in RUN_FIELDS})
        run["pack_revision"] = _revision(run["pack"])
    elif "pack" not in run or _revision(run["pack"]) != run.get("pack_revision"):
        raise ValueError("Stored prediction pack revision is inconsistent.")
    else:
        config, _ = prepare_arm({"pack": run["pack"]})
        if any(run.get(key) != value for key, value in config.items()):
            raise ValueError("Stored prediction run differs from its pack.")
    return run


def _read_runs(path, run_id=None):
    def select(db):
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='prediction_runs'").fetchone():
            return []
        if run_id is None:
            rows = db.execute("SELECT payload FROM prediction_runs ORDER BY id")
        else:
            rows = db.execute("SELECT payload FROM prediction_runs WHERE id=?", (run_id,))
        return [_restore_run(row[0]) for row in rows]

    return read_sqlite_snapshot(path, select, missing=[])


def _read_each_run(path):
    """Restore each stored run on its own: the runs, and the error class of each row that failed."""

    def select(db):
        runs, failed = [], {}
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='prediction_runs'").fetchone():
            for run_id, payload in db.execute("SELECT id, payload FROM prediction_runs ORDER BY id"):
                try:
                    runs.append(_restore_run(payload))
                except Exception as exc:  # noqa: BLE001 - name the row and keep reading the others
                    failed[run_id] = type(exc).__name__
        return runs, failed

    return read_sqlite_snapshot(path, select, missing=([], {}))


def _book(provider, run, now, trace=None):
    if run["provider"] == "polymarket" and hasattr(provider, "get_recording_book"):
        raw, native_ids = provider.get_recording_book(run["market_id"])
    else:
        raw, native_ids = provider.get_book(run["market_id"]), None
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
    if trace is not None:
        observe_book(trace, raw, native_ids)
    return (OutcomeBooks(yes, native("no")) if run["provider"] == "polymarket" else yes), stamp


def _record_bid(home, run, market, book, stamp, side, trace=None):
    levels = book.executable("sell_" + side)
    native = getattr(book, side) if isinstance(book, OutcomeBooks) else book
    price = levels[0].price if levels and not native.crossed else None
    if run["provider"] == "polymarket" and trace is not None and not trace.get("native_sha256"):
        price = None
    if price is not None:
        coordinate = native.payout - price if run["provider"] == "kalshi" and side == "no" else price
        if not market.price_grid.check(coordinate).ok:
            price = None
    # A listing can still say open outside its trading hours (ADR 1173). A book read outside them never renews a
    # price, but one without a usable bid still records an unknown price.
    opened, closed = _bid_hours(market)
    if price is not None and not (opened <= min(market.observed_at_ms, stamp) and stamp < closed):
        price = stamp = None
    _save_mark(home, run, market, side, price, stamp)


def _bid_hours(market):
    """The trading hours a held or entry bid must be read in: from this record's opening up to its close (ADR 1173).

    Kalshi's close is when trading ends, though its listing can still say open after it. Polymarket trades until it
    stops accepting orders, which this record already says, so its ``endDate`` never ends a bid. Buys still stop there.
    """
    close = math.inf if market.id.provider == "polymarket" else market.close_ts_ms
    return market.open_ts_ms, close


def _save_mark(home, run, market, side, price=None, stamp=None):
    """Save a bid read for ``side``. In the same lock hold, a cached bid read outside the market's hours is withdrawn.

    Without a read (``stamp`` None) it only withdraws. Without a loss limit the mark only values the display, which
    then reads stale or unknown.
    """
    try:
        global_loss.record_mark(home, run["provider"], run["market_id"], side, price, stamp, hours=_bid_hours(market))
    except OSError as exc:
        if global_loss.enabled(home):
            raise ValueError("paper_mark_unavailable") from exc
    except ValueError:
        if global_loss.enabled(home):
            raise


def _terms_error(market, *reads):
    """Why a new paper buy cannot rest on this market record and these read times, or None (ADR 1168).

    The contract must settle in its venue's own unit, and every read must be taken at or after this
    record's opening. A read exactly at the opening counts.
    """
    if market.payoff.currency != family_risk.UNITS[market.id.provider]:
        return "settlement_unit_mismatch"
    if any(type(read) is not int or read < 0 for read in reads):
        return "invalid_observation_time"
    if min(reads) < market.open_ts_ms:
        return "before_open_time"
    return None


def _retained_error(market, signal):
    """Why a decision kept from an earlier check cannot fill under this market record, or None (ADR 1168).

    It must meet the same terms from the reads it was made from. A decision saved without a readable choice is
    invalid market data, as before.
    """
    choice = signal.get("choice")
    if not isinstance(choice, dict):
        return "invalid_market_data"
    return _terms_error(market, choice.get("market_observed_ms"), choice.get("decision_book_ms"))


def _lapsed(signal, fees, fee_key, now):
    """Whether a kept decision lapsed: the fee model or schedule changed, or it is older than MAX_AGE_MS."""
    choice = signal.get("choice")
    if isinstance(fees, FeeSchedule) and isinstance(choice, dict) and choice.get("fee_model") != fees.model_version:
        return True
    return signal["fee_schedule"] != fee_key or now() - signal["created_ms"] > MAX_AGE_MS


def _budget(db, run, now, *, exclude_order=None):
    limits = entry_limits(db)
    if limits == (None, None):
        return EntryBudget()
    runs = []
    for (payload,) in db.execute("SELECT payload FROM prediction_runs"):
        try:
            runs.append(_restore_run(payload))
        except (ValueError, KeyError, TypeError, RecursionError):
            # Durable orders and holdings are still included with unknown category.
            continue
    return entry_budget(db, runs, run.get("category"), now, limits, exclude_order=exclude_order)


def _entry(run, db, market, book, stamp, fees, now, account):
    budget = _budget(db, run, now)
    history = run.get("ask_history", [])
    choice = decide(
        run["pack"],
        market,
        book,
        fees,
        now,
        book_observed_ms=stamp,
        available=Decimal(account["available"]),
        history=history,
        shared_budget=budget.remaining,
    )
    rule = run["pack"].get("entry", {})
    if rule.get("kind") == "mean_reversion" and choice["status"] != "refused":
        # The observation under test enters the window only after the decision.
        if not history or stamp > history[-1]["at_ms"]:
            ask = book.executable("buy_" + rule["leg"])[0].price
            history = [*history, {"at_ms": stamp, "ask": format(ask, "f")}][-rule["lookback"] :]
            run["ask_history"] = history
        choice["observations"] = len(history)
    if budget.remaining is not None:
        choice.update(shared_remaining=format(budget.remaining, "f"), limiting_rule=budget.reason)
        if not budget.remaining:
            choice.update(status="refused", reason=budget.reason)
    return choice


class _RunBusy(ValueError):
    """The per-run nonblocking lock is held by another command."""


class PredictionRuns:
    def __init__(self, home, providers, *, clock_ms=None, wait=time.sleep):
        self.home = Path(home)
        self.path = self.home / "ops.sqlite"
        self.wait = wait
        self.providers = providers
        self.now = clock_ms or (lambda: time.time_ns() // 1_000_000)

    def _command_store(self):
        store = OperationalStore(self.path)
        return store, closing(store.connect())

    def _paper_ledger(self, store, run):
        return _ledger(store, run)

    def _view(self, run, store):
        return {**run, "account": self._paper_ledger(store, run).snapshot(strategy_owner(run["run_id"]))}

    def status(self):
        if not (self.home / "run" / "prediction-runs.enabled").is_file():
            return {"runs": []}
        store = OperationalStore(self.path)
        return {"runs": [self._view(run, store) for run in _read_runs(self.path)]}

    def status_each(self):
        """Like status(), but a run that cannot be read or valued is named instead of hiding the others."""
        if not (self.home / "run" / "prediction-runs.enabled").is_file():
            return [], {}
        store = OperationalStore(self.path)
        rows, failed = _read_each_run(self.path)
        views = []
        for run in rows:
            try:
                views.append(self._view(run, store))
            except Exception as exc:  # noqa: BLE001 - one run's account never hides another's
                failed[run["run_id"]] = type(exc).__name__
        return views, failed

    def detail(self, run_id):
        strategy_owner(run_id)
        rows = _read_runs(self.path, run_id)
        return self._view(rows[0], OperationalStore(self.path)) if rows else None

    def command(self, action: str, body: dict):
        if action not in ("arm", "tick", "pause", "resume", "stop") or not isinstance(body, dict):
            raise ValueError("Invalid prediction paper command.")
        freeze = live_gate.freeze_state(self.home)
        if action in ("arm", "resume") and not transition(
            "new" if action == "arm" else "paused", action, frozen=freeze.engaged
        ):
            raise live_gate.EntryFrozen(live_gate.CODE_KILL_SWITCH)
        if action == "arm":
            config, pack = prepare_arm(body)
            revision = _revision(pack)
            run_id = config["run_id"]
        else:
            run_id = body.get("run_id")
        owner = strategy_owner(run_id)
        request_id = body.get("request_id")
        if action == "tick" and (not isinstance(request_id, str) or not _REQUEST.fullmatch(request_id)):
            raise ValueError("Supply a bounded, unique request_id for this tick.")
        if action != "arm" and set(body) != ({"run_id", "request_id"} if action == "tick" else {"run_id"}):
            raise ValueError("Unexpected prediction paper command fields.")
        with TickLock(self.home, "prediction-" + run_id) as acquired:
            if not acquired:
                raise _RunBusy("Another prediction command is still running.")
            store, connection = self._command_store()
            with connection as db:
                db.execute("CREATE TABLE IF NOT EXISTS prediction_runs (id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
                db.execute("""CREATE TABLE IF NOT EXISTS prediction_ticks
                    (run_id TEXT NOT NULL, request_id TEXT NOT NULL, decision TEXT, PRIMARY KEY(run_id, request_id))""")
                row = db.execute("SELECT payload FROM prediction_runs WHERE id=?", (run_id,)).fetchone()
                run = _restore_run(row[0]) if row else None
                if action == "arm" and run and run["pack_revision"] != revision:
                    raise ValueError("This run ID already has a different prediction pack.")
                if run:
                    self._recover(db, run, self._paper_ledger(store, run), owner)
                if action == "arm":
                    creating = run is None
                    if creating:
                        declared_ms = self.now()
                        require_current_forecast(config, declared_ms)
                        run = {
                            **config,
                            "pack": pack,
                            "pack_revision": revision,
                            "state": "armed",
                            "last_decision": None,
                            "last_check_ms": 0,
                        }
                    # Persist identity first. Funding is idempotent on the same allocation.
                    with live_gate.entry_commit(self.home, freeze.generation):
                        (self.home / "run" / "prediction-runs.enabled").touch(exist_ok=True)
                        from krellbot.application.forecasts import declare_arm

                        with store.transaction() as tx:
                            self._save(tx, run)
                            if creating:
                                persist_entry_limits(tx, run)
                                declare_arm(tx, run, declared_ms)
                        self._paper_ledger(store, run).fund(owner, Decimal(run["capital"]))
                elif run is None:
                    raise ValueError("Unknown prediction run.")
                elif action == "tick":
                    return self._tick(store, db, run, request_id, freeze)
                else:
                    next_state = transition(run["state"], action, frozen=freeze.engaged)
                    if next_state is None:
                        if run["state"] == "stopped":
                            raise ValueError("A stopped run cannot resume.")
                        raise ValueError("This run's saved state is not recognized, so it cannot resume.")
                    run["state"] = next_state
                    run.pop("signal", None)
                    with live_gate.entry_commit(self.home, freeze.generation) if action == "resume" else nullcontext():
                        if action == "stop" and (
                            "daily_loss" in run["pack"]["risk"] or "category_capital" in run["pack"]["risk"]
                        ):
                            with store.transaction() as tx:
                                self._save(tx, run)
                                persist_entry_limits(tx, run)
                        else:
                            self._save(db, run)
                return self._view(run, store)

    @staticmethod
    def _save(db, run):
        db.execute("INSERT OR REPLACE INTO prediction_runs VALUES (?,?)", (run["run_id"], _json(run)))

    def _recover(self, db, run, ledger, owner):
        # A process that died after reserving funds cannot be assumed to have
        # filled. Reconcile even if the next caller uses a new request ID.
        pending = db.execute(
            "SELECT request_id FROM prediction_ticks WHERE run_id=? AND decision IS NULL", (run["run_id"],)
        ).fetchall()
        if not pending:
            return
        account = ledger.snapshot(owner)
        orders = {o["provenance"]["intent_id"]: o for o in account["orders"]}
        if any(position["status"] == "exited" for position in account["positions"]):
            run["exited"] = True
        run.pop("signal", None)
        for (rid,) in pending:
            order = orders.get(rid)
            if order and order["status"] in ("reserved", "needs_reconcile"):
                order = ledger.cancel(owner=owner, coid=order["coid"])
            decision = {
                "request_id": rid,
                "status": order["status"] if order else "refused",
                "reason": "interrupted_tick",
                "pack_revision": order["provenance"]["pack_revision"] if order else run["pack_revision"],
                "order": order,
            }
            run["last_decision"] = decision
            with ledger.store.transaction() as tx:
                tx.execute(
                    "UPDATE prediction_ticks SET decision=? WHERE run_id=? AND request_id=?",
                    (_json(decision), run["run_id"], rid),
                )
                self._save(tx, run)

    def _tick(self, store, db, run, request_id, freeze):
        owner = strategy_owner(run["run_id"])
        ledger = self._paper_ledger(store, run)
        ledger.fund(owner, Decimal(run["capital"]))
        params = (run["run_id"], request_id)
        existing = db.execute(
            "SELECT decision FROM prediction_ticks WHERE run_id=? AND request_id=?", params
        ).fetchone()
        if existing:
            return {**self._view(run, store), "last_decision": json.loads(existing[0])}
        db.execute("INSERT INTO prediction_ticks VALUES (?,?,NULL)", params)
        trace = {}
        try:
            decision = self._decide(run, ledger, owner, request_id, freeze, trace, db)
        except PredictionReadError as exc:
            decision = {"status": "refused", "reason": exc.code}
        except (ValueError, KeyError, ArithmeticError, TypeError, OverflowError) as exc:
            reason = str(exc)
            decision = {
                "status": "refused",
                "reason": reason if re.fullmatch(r"[a-z_]{1,80}", reason) else "invalid_market_data",
            }
        decision["forecast"] = {
            key: run[key] for key in ("probability_yes", "source", "as_of_ms", "expires_at_ms", "minimum_edge")
        }
        decision["forecast"]["input_version"] = run["pack"]["forecast"]["input_version"]
        decision["pack_revision"] = run["pack_revision"]
        decision["request_id"] = request_id
        run.update(last_decision=decision, last_check_ms=self.now())
        if trace:
            decision["comparison"] = {**trace, "checked_ms": run["last_check_ms"]}
        with store.transaction() as tx:
            tx.execute(
                "UPDATE prediction_ticks SET decision=? WHERE run_id=? AND request_id=?", (_json(decision), *params)
            )
            self._save(tx, run)
        live_gate.check_paper_loss(self.home)
        return self._view(run, store)

    def _arrived(self, signal, market, book, when, fees):
        """The workstation's order meets the first post-intent book. Only an isolated replay assumes a delay."""
        return True

    def _matched(self, signal, market, book, when, now, fees, available):
        """The market, book, times and fees the ledger checks. Only an isolated replay assumes competition."""
        return market, book, when, now, fees

    def _decide(self, run, ledger, owner, request_id, freeze, trace, db):
        risk = run["pack"]["risk"]
        if ("take_profit" in risk or "stop_loss" in risk) and any(
            position["status"] == "exited" for position in ledger.snapshot(owner)["positions"]
        ):
            run["exited"] = True
            run.pop("signal", None)
            return {"status": "exited", "reason": "position_already_exited"}
        client = self.providers[run["provider"]]
        if run["provider"] == "polymarket" and hasattr(client, "get_recording_market"):
            market, native_ids = client.get_recording_market(run["market_id"])
        else:
            market, native_ids = client.get_paper_market(run["market_id"]), None
        if market.id != EventContractId(run["provider"], PRODUCTION, run["market_id"]):
            raise ValueError("market_identity_mismatch")
        if not 0 <= self.now() - market.observed_at_ms <= MAX_AGE_MS:
            raise ValueError("stale_market")
        observe_market(trace, market, native_ids)
        # A check acts only on a listing of the pair its run keeps (ADR 0619). A client that reads no token pair keeps
        # none, and a run that keeps a pair needs one on every read.
        if run["provider"] == "polymarket" and (native_ids is not None or "native_sha256" in run):
            refused = prediction_identity.check(ledger, run, native_ids, self._save)
            if refused:
                # Its waiting decision goes, and each side it holds reads unknown, as under another outcome token.
                run.pop("signal", None)
                for held in ledger.snapshot(owner)["positions"]:
                    if Decimal(held["quantity"]):
                        prediction_identity.withdraw(self.home, run["market_id"], held["leg"], self.now())
                return refused
        from krellbot.application.forecasts import note_market

        # Best effort. Evidence that the event was undecided never changes this tick. It is evidence only for a
        # forecast that keeps this read's pair (ADR 0913).
        note_market(ledger.store, market, self.now(), native_ids)
        position = ledger.observe(market, owner=owner, now_ms=self.now())
        exiting = (
            position["status"] == "open"
            and run["state"] in ("armed", "paused")
            and market.observed_at_ms >= position["observed_ms"]
            and ("take_profit" in risk or "stop_loss" in risk)
        )
        if not exiting and position["status"] != "no_position":
            if position["status"] == "exited":
                run.pop("signal", None)
            status = position["status"]
            if status == "exited":
                run["exited"] = True
            # A market record older than one this position already took may carry superseded hours (ADR 1173). Like
            # any out-of-date read, it observes nothing and the last bid ages out. Only an open or pending holding
            # takes its value from the bid.
            if status in ("open", "pending") and market.observed_at_ms >= position["observed_ms"]:
                read = None
                if status == "open":
                    # A valuation read serves current value and the workstation limit, not this strategy.
                    # Its private trace checks the outcome token mapping and never enters the comparison.
                    check = {}
                    observe_market(check, market, native_ids)
                    try:
                        read = _book(client, run, self.now, check)
                    except (PredictionReadError, ValueError, KeyError, ArithmeticError, TypeError):
                        pass  # A failed, stale or malformed read observed nothing.
                if read is not None:
                    # A holding whose buying recorded no pair keeps the first one a valuation read confirms.
                    prediction_identity.keep(ledger.store, run, check.get("native_sha256"), self._save)
                    # A book that was read without a usable bid records an unknown price.
                    _record_bid(self.home, run, market, *read, position["leg"], check)
                else:
                    # Whatever the listing says, a cached bid read outside this record's hours is withdrawn. One read
                    # within them stays and ages out.
                    _save_mark(self.home, run, market, position["leg"])
            return {
                "status": "holding" if status == "open" else status,
                "reason": "observe_position",
                "position": position,
            }
        if not exiting and not transition(run["state"], "buy"):
            return {"status": "no_trade", "reason": "entries_" + run["state"]}
        # Reconciliation and final payouts above remain available. A retained
        # decision may span a freeze/release or restart between observations.
        if not exiting and (
            not transition(run["state"], "buy", frozen=freeze.engaged)
            or freeze != live_gate.freeze_state(self.home)
            or (run.get("signal") and run["signal"].get("freeze_generation") != freeze.generation)
        ):
            run.pop("signal", None)
            return {"status": "refused", "reason": live_gate.CODE_KILL_SWITCH}
        eligible = trading_eligibility(market, now_ms=self.now())
        problem = settlement_evidence_error(market)
        if problem:
            # This run's retained decision never fills after this run reads a contradiction. Another
            # run's retained decision on the market is not dropped here: the ledger refuses it against
            # any read observed at or before this one, so it fills only on a strictly newer coherent
            # open read, as after any other run's non-open read.
            run.pop("signal", None)
        retained = run.get("signal")
        choice = retained.get("choice") if retained else None
        intent = choice.get("intent") if isinstance(choice, dict) else None
        if intent in ("buy_yes", "buy_no", "sell_yes", "sell_no") and intent_is_buy(intent) == exiting:
            run.pop("signal")
            retained = None
        # A retained decision never fills once a record settles in another unit or opens after its reads. It is
        # dropped now, so the first refusal that applies covers it, and refused below only if it had not lapsed.
        dropped = _retained_error(market, retained) if retained else None
        if dropped:
            run.pop("signal")
        if not eligible.eligible:
            return {"status": "refused", "reason": eligible.reasons[0]}
        if problem:
            return {"status": "refused", "reason": problem}
        if not exiting and not run["as_of_ms"] <= self.now() < run["expires_at_ms"]:
            return {"status": "refused", "reason": "forecast_expired"}
        fees = client.get_paper_fees(run["market_id"])
        if isinstance(fees, FeeUnavailable):
            run.pop("signal", None)
            return {"status": "refused", "reason": "fee_schedule_unavailable", "fee_reason": fees.reason}
        if not exiting:
            category = client.get_paper_category(market) if hasattr(client, "get_paper_category") else market.category
            if category != run.get("category"):
                # Publish the category before any reservation or fill. Even a
                # crash before the tick receipt must leave exposure classified.
                run["category"] = category
                self._save(db, run)
        # A venue can return the same book again. Retain the first decision
        # briefly so the next tick can execute only on genuinely newer depth.
        signal = run.get("signal")
        terms = fees.terms() if isinstance(fees, FeeSchedule) else asdict(fees)
        fee_key = {k: str(v) for k, v in terms.items()}
        if signal and _lapsed(signal, fees, fee_key, self.now):
            run.pop("signal")
            signal = None
        if dropped and _lapsed(retained, fees, fee_key, self.now):
            # A lapsed decision is dropped without a refusal, and this check decides again.
            dropped = None
        book, stamp = _book(client, run, self.now, trace)
        # The pair this read confirmed is kept before any decision or order it supports.
        prediction_identity.keep(ledger.store, run, trace.get("native_sha256"), self._save)
        if exiting:
            _record_bid(self.home, run, market, book, stamp, position["leg"], trace)
        account = ledger.snapshot(owner)
        if account["orders"] and any(o["status"] in ("reserved", "needs_reconcile") for o in account["orders"]):
            return {"status": "refused", "reason": "previous_order_needs_reconciliation"}
        # A new decision rests on this record and this book, and a retained one fills only from them. Neither may
        # be read before the opening. A retained decision whose own reads count waits for later ones.
        unusable = dropped or _terms_error(market, market.observed_at_ms, stamp)
        if unusable:
            return {"status": "refused", "reason": unusable}
        if signal is None:
            if exiting:
                choice = decide_exit(risk, position, book, market.quantity_rule)
                if isinstance(fees, FeeSchedule):
                    choice["fee_model"] = fees.model_version
            else:
                choice = _entry(run, db, market, book, stamp, fees, self.now(), account)
            choice.update(decision_book_ms=stamp, market_observed_ms=market.observed_at_ms, fee_schedule=fee_key)
            if choice["status"] != "trade":
                return choice
            created = self.now()
            signal = {
                "choice": choice,
                "fee_schedule": fee_key,
                "created_ms": created,
                "decision_id": request_id,
                "freeze_generation": freeze.generation,
            }
            run["signal"] = signal
            # Kalshi's public HTTP Date is rounded to whole seconds.
            # Wait until its next possible timestamp before the post-intent read.
            if run["provider"] == "kalshi" and not stamp % 1000:
                self.wait((1000 - created % 1000) / 1000)
            fresh, when = _book(client, run, self.now, trace)
        else:
            choice, created = signal["choice"], signal["created_ms"]
            fresh, when = book, stamp
        if not exiting and freeze != live_gate.freeze_state(self.home):
            run.pop("signal", None)
            return {"status": "refused", "reason": live_gate.CODE_KILL_SWITCH}
        if when <= created:
            return {**choice, "status": "waiting", "reason": "awaiting_post_intent_book"}
        if not self._arrived(signal, market, fresh, when, fees):
            return {**choice, "status": "waiting", "reason": "awaiting_simulated_latency"}
        provenance = OrderProvenance(owner, run["run_id"], run["pack_revision"], signal["decision_id"], request_id)
        run.pop("signal", None)
        now = self.now()
        if now - created > MAX_AGE_MS:
            return {"status": "refused", "reason": "stale_decision"}
        if not exiting and not run["as_of_ms"] <= now < run["expires_at_ms"]:
            return {"status": "refused", "reason": "forecast_expired"}
        _record_bid(self.home, run, market, fresh, when, choice["intent"].split("_", 1)[1], trace)
        checked, book, observed, at, charges = self._matched(
            signal, market, fresh, when, now, fees, Decimal(account["available"])
        )
        rule = run["pack"].get("entry", {})
        if not exiting and rule.get("kind") == "closing_window" and market.close_ts_ms - now > rule["minutes"] * 60_000:
            return {"status": "refused", "reason": "outside_closing_window"}

        def guard(db, reserve, coid, checked_ms):
            # Admission is valid only for this UTC budget day and clock epoch.
            if checked_ms < now:
                return "entry_clock_regressed"
            if checked_ms // 86_400_000 != now // 86_400_000:
                return "entry_day_changed"
            if checked_ms - min(created, when, market.observed_at_ms) > MAX_AGE_MS:
                return "stale_decision"
            if checked_ms >= run["expires_at_ms"]:
                return "forecast_expired"
            if market.close_ts_ms is None or checked_ms >= market.close_ts_ms:
                return "market_closed"
            if isinstance(fees, FeeSchedule) and not fees.current(checked_ms):
                return "fee_schedule_expired"
            # A later book may require a larger fee reserve, and another run
            # may have used the shared allowance since this decision.
            if reserve > Decimal(choice.get("spend_limit", run["capital"])):
                return "spending_limit"
            return _budget(db, run, checked_ms, exclude_order=coid).refusal(reserve)

        order = ledger.execute(
            market=checked,
            book=book,
            book_observed_ms=observed,
            created_ms=created,
            now_ms=at,
            max_age_ms=MAX_AGE_MS,
            provenance=provenance,
            intent=choice["intent"],
            quantity=Decimal(choice["quantity"]),
            limit_price=Decimal(choice["limit_price"]),
            fees=charges,
            freeze_generation=freeze.generation,
            entry_guard=guard,
            entry_clock=self.now,
        )
        if exiting and Decimal(order["filled"]) == Decimal(position["quantity"]):
            run["exited"] = True
        return {
            **choice,
            "status": order["status"],
            "reason": order.get("cancel_reason", choice["reason"]),
            "order": order,
        }


def tick_scheduled_predictions(home, *, providers=None, clock_ms=None):
    """Visit at most two runs per scheduler invocation, least recently checked first."""
    from krellbot.application.markets import prediction_offline, prediction_providers

    if not (Path(home) / "run" / "prediction-runs.enabled").is_file() or prediction_offline():
        return 0
    store = OperationalStore(Path(home) / "ops.sqlite")
    try:
        runs = []
        saved, damaged = _read_each_run(store.path)
        for run in saved:
            stamp = run.get("last_check_ms")
            if type(stamp) is not int or stamp < 0:
                damaged[run["run_id"]] = "InvalidCheckTime"
                continue
            if run.get("exited"):
                continue
            if not transition(run["state"], "buy"):
                snapshot = _ledger(store, run).snapshot(strategy_owner(run["run_id"]))
                if not snapshot["positions"] and not Decimal(snapshot["reserved"]):
                    continue
            runs.append(run)
    except (sqlite3.Error, StoreError, OSError):
        return 1
    if not runs:
        return int(bool(damaged))
    svc = PredictionRuns(home, providers if providers is not None else prediction_providers(), clock_ms=clock_ms)
    rc = int(bool(damaged))
    attempted = 0
    for run in sorted(runs, key=lambda r: (r["last_check_ms"], r["run_id"])):
        try:
            svc.command("tick", {"run_id": run["run_id"], "request_id": f"scheduled-{svc.now() // 60000}"})
        except _RunBusy:
            # Another worker owns this run. No provider budget was consumed,
            # so continue serving the next least recently checked allocation.
            continue
        except (ValueError, sqlite3.Error, StoreError, OSError, PredictionReadError):
            rc = 1
        attempted += 1
        if attempted == MAX_SCHEDULED_RUNS:
            break
    return rc
