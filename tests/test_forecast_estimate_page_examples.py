"""The estimate answers the page's tests replay are exactly what the workstation answers, so the page cannot drift.

When an answer changes on purpose, write the file again from `answers` with the same home and clock.
"""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from krellbot.application.forecast_estimate import probability
from krellbot.storage.database import OperationalStore
from tests import test_prediction_run_recovery as recovery
from tests.test_forecast_panel_examples import refusal
from tests.test_forecast_scores import SCORES
from tests.test_forecast_split import LIST, damage, post
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app

fixture = recovery.fixture
EXAMPLES = Path(__file__).parents[1] / "frontend/src/features/markets/forecastEstimateExamples.json"
ESTIMATE = LIST + "/estimate"
# Whole minutes, which the page's UTC fields can enter: 1970-01-01T00:16 and 01:16.
INPUTS = {
    "provider": "polymarket",
    "market_id": "123",
    "cases": 10,
    "yes": 8,
    "source": "My list of ten comparable rulings",
    "as_of_ms": 960_000,
    "expires_at_ms": 4_560_000,
}
OTHER = {**INPUTS, "provider": "kalshi", "market_id": "KXRATE-26JAN", "cases": 3, "yes": 0}
# Counts whose estimates the page works out itself: the extremes, exact ties both ways, and others.
COUNTS = [
    (0, 1),
    (1, 1),
    (0, 2),
    (2, 2),
    (1, 3),
    (2, 3),
    (3, 7),
    (8, 10),
    (5, 10),
    (7, 12),
    (0, 8190),
    (2, 8190),
    (8186, 8190),
    (8188, 8190),
    (123_456, 654_321),
    (500_000, 999_998),
    (0, 1_000_000),
    (1, 1_000_000),
    (999_999, 1_000_000),
    (1_000_000, 1_000_000),
]


def answers(home, clock, monkeypatch):
    """Every answer the page's tests replay, from one home, in the order a person meets them."""
    monkeypatch.setattr("time.time_ns", lambda: clock.ms * 1_000_000)
    app = _build_app(home)
    headers = session(app)
    reads = headers[:3]
    found = {"inputs": INPUTS, "other_inputs": OTHER}
    found["probabilities"] = [[yes, cases, probability(yes, cases)] for yes, cases in COUNTS]
    found["scores"] = call(app, SCORES, reads)[2]
    found["list_before"] = call(app, LIST, reads)[2]
    found["preview"] = post(app, headers, {"inputs": INPUTS}, ESTIMATE)[2]
    found["other_preview"] = post(app, headers, {"inputs": OTHER}, ESTIMATE)[2]
    found["invalid"] = refusal(post(app, headers, {"inputs": {**INPUTS, "expires_at_ms": 960_000}}, ESTIMATE))
    confirm = {"inputs": INPUTS, "confirm": found["preview"]["sha256"]}
    found["changed"] = refusal(post(app, headers, {**confirm, "inputs": {**INPUTS, "yes": 7}}, ESTIMATE))
    with closing(OperationalStore(home / "ops.sqlite").connect()):
        pass
    with closing(sqlite3.connect(home / "ops.sqlite", isolation_level=None)) as other:
        other.execute("BEGIN IMMEDIATE")
        try:
            found["busy"] = refusal(post(app, headers, confirm, ESTIMATE))
        finally:
            other.execute("ROLLBACK")
    found["registered"] = post(app, headers, confirm, ESTIMATE)[2]
    found["list_after"] = call(app, LIST, reads)[2]
    clock.ms += 1
    found["not_registered"] = post(app, headers, confirm, ESTIMATE)[2]
    damage(home, "UPDATE forecast_v1 SET outcome='{' WHERE market='123'")
    found["unavailable"] = refusal(post(app, headers, confirm, ESTIMATE))
    return found


def test_estimate_examples_are_the_workstations_own_answers(tmp_path, fixture, monkeypatch):
    _, clock, _, _ = fixture
    found = answers(tmp_path, clock, monkeypatch)
    # The states the page must handle, so a regenerated file still covers each.
    assert found["scores"] == {"state": "unlocked"} and found["list_before"] == {"forecasts": []}
    assert found["preview"]["forecast"]["probability_yes"] == "0.750000000000"
    assert found["other_preview"]["forecast"]["probability_yes"] == "0.200000000000"
    assert (found["registered"], found["not_registered"]) == ({"registered": True}, {"registered": False})
    (row,) = found["list_after"]["forecasts"]
    assert {k: row[k] for k in found["preview"]["forecast"]} == found["preview"]["forecast"]
    statuses = {k: found[k]["status"] for k in ("invalid", "changed", "busy", "unavailable")}
    assert statuses == {"invalid": 400, "changed": 409, "busy": 409, "unavailable": 503}
    assert found["busy"]["retry_after"] == "1"
    assert json.loads(EXAMPLES.read_text(encoding="utf-8")) == found
