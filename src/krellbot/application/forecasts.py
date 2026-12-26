"""Predeclared local forecast cohorts independent of fills and account performance."""

from __future__ import annotations

import json
import math
import re
import sqlite3
import time
from contextlib import closing, suppress
from pathlib import Path

from krellbot.application.markets import _MARKET_IDS
from krellbot.application.prediction_identity import _names, _pair
from krellbot.domain.event_contract import (
    AMENDED,
    DETERMINED,
    DISPUTED,
    FINALIZED,
    KALSHI,
    OPEN,
    POLYMARKET,
    PRODUCTION,
    SettlementPayout,
    settlement_payout,
)
from krellbot.predictions.comparison import _digest
from krellbot.predictions.public_http import PredictionReadError
from krellbot.storage.database import OperationalStore, StoreError
from krellbot.storage.read_only import read_sqlite_snapshot

FIELDS = {"provider", "market_id", "horizon", "probability_yes", "source", "input_version", "as_of_ms", "expires_at_ms"}
HORIZONS = {"resolution": 0, "1h": 3_600_000, "24h": 86_400_000, "7d": 604_800_000}
# Proof that the event was still undecided after registration. Neither a close
# nor a settlement time can supply it: a result can be public before either.
# decided_ms is the earliest stored reading that showed an outcome.
EVIDENCE = {"undecided_ms": None, "not_open_ms": None, "decided_ms": None}
_DECIDED = frozenset({DETERMINED, DISPUTED, AMENDED, FINALIZED})
# A YES probability as a plain decimal from 0 to 1 with at most 18 places.
PROBABILITY = re.compile(r"(0(\.[0-9]{1,18})?|1(\.0{1,18})?)")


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
    return item.keys() == FIELDS and isinstance(value, str) and bool(PROBABILITY.fullmatch(value))


def _create(db):
    db.execute("""CREATE TABLE IF NOT EXISTS forecast_v1 (
        provider TEXT, market TEXT, horizon TEXT, declaration TEXT NOT NULL, outcome TEXT NOT NULL,
        PRIMARY KEY(provider,market,horizon)
    ) WITHOUT ROWID""")


def _pairs(db, *contract):
    """The condition and token pair each Polymarket forecast keeps, by provider, market and horizon (ADR 0913).

    With a provider and market, only that contract's. A stored pair that does not read as one is a damaged record.
    """
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='forecast_pair_v1'").fetchone():
        return {}
    where = " WHERE provider=? AND market=?" if contract else ""
    rows = _fetch(db, "SELECT provider,market,horizon,native_sha256 FROM forecast_pair_v1" + where, contract)
    try:
        return {(provider, market, horizon): _pair(digest) for provider, market, horizon, digest in rows}
    except ValueError as exc:
        raise _Unreadable("Unreadable forecast pair.") from exc


def _first(pairs, key, old, declared, market, native_ids):
    """The pair a forecast that keeps none takes from this reading, or None.

    A pending forecast takes the pair of its first reading, at or after registration, that names one. A forecast
    whose outcome was recorded without a pair never takes one, so it reads as before.
    """
    if key in pairs or native_ids is None or old["outcome"] != "pending" or market.observed_at_ms < declared:
        return None
    return _digest(native_ids)


def _keep(db, firsts):
    """Save first pairs in the transaction that records the readings they came from."""
    if firsts:
        db.execute("""CREATE TABLE IF NOT EXISTS forecast_pair_v1 (
            provider TEXT, market TEXT, horizon TEXT, native_sha256 TEXT NOT NULL,
            PRIMARY KEY(provider,market,horizon)
        ) WITHOUT ROWID""")
        db.executemany(
            "INSERT INTO forecast_pair_v1 VALUES (?,?,?,?) ON CONFLICT(provider,market,horizon) DO NOTHING", firsts
        )


def _same(own, native_ids):
    """Only a reading of the pair a forecast keeps, in either protocol version, can prove or settle it."""
    return own is None or (native_ids is not None and own in _names(native_ids))


def _insert(db, item, now, *, run_id=None, revision=None):
    _create(db)
    pair = item["provider"], item["market_id"]
    known = [
        _stored(row[0]) for row in _fetch(db, "SELECT outcome FROM forecast_v1 WHERE provider=? AND market=?", pair)
    ]
    if any(row["outcome"] != "pending" for row in known):
        return False
    data = {**item, "declared_ms": now, "run_id": run_id, "pack_revision": revision}
    result = {"outcome": "pending", "outcome_ms": None, "target_yes": None, **EVIDENCE}
    # A stored reading already showed an outcome, so this forecast can never get
    # a binary target. A clock that stepped back cannot place that reading after it.
    decided = [ms for ms in map(_decided_ms, known) if ms is not None]
    if decided:
        result["decided_ms"] = min(*decided, now)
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


def _shows_outcome(market):
    """The provider shows a result, a settlement value or time, or a decided status."""
    return (
        market.result != ""
        or market.settlement_value is not None
        or market.settled_ts_ms is not None
        or market.lifecycle in _DECIDED
    )


def _decided_ms(row):
    """The earliest stored reading that showed an outcome.

    A row stored before this field existed cannot tell an outcome from a pause,
    so its first reading that was not open counts as one.
    """
    return row["decided_ms"] if "decided_ms" in row else row.get("not_open_ms")


def _evidence(old, declared, market, proves=True):
    """Fold one provider reading into a row's proof that the event was undecided.

    Only an open reading after registration and later than the current proof
    extends it. The first reading in any other state freezes the proof. A
    reading in another state stamped at or before the proof conflicts with it,
    so the proof is discarded. A reading stamped before registration counts only
    if it shows an outcome. A row stored without these fields is unproven. A
    reading of a pair the forecast does not keep never extends the proof.
    """
    at = market.observed_at_ms
    proof, stop, decided = old.get("undecided_ms"), old.get("not_open_ms"), _decided_ms(old)
    if _shows_outcome(market):
        decided = at if decided is None else min(decided, at)
    if _undecided(market):
        if proves and stop is None and at > declared and (proof is None or at > proof):
            proof = at
    elif at >= declared:
        if proof is not None and at <= proof:
            proof = None
        stop = at if stop is None else min(stop, at)
    return {"undecided_ms": proof, "not_open_ms": stop, "decided_ms": decided}


def _events(old, market):
    """Every event a reading has named for this market. A provider can move a market to another event."""
    named = old.get("events", [])
    if not isinstance(named, list):
        raise TypeError("Unreadable forecast events.")
    outcome = [old["event_ticker"]] if "event_ticker" in old else []
    return sorted({*named, *outcome, market.event_ticker})


def _contradicts(old, market):
    """A reading stamped after a settled outcome's that the result cannot stand beside (ADR 1204).

    It shows the market trading again or names another event. A moved close alone is not one: a close at or before
    the proof already makes the forecast late, so another outcome. Nor is a settlement dated after the reading, which
    ADR 0914 reads as the clocks disagreeing. Late, void and unresolved outcomes have no target to contradict. An
    outcome stored without its time is not compared, nor one stored without its event on the event.
    """
    at, event = old.get("outcome_ms"), old.get("event_ticker")
    if old.get("outcome") != "settled" or type(at) is not int or market.observed_at_ms <= at:
        return False
    return market.lifecycle == OPEN or (isinstance(event, str) and market.event_ticker != event)


def _proven(declared, horizon, evidence, market):
    """The whole lead time after registration must be covered by an undecided reading.

    No stored reading may have shown an outcome at or before registration.
    """
    proof, decided = evidence["undecided_ms"], evidence["decided_ms"]
    if decided is not None and decided <= declared:
        return False
    if proof is None or proof >= market.close_ts_ms:
        return False
    if market.settled_ts_ms is not None and proof >= market.settled_ts_ms:
        return False
    return declared < proof and declared + HORIZONS[horizon] <= proof


def _pending_updates(db, pair, market, native_ids=None):
    """The evidence updates one reading makes, and the first pairs it gives forecasts that keep none."""
    pairs = _pairs(db, *pair)
    rows = db.execute("SELECT horizon,declaration,outcome FROM forecast_v1 WHERE provider=? AND market=?", pair)
    updates, firsts = [], []
    for horizon, declaration, prior in rows.fetchall():
        declared = json.loads(declaration)["declared_ms"]
        old = json.loads(prior)
        key = (*pair, horizon)
        first = _first(pairs, key, old, declared, market, native_ids)
        if first is not None:
            firsts.append((*key, first))
        new = {**old, "events": _events(old, market)}
        if old["outcome"] == "pending":
            new.update(_evidence(old, declared, market, _same(pairs.get(key, first), native_ids)))
        if new != old:
            updates.append((json.dumps(new, sort_keys=True), *pair, horizon))
    return updates, firsts


def note_market(store, market, now, native_ids=None):
    """Record a paper tick's own fresh market reading as evidence for pending forecasts.

    It also keeps the reading's event for every forecast of the market, settled or not. A
    Polymarket tick passes the condition and token IDs of the same read (ADR 0913).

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
        if not any(_pending_updates(db, pair, market, native_ids)):
            return
        with store.transaction() as tx:
            updates, firsts = _pending_updates(tx, pair, market, native_ids)
            _keep(tx, firsts)
            tx.executemany("UPDATE forecast_v1 SET outcome=? WHERE provider=? AND market=? AND horizon=?", updates)
    except (StoreError, sqlite3.Error, OSError, ValueError, KeyError, TypeError, RecursionError):
        # SQLite can keep a transaction open after a failed COMMIT. It began
        # here, so end it before the tick's next ledger transaction.
        with suppress(sqlite3.Error):
            if db is not None and db.in_transaction:
                db.execute("ROLLBACK")


class _Unreadable(ValueError):
    """A stored record that does not parse: bad JSON, text that is not UTF-8, or a number too long or out of range."""


# Damage found while reading a stored record. The transaction that found it rolls back, so nothing is written.
_DAMAGED = (_Unreadable, TypeError, KeyError, AttributeError, RecursionError)


def _unavailable():
    """The list's answer for a record it cannot read."""
    return PredictionReadError(503, "forecasts_unavailable", "The local forecast records could not be read.")


def _not_json(constant):
    raise ValueError("NaN and Infinity are not JSON.")


def _finite(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("A number out of range.")
    return value


def _stored(text):
    """One stored record. A parse failure is damage to the store, never a bad request.

    The list cannot show NaN or an infinite number, so a record holding one is damaged too.
    """
    try:
        return json.loads(text, parse_constant=_not_json, parse_float=_finite)
    except ValueError as exc:
        raise _Unreadable("Unreadable forecast record.") from exc


def _decoded(raw):
    """Stored text, decoded as SQLite's default reader does, except that text that is not UTF-8 is a damaged record."""
    try:
        return raw.decode()
    except UnicodeDecodeError as exc:
        raise _Unreadable("Unreadable forecast record.") from exc


def _fetch(db, sql, params):
    """Registry rows, where text that is not UTF-8 raises _Unreadable rather than a store fault.

    A busy or corrupt store still raises its own error. The connection may be the caller's, so its reader is restored.
    """
    previous, db.text_factory = db.text_factory, _decoded
    try:
        return db.execute(sql, params).fetchall()
    finally:
        db.text_factory = previous


def _declared(db, provider, market):
    """A forecast is stored for this contract, whatever the holdout may withhold."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='forecast_v1'").fetchone():
        return False
    found = db.execute("SELECT 1 FROM forecast_v1 WHERE provider=? AND market=?", (provider, market)).fetchone()
    return found is not None


def _records(db):
    """Every registry record as stored, with evidence fields that older rows lack."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='forecast_v1'").fetchone():
        return []
    rows = []
    for declaration, outcome in db.execute(
        "SELECT declaration,outcome FROM forecast_v1 ORDER BY provider,market,horizon"
    ):
        result = json.loads(outcome)
        rows.append({**EVIDENCE, **json.loads(declaration), **result, "decided_ms": _decided_ms(result)})
    return rows


class ForecastRegistry:
    def __init__(self, home, *, clock_ms=None):
        self.path = Path(home) / "ops.sqlite"
        self.clock = clock_ms or (lambda: time.time_ns() // 1_000_000)

    def declare(self, item):
        now = self.clock()
        if not _valid(item, now):
            raise ValueError("Invalid forecast declaration.")
        store = OperationalStore(self.path)
        try:
            with closing(store.connect()), store.transaction() as db:
                return _insert(db, item, now)
        except _DAMAGED as exc:
            # A record of this contract is damaged, so nothing was registered.
            raise _unavailable() from exc

    def rows(self):
        from krellbot.application.forecast_split import mask

        return read_sqlite_snapshot(self.path, lambda db: mask(db, _records(db)), missing=[])

    def refresh(self, providers, body):
        if set(body) != {"provider", "market_id"}:
            raise ValueError("Outcome inputs are not accepted.")
        provider, market = body["provider"], body["market_id"]
        # The holdout masks only the list. A damaged holdout record must not
        # stop an open reading from being recorded, so look the record up as stored.
        if not (
            isinstance(provider, str)
            and isinstance(market, str)
            and read_sqlite_snapshot(self.path, lambda db: _declared(db, provider, market), missing=False)
        ):
            raise ValueError("Unknown forecast.")
        client = providers[provider]
        try:
            # A Polymarket read names the condition and token pair it describes (ADR 0913).
            if provider == "polymarket" and hasattr(client, "get_recording_market"):
                current, native_ids = client.get_recording_market(market)
            else:
                current, native_ids = client.get_paper_market(market), None
            if (current.id.provider, current.id.market_ticker) != (provider, market):
                raise ValueError("unexpected market identity")
        except (ValueError, TypeError, KeyError, OverflowError, ArithmeticError, RecursionError) as exc:
            raise PredictionReadError(
                502, "prediction_bad_response", "The provider returned invalid market data."
            ) from exc
        try:
            self.observe(current, native_ids)
        except _DAMAGED as exc:
            # A stored record is damaged, so no horizon recorded this reading.
            raise _unavailable() from exc

    def observe(self, market, native_ids=None):
        """Only a local provider adapter passes a domain market. No caller-supplied outcomes.

        A Polymarket adapter also passes the condition and token IDs of the same read (ADR 0913).
        """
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
            rows = _fetch(db, "SELECT horizon,declaration,outcome FROM forecast_v1 WHERE provider=? AND market=?", pair)
            if not rows:
                raise ValueError("No declared event.")
            pairs = _pairs(db, *pair)
            for horizon, declaration, prior in rows:
                declared = _stored(declaration)["declared_ms"]
                old = _stored(prior)
                key = (*pair, horizon)
                first = _first(pairs, key, old, declared, market, native_ids)
                if first is not None:
                    _keep(db, [(*key, first)])
                same = _same(pairs.get(key, first), native_ids)
                # Every reading keeps its event, even after the outcome is recorded.
                kept = {**old, "events": _events(old, market)}
                if status == "pending" or market.observed_at_ms < declared or not same:
                    # Evidence stops accumulating once an outcome is recorded. A
                    # reading stamped before registration never sets the outcome,
                    # and one of another pair adds only what can stop scoring.
                    new = {**kept, **_evidence(old, declared, market, same)} if old["outcome"] == "pending" else kept
                else:
                    new = {
                        "outcome": status,
                        "outcome_ms": market.observed_at_ms,
                        "target_yes": target,
                        "close_ms": market.close_ts_ms,
                        "event_ticker": market.event_ticker,
                        "events": kept["events"],
                        **_evidence(old, declared, market),
                    }
                    if target is not None and not _proven(declared, horizon, new, market):
                        new.update(outcome="late", target_yes=None)
                    if old["outcome"] != "pending":
                        if (old["outcome"], old["target_yes"]) == (new["outcome"], new["target_yes"]):
                            new = kept
                        else:
                            new.update(outcome="disputed", target_yes=None)
                # Only a reading known to be of the record's own listing can contradict it: any Kalshi reading, or one
                # of the pair a Polymarket forecast keeps. A Polymarket outcome recorded without a pair has none.
                own = key in pairs if market.id.provider == POLYMARKET else market.id.provider == KALSHI
                if new["outcome"] == old["outcome"] and same and own and _contradicts(old, market):
                    # The result stood, yet this reading contradicts it. Only the outcome and its target change: the
                    # record keeps the first outcome's time, close, event and evidence.
                    new = {**new, "outcome": "disputed", "target_yes": None}
                if new == old:
                    continue
                db.execute(
                    "UPDATE forecast_v1 SET outcome=? WHERE provider=? AND market=? AND horizon=?",
                    (json.dumps(new, sort_keys=True), *pair, horizon),
                )
