"""An estimate is registered only as reviewed: once, recomputed by the workstation, then scored like any forecast."""

import sqlite3
import threading
from contextlib import closing
from dataclasses import replace
from decimal import Decimal

import pytest

from krellbot.application.forecast_estimate import digest, forecast
from krellbot.application.forecast_split import FrozenSplit
from krellbot.application.forecasts import ForecastRegistry
from krellbot.application.prediction_runs import PredictionRuns
from krellbot.storage.database import OperationalStore
from tests import test_prediction_run_recovery as recovery
from tests.test_forecast_registry import post
from tests.test_forecast_split import FINAL
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app

fixture = recovery.fixture
ESTIMATE = "/api/v1/prediction-forecasts/estimate"
SCORES = "/api/v1/prediction-forecasts/scores"
HOUR = 3_600_000
BUSY = {"error": {"code": "forecasts_busy", "message": "The local store is busy. Try again shortly."}}
CHANGED = {"error": {"code": "estimate_changed", "message": "The estimate changed after review. Review it again."}}
INVALID = {
    "error": {"code": "invalid_estimate", "message": "Check the contract, the counts, the source and both times."}
}


def inputs(clock, **change):
    return {
        "provider": "kalshi",
        "market_id": "BINARY",
        "cases": 10,
        "yes": 8,
        "source": "My notes on ten comparable releases",
        "as_of_ms": clock.ms,
        "expires_at_ms": clock.ms + HOUR,
        **change,
    }


@pytest.fixture
def workstation(tmp_path, fixture, monkeypatch):
    """An authenticated workstation on the fixture clock, where any provider read fails the test."""
    _, clock, client, _ = fixture
    monkeypatch.setattr("time.time_ns", lambda: clock.ms * 1_000_000)
    app = _build_app(tmp_path)
    headers = session(app)

    def no_provider(**kw):
        raise AssertionError("An estimate read a provider.")

    monkeypatch.setattr("krellbot.api.predictions.prediction_providers", no_provider)
    return app, headers, clock, client


def stored(home):
    """Every registry record exactly as stored, or none."""
    with closing(sqlite3.connect(home / "ops.sqlite")) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='forecast_v1'").fetchone():
            return []
        return db.execute("SELECT * FROM forecast_v1 ORDER BY provider,market,horizon").fetchall()


def test_a_preview_answers_the_values_and_their_digest_and_writes_nothing(tmp_path, workstation):
    app, headers, clock, _ = workstation
    status, extra, body = post(app, ESTIMATE, headers, {"inputs": inputs(clock)})
    assert status == 200 and extra["cache-control"] == "no-store"
    item = forecast(inputs(clock), clock.ms)
    assert body == {"forecast": item, "sha256": digest(item)}
    assert body["forecast"]["probability_yes"] == "0.750000000000"
    assert body["forecast"]["input_version"] == "past-outcomes-v1/8-of-10"
    assert body["forecast"]["source"] == "My notes on ten comparable releases"
    assert stored(tmp_path) == []
    # The same inputs give the same answer.
    assert post(app, ESTIMATE, headers, {"inputs": inputs(clock)})[2] == body


def test_a_confirmation_registers_exactly_the_reviewed_values_once(tmp_path, workstation):
    app, headers, clock, _ = workstation
    reviewed = inputs(clock)
    shown = post(app, ESTIMATE, headers, {"inputs": reviewed})[2]
    clock.ms += 5
    confirm = {"inputs": reviewed, "confirm": shown["sha256"]}
    status, extra, body = post(app, ESTIMATE, headers, confirm)
    assert (status, body, extra["cache-control"]) == (200, {"registered": True}, "no-store")
    (row,) = ForecastRegistry(tmp_path).rows()
    assert {k: row[k] for k in shown["forecast"]} == shown["forecast"]
    assert (row["declared_ms"], row["run_id"], row["pack_revision"], row["outcome"]) == (
        clock.ms,
        None,
        None,
        "pending",
    )
    before = stored(tmp_path)
    # A replayed confirmation, now or later, registers nothing more and changes nothing.
    for _ in range(2):
        clock.ms += 7
        assert post(app, ESTIMATE, headers, confirm)[::2] == (200, {"registered": False})
    assert stored(tmp_path) == before


@pytest.mark.parametrize(
    "change",
    [
        {"provider": "polymarket", "market_id": "123"},
        {"market_id": "OTHER"},
        {"cases": 11},
        {"yes": 7},
        {"source": "Someone else's notes"},
        {"as_of_ms": -1},
        {"expires_at_ms": 1},
    ],
)
def test_a_confirmation_with_any_changed_value_registers_nothing(tmp_path, workstation, change):
    app, headers, clock, _ = workstation
    reviewed = inputs(clock)
    shown = post(app, ESTIMATE, headers, {"inputs": reviewed})[2]
    changed = {**reviewed, **{k: reviewed[k] + v if k.endswith("_ms") else v for k, v in change.items()}}
    status, _, body = post(app, ESTIMATE, headers, {"inputs": changed, "confirm": shown["sha256"]})
    assert (status, body) == (409, CHANGED)
    # Not even the forecast the changed values give, nor the reviewed one.
    assert stored(tmp_path) == []
    assert post(app, ESTIMATE, headers, {"inputs": reviewed, "confirm": shown["sha256"]})[::2] == (
        200,
        {"registered": True},
    )


@pytest.mark.parametrize("step", ["expired", "clock stepped back before the data time"])
def test_a_confirmation_the_workstation_can_no_longer_accept_registers_nothing(tmp_path, workstation, step):
    app, headers, clock, _ = workstation
    reviewed = inputs(clock, as_of_ms=clock.ms - 10)
    shown = post(app, ESTIMATE, headers, {"inputs": reviewed})[2]
    clock.ms = reviewed["expires_at_ms"] if step == "expired" else reviewed["as_of_ms"] - 1
    status, extra, body = post(app, ESTIMATE, headers, {"inputs": reviewed, "confirm": shown["sha256"]})
    assert (status, body, extra["cache-control"]) == (400, INVALID, "no-store")
    assert stored(tmp_path) == []


def test_a_confirmation_that_is_not_a_digest_registers_nothing(tmp_path, workstation):
    app, headers, clock, _ = workstation
    for confirm in ("", "0" * 63, "A" * 64, 7, None, ["0" * 64]):
        status, _, body = post(app, ESTIMATE, headers, {"inputs": inputs(clock), "confirm": confirm})
        assert (status, body) == (400, INVALID)
    assert stored(tmp_path) == []


def test_a_busy_store_registers_nothing_and_a_retry_registers_once(tmp_path, workstation):
    app, headers, clock, _ = workstation
    shown = post(app, ESTIMATE, headers, {"inputs": inputs(clock)})[2]
    confirm = {"inputs": inputs(clock), "confirm": shown["sha256"]}
    with closing(OperationalStore(tmp_path / "ops.sqlite").connect()):
        pass
    with closing(sqlite3.connect(tmp_path / "ops.sqlite", isolation_level=None)) as other:
        other.execute("BEGIN IMMEDIATE")
        try:
            status, extra, body = post(app, ESTIMATE, headers, confirm)
            # A preview never touches the store, so it still answers.
            assert post(app, ESTIMATE, headers, {"inputs": inputs(clock)})[::2] == (200, shown)
        finally:
            other.execute("ROLLBACK")
    assert (status, extra["retry-after"], extra["cache-control"], body) == (409, "1", "no-store", BUSY)
    assert stored(tmp_path) == []
    assert post(app, ESTIMATE, headers, confirm)[::2] == (200, {"registered": True})
    assert post(app, ESTIMATE, headers, confirm)[::2] == (200, {"registered": False})
    assert len(stored(tmp_path)) == 1


def test_doubled_confirmations_at_the_same_moment_register_exactly_once(tmp_path, workstation):
    app, headers, clock, _ = workstation
    shown = post(app, ESTIMATE, headers, {"inputs": inputs(clock)})[2]
    confirm = {"inputs": inputs(clock), "confirm": shown["sha256"]}
    # The store exists first. Threads that create a fresh store at the same moment can collide on its schema
    # migration, which the store reports as damage. That is the store's own matter, and a typed declaration meets it too.
    with closing(OperationalStore(tmp_path / "ops.sqlite").connect()):
        pass
    start = threading.Barrier(6)
    answers = []

    def send():
        start.wait()
        answers.append(post(app, ESTIMATE, headers, confirm)[::2])

    workers = [threading.Thread(target=send) for _ in range(6)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    assert answers.count((200, {"registered": True})) == 1
    assert all(answer in [(200, {"registered": True}), (200, {"registered": False}), (409, BUSY)] for answer in answers)
    assert len(stored(tmp_path)) == 1


def test_a_registered_estimate_is_scored_like_any_forecast_and_starts_nothing(tmp_path, workstation):
    app, headers, clock, client = workstation
    registry = ForecastRegistry(tmp_path, clock_ms=clock)

    def register(key, cases, yes):
        reviewed = inputs(clock, market_id=key, cases=cases, yes=yes)
        shown = post(app, ESTIMATE, headers, {"inputs": reviewed})[2]
        assert post(app, ESTIMATE, headers, {"inputs": reviewed, "confirm": shown["sha256"]})[::2] == (
            200,
            {"registered": True},
        )
        # The market is seen open after the registration, then final.
        clock.ms += 1
        registry.observe(replace(client.get_paper_market(key), event_ticker=key))
        clock.ms += 100

    register("TRAIN", 10, 8)
    registry.observe(replace(client.get_paper_market("TRAIN"), event_ticker="TRAIN", close_ts_ms=clock.ms, **FINAL))
    clock.ms += 100
    cutoff = clock.ms
    register("TEST", 1, 1)
    no = {**FINAL, "result": "no", "settlement_value": Decimal(0)}
    registry.observe(replace(client.get_paper_market("TEST"), event_ticker="TEST", close_ts_ms=clock.ms, **no))
    clock.ms += 100
    sealed = FrozenSplit(tmp_path).lock(cutoff, embargo_ms=0)
    assert sealed["counts"] == {"train": 1, "held": 1}
    scores = call(app, SCORES, headers[:3])[2]
    # (0.75 - 1)^2: the estimate scores as the probability it was registered with.
    assert (scores["state"], scores["train"]["n"], scores["train"]["brier"]) == ("locked", 1, "0.0625")
    FrozenSplit(tmp_path).reveal(sealed["sha256"])
    test = call(app, SCORES, headers[:3])[2]["test"]
    # (0.666666666667 - 0)^2, exactly.
    assert (test["n"], test["brier"]) == (1, "0.444444444444888888888889")
    # No paper run, order, fill or ledger entry came of any of it.
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db:
        assert db.execute("SELECT COUNT(*) FROM ledger").fetchone() == (0,)
        assert not db.execute("SELECT 1 FROM sqlite_master WHERE name='prediction_runs'").fetchone()
    assert {row["run_id"] for row in registry.rows()} == {None}
    assert PredictionRuns(tmp_path, {}, clock_ms=clock).status() == {"runs": []}
    assert not (tmp_path / "run" / "prediction-runs.enabled").exists()
