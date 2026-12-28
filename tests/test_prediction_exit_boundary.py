"""Optional paper exits preserve both the dispatch clock and replay provenance."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing

import pytest

from krellbot.application.prediction_runs import PredictionRuns, tick_scheduled_predictions
from krellbot.predictions.replay import replay
from krellbot.storage.outbox import Outbox
from tests.test_prediction_dispatch_clock import events
from tests.test_prediction_pack_replay import threshold_pack
from tests.test_prediction_portfolio_limits import Quotes, start, tick
from tests.test_prediction_record_replay import NOW, observation, recording
from tests.test_prediction_run_recovery import Clock


def test_bad_category_is_unknown_and_cannot_crash_a_neighbor_under_a_daily_cap(tmp_path):
    quotes = Quotes(Clock())
    service = start(tmp_path, quotes, "old")
    assert tick(service, "old")["last_decision"]["status"] == "filled"
    limited = start(tmp_path, quotes, "limit", daily_loss="0.82")
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db, db:
        old = json.loads(db.execute("SELECT payload FROM prediction_runs WHERE id='old'").fetchone()[0])
        old["category"] = ["Economics"]
        db.execute("UPDATE prediction_runs SET payload=? WHERE id='old'", (json.dumps(old),))
    result = tick(limited, "limit")
    assert result["last_decision"]["reason"] == "daily_loss_limit"
    assert result["account"]["orders"] == []


@pytest.mark.parametrize(("edge", "filled"), [(86_400_000, True), (172_800_000, False)])
def test_exit_dispatch_crossing_midnight_books_at_dispatch_and_market_close_cancels(
    tmp_path, monkeypatch, edge, filled
):
    quotes = Quotes(Clock())
    service = start(tmp_path, quotes, "position", stop_loss="0.25")
    assert tick(service, "position")["last_decision"]["status"] == "filled"
    quotes.bid = "0.20"
    quotes.clock.ms = edge - 1000
    dispatch = Outbox.dispatch

    def cross_boundary(outbox, coid, body, send, **kwargs):
        quotes.clock.ms = edge + 1
        return dispatch(outbox, coid, body, send, **kwargs)

    monkeypatch.setattr(Outbox, "dispatch", cross_boundary)
    decision = tick(service, "position", "exit")["last_decision"]
    if filled:
        assert decision["status"] == "filled"
        assert events(tmp_path)[-1]["posted_ms"] == edge + 1
        assert decision["order"]["intent"] == "sell_yes"
    else:
        assert decision["status"] == "cancelled"
        assert decision["order"]["fills"] == []


def test_completed_exit_is_recovered_without_a_provider(tmp_path):
    quotes = Quotes(Clock())
    service = start(tmp_path, quotes, "position", take_profit="0.60")
    assert tick(service, "position")["last_decision"]["status"] == "filled"
    quotes.bid, quotes.price = "0.65", "0.70"
    assert tick(service, "position", "exit")["last_decision"]["status"] == "filled"
    restarted = PredictionRuns(tmp_path, {}, clock_ms=quotes.clock)
    result = tick(restarted, "position", "after-exit")
    assert result["last_decision"]["status"] == "exited"
    assert result["account"]["positions"][0]["quantity"] == "0"


def test_draft_replay_reports_an_exit_pending_after_forecast_expiry_and_refuses_queue_simulation():
    pack = threshold_pack()
    pack["forecast"]["expires_at_ms"] = NOW + 1500
    pack["risk"]["take_profit"] = "0.62"
    last = observation(NOW + 2000)
    last["book"]["yes_bids"][0]["price"] = "0.65"
    last["book"]["no_asks"][0]["price"] = "0.35"
    last["book"]["yes_asks"][0]["price"] = "0.70"
    last["book"]["no_bids"][0]["price"] = "0.30"
    data = recording(observation(NOW), observation(NOW + 1000), last)
    report = replay(data, {"pack": pack})
    assert report["events"][-1]["intent"] == "sell_yes"
    assert report["events"][-1]["status"] == "waiting"
    assert report["pending_at_end"]
    assert report["evidence"]["kind"] == "draft"
    with pytest.raises(ValueError, match="does not model bid-triggered exits"):
        replay(data, {"pack": pack}, execution={"queue_ahead": "0", "latency_ms": 0})


def test_retrying_the_interrupted_exit_request_restores_the_terminal_marker(tmp_path, monkeypatch):
    quotes = Quotes(Clock())
    service = start(tmp_path, quotes, "position", take_profit="0.60")
    assert tick(service, "position")["last_decision"]["status"] == "filled"
    quotes.bid, quotes.price = "0.65", "0.70"

    def interrupt(db, run):
        assert run["exited"]
        raise InterruptedError

    with monkeypatch.context() as patch:
        patch.setattr(PredictionRuns, "_save", staticmethod(interrupt))
        with pytest.raises(InterruptedError):
            tick(service, "position", "sell")

    restarted = PredictionRuns(tmp_path, {}, clock_ms=quotes.clock)
    receipt = tick(restarted, "position", "sell")
    assert receipt["last_decision"]["reason"] == "interrupted_tick"
    assert receipt["last_decision"]["order"]["intent"] == "sell_yes"
    assert receipt["last_decision"]["order"]["filled"] == "2"
    assert restarted.detail("position")["exited"]
    assert restarted.detail("position")["account"]["positions"][0]["quantity"] == "0"


def test_missing_check_time_cannot_stop_a_healthy_scheduled_exit(tmp_path):
    quotes = Quotes(Clock())
    service = start(tmp_path, quotes, "position", take_profit="0.60")
    assert tick(service, "position")["last_decision"]["status"] == "filled"
    start(tmp_path, quotes, "damaged")
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db, db:
        damaged = json.loads(db.execute("SELECT payload FROM prediction_runs WHERE id='damaged'").fetchone()[0])
        damaged.pop("last_check_ms")
        db.execute("UPDATE prediction_runs SET payload=? WHERE id='damaged'", (json.dumps(damaged),))
    quotes.bid, quotes.price = "0.65", "0.70"
    assert tick_scheduled_predictions(tmp_path, providers={"kalshi": quotes}, clock_ms=quotes.clock) == 1
    assert service.detail("position")["last_decision"]["order"]["intent"] == "sell_yes"
    assert service.detail("position")["account"]["positions"][0]["quantity"] == "0"
