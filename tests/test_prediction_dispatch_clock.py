"""Verify durable intent separately from the eventual simulated entry."""

import json
import sqlite3
from contextlib import closing

import pytest

from krellbot.application.prediction_runs import PredictionRuns, tick_scheduled_predictions
from krellbot.storage.outbox import Outbox
from tests.test_prediction_portfolio_limits import Clock, Quotes, start, tick


def events(path):
    with closing(sqlite3.connect(path / "ops.sqlite")) as db:
        return [json.loads(row[0]) for row in db.execute("SELECT payload FROM ledger ORDER BY id")]


@pytest.mark.parametrize(
    ("delay", "expected"),
    [(0, "filled"), (5, "filled"), (-1, "entry_clock_regressed"), (100, "entry_day_changed")],
)
def test_entry_dispatch_uses_current_clock(tmp_path, monkeypatch, delay, expected):
    venue = Quotes(Clock())
    svc = start(tmp_path, venue, "first", daily_loss="1")
    venue.clock.ms = 86_400_000 - 50
    original = Outbox.dispatch
    before = []

    def move(box, coid, body, send, **kwargs):
        before.extend(events(tmp_path))
        assert before[-1]["order"]["status"] == "reserved"
        venue.clock.ms += delay
        return original(box, coid, body, send, **kwargs)

    monkeypatch.setattr(Outbox, "dispatch", move)
    result = tick(svc, "first")
    after = events(tmp_path)
    assert before and after[: len(before)] == before
    final = after[-1]
    assert final["order"]["coid"] == before[-1]["order"]["coid"]
    assert result["account"]["reserved"] == "0"
    if expected == "filled":
        assert final["order"]["status"] == "filled"
        assert final["posted_ms"] == venue.clock.ms
    else:
        assert final["order"]["status"] == "cancelled"
        assert final["order"]["reason"] == expected
        assert not final["order"]["fills"]
        assert result["account"]["cash"] == "10"
        assert result["account"]["positions"] == []


def test_recover_full_exit_before_receipt(tmp_path, monkeypatch):
    venue = Quotes(Clock())
    service = start(tmp_path, venue, "first", take_profit="0.60")
    assert tick(service, "first")["last_decision"]["status"] == "filled"
    venue.bid, venue.price = "0.65", "0.70"

    def crash(db, run):
        assert run["exited"]
        raise InterruptedError

    with monkeypatch.context() as patch:
        patch.setattr(PredictionRuns, "_save", staticmethod(crash))
        with pytest.raises(InterruptedError):
            tick(service, "first", "sell")
    restarted = PredictionRuns(tmp_path, {"kalshi": venue}, clock_ms=venue.clock)
    recovered = tick(restarted, "first", "restart")
    assert recovered["last_decision"]["status"] == "exited"
    assert restarted.detail("first")["exited"]
    previous = events(tmp_path)
    venue.clock.ms += 60_000
    assert tick_scheduled_predictions(tmp_path, providers={}, clock_ms=venue.clock) == 0
    assert events(tmp_path) == previous
