"""The forecast panel's example answers are exactly what the workstation answers, so the page cannot drift.

When an answer changes on purpose, write the file again from `answers` with the same home and clock.
"""

import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

from krellbot.application.forecasts import ForecastRegistry
from krellbot.application.observation_store import ObservationStore
from krellbot.predictions.public_http import PredictionReadError
from tests import test_prediction_run_recovery as recovery
from tests.test_forecast_lock_interrupted_archive import leave_hot_journal
from tests.test_forecast_registry import declared
from tests.test_forecast_scores import SCORES, save
from tests.test_forecast_split import FINAL, LIST, OBSERVE, VOID, post
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app

fixture = recovery.fixture
EXAMPLES = Path(__file__).parents[1] / "frontend/src/features/markets/forecastExamples.json"
NO = {"result": "no", "settlement_value": Decimal(0)}


def settle(registry, client, clock, store, key, probability, *, matched=True, **final):
    """Declare ``key``, see it open, then settle it. A matched forecast has a capture just before it."""
    if matched:
        save(store, key, clock.ms - 1, open_ts_ms=0, event_ticker=key)
    registry.declare(declared(market_id=key, as_of_ms=clock.ms, probability_yes=probability))
    clock.ms += 1
    registry.observe(replace(client.get_paper_market(key), event_ticker=key))
    clock.ms += 100
    final = {"event_ticker": key, "close_ts_ms": clock.ms, **FINAL, **final}
    registry.observe(replace(client.get_paper_market(key), **final))
    clock.ms += 100


class Refusing:
    """A provider that refuses as the public reader does: no market, a rate limit or no connection."""

    def __init__(self, error):
        self.error = error

    def get_paper_market(self, market_id):
        raise self.error


PROVIDER_REFUSALS = {
    "check_not_found": PredictionReadError(404, "prediction_not_found", "The market data was not found."),
    "check_rate_limited": PredictionReadError(
        429, "prediction_rate_limited", "The provider is busy. Try again shortly.", retry_after=7
    ),
    "check_unavailable": PredictionReadError(503, "prediction_unavailable", "Public market data is unavailable."),
}


def refusal(answer):
    status, headers, body = answer
    return {"status": status, "retry_after": headers.get("retry-after"), "body": body}


def answers(home, clock, client, monkeypatch):
    """Every answer the page's tests replay, from one home, in the order a person meets them."""
    app = _build_app(home)
    headers = session(app)
    reads = headers[:3]
    store = ObservationStore(home)
    registry = ForecastRegistry(home, clock_ms=clock)
    # Two training forecasts with midpoints in separate events, and one without a capture.
    settle(registry, client, clock, store, "TRAIN-A", "0.8")
    settle(registry, client, clock, store, "TRAIN-B", "0.3", **NO)
    settle(registry, client, clock, store, "TRAIN-C", "0.6", matched=False)
    registry.declare(declared(market_id="SKIPPED", as_of_ms=clock.ms, probability_yes=None, skip_reason="no_data"))
    # A cutoff on a whole minute, which the page's minute field can enter.
    clock.ms += 60_000 - clock.ms % 60_000
    cutoff = clock.ms
    # One test forecast in one event, a void one, and one still pending.
    settle(registry, client, clock, store, "TEST-A", "0.7")
    settle(registry, client, clock, store, "TEST-VOID", "0.5", **VOID)
    registry.declare(declared(market_id="PENDING", as_of_ms=clock.ms, probability_yes="0.55"))
    found = {"list_unlocked": call(app, LIST, reads)[2], "scores_unlocked": call(app, SCORES, reads)[2]}
    clock.ms += 1
    monkeypatch.setattr("time.time_ns", lambda: clock.ms * 1_000_000)
    pending = {"provider": "kalshi", "market_id": "PENDING"}
    with monkeypatch.context() as offline:
        offline.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
        found["check_offline"] = refusal(post(app, headers, pending, OBSERVE))
    for key, error in PROVIDER_REFUSALS.items():
        with monkeypatch.context() as provider:
            provider.setattr(
                "krellbot.api.predictions.prediction_providers", lambda error=error, **kw: {"kalshi": Refusing(error)}
            )
            found[key] = refusal(post(app, headers, pending, OBSERVE))
    monkeypatch.setattr("krellbot.api.predictions.prediction_providers", lambda **kw: {"kalshi": client})
    # A contract with no declaration: a list read before the records changed can still name one.
    found["check_unknown"] = refusal(post(app, headers, {"provider": "kalshi", "market_id": "UNDECLARED"}, OBSERVE))
    found["checked"] = post(app, headers, pending, OBSERVE)[2]
    plan = {"cutoff_ms": cutoff, "embargo_ms": 0}
    with closing(sqlite3.connect(store.path, isolation_level=None)) as other:
        other.execute("BEGIN EXCLUSIVE")
        try:
            found["capture_busy"] = refusal(post(app, headers, plan))
        finally:
            other.execute("ROLLBACK")
    leave_hot_journal(store)
    found["capture_interrupted"] = refusal(post(app, headers, plan))
    ObservationStore(home)
    saved = store.path.read_bytes()
    store.path.write_bytes(b"not an archive")
    found["capture_unavailable"] = refusal(post(app, headers, plan))
    store.path.write_bytes(saved)
    found["lock"] = post(app, headers, plan)[2]
    found["holdout_unavailable"] = refusal(post(app, headers, {**plan, "embargo_ms": 1}))
    found["scores_locked"] = call(app, SCORES, reads)[2]
    found["list_locked"] = call(app, LIST, reads)[2]
    found["reveal"] = post(app, headers, {"reveal": found["lock"]["sha256"]})[2]
    found["scores_revealed"] = call(app, SCORES, reads)[2]
    found["list_revealed"] = call(app, LIST, reads)[2]
    with closing(sqlite3.connect(home / "ops.sqlite")) as db, db:
        db.execute("UPDATE forecast_v1 SET outcome='{' WHERE market='TRAIN-A'")
        db.execute("UPDATE forecast_holdout_v1 SET digest='0'")
    found["list_unavailable"] = refusal(call(app, LIST, reads))
    found["scores_unavailable"] = refusal(call(app, SCORES, reads))
    return found


def test_panel_examples_are_the_workstations_own_answers(tmp_path, fixture, monkeypatch):
    _, clock, client, _ = fixture
    found = answers(tmp_path, clock, client, monkeypatch)
    # The states the page must handle, so a regenerated file still covers each.
    assert found["scores_unlocked"] == {"state": "unlocked"}
    assert found["scores_locked"]["state"] == "locked" and "test" not in found["scores_locked"]
    assert found["scores_locked"]["train"]["clusters"] == 2 and found["scores_locked"]["train"]["unmatched"] == 1
    assert found["scores_revealed"]["test"]["clusters"] == 1 and found["scores_revealed"]["test"]["interval"] is None
    assert {row["outcome"] for row in found["list_locked"]["forecasts"]} == {"settled", "withheld"}
    archive = ("capture_busy", "capture_interrupted", "capture_unavailable")
    assert [found[k]["status"] for k in archive] == [409, 409, 503]
    checks = ("check_offline", "check_not_found", "check_rate_limited", "check_unavailable", "check_unknown")
    assert [found[k]["status"] for k in checks] == [403, 404, 429, 503, 400]
    assert found["check_rate_limited"]["retry_after"] == "7"
    assert found["list_unavailable"]["status"] == found["scores_unavailable"]["status"] == 503
    assert json.loads(EXAMPLES.read_text(encoding="utf-8")) == found
