"""Admission must survive both transaction boundaries within a UTC day."""

from dataclasses import replace

import pytest

from krellbot.application.prediction_runs import PredictionRuns
from krellbot.execution.event_contracts import PredictionPaperLedger
from krellbot.storage.outbox import Outbox
from tests.test_prediction_dispatch_clock import events
from tests.test_prediction_portfolio_limits import Clock, Quotes, tick
from tests.test_prediction_strategy_rules import strategy


@pytest.mark.parametrize("phase", ["reserve", "dispatch"])
@pytest.mark.parametrize(
    ("boundary", "expected"),
    [
        ("forecast", "forecast_expired"),
        ("close", "market_closed"),
        ("age", "stale_decision"),
        ("inside", "filled"),
    ],
)
def test_transaction_rechecks_time(tmp_path, monkeypatch, phase, boundary, expected):
    venue = Quotes(Clock())
    initial = venue.clock.ms
    deadline = initial + 1_000
    if boundary in ("close", "inside"):
        original = venue.get_paper_market
        monkeypatch.setattr(venue, "get_paper_market", lambda key: replace(original(key), close_ts_ms=deadline))
    expiry = deadline if boundary in ("forecast", "inside") else initial + 120_000
    svc = PredictionRuns(tmp_path, {"kalshi": venue}, clock_ms=venue.clock)
    svc.command("arm", {"pack": strategy(quantity="2", expires_at_ms=expiry)})
    cls, method = (PredictionPaperLedger, "execute") if phase == "reserve" else (Outbox, "dispatch")
    operation = getattr(cls, method)
    before = []

    def advance(*args, **kwargs):
        before.extend(events(tmp_path))
        venue.clock.ms = initial + 60_010 if boundary == "age" else deadline - int(boundary == "inside")
        return operation(*args, **kwargs)

    monkeypatch.setattr(cls, method, advance)
    result = tick(svc, "forecast")
    after = events(tmp_path)
    assert before and after[: len(before)] == before
    if phase == "dispatch":
        assert before[-1]["order"]["status"] == "reserved"
    assert result["account"]["reserved"] == "0"
    if expected == "filled":
        assert after[-1]["order"]["status"] == "filled"
        assert after[-1]["posted_ms"] == deadline - 1
        return
    assert result["last_decision"]["reason"] == expected
    assert result["account"]["cash"] == "10"
    assert result["account"]["positions"] == []
    if phase == "reserve":
        assert result["account"]["orders"] == []
    else:
        assert after[-1]["order"]["status"] == "cancelled"
        assert after[-1]["order"]["fills"] == []
