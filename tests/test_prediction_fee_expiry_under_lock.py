"""A simulated entry cannot keep fee terms beyond either transaction boundary."""

from decimal import Decimal

import pytest

from krellbot.execution.event_contracts import PredictionPaperLedger
from krellbot.predictions.fees import FeeSchedule
from krellbot.storage.outbox import Outbox
from tests.test_prediction_dispatch_clock import events
from tests.test_prediction_portfolio_limits import Clock, Quotes, start, tick


@pytest.mark.parametrize("phase", ["reserve", "dispatch"])
@pytest.mark.parametrize("expired", [False, True])
def test_fee_schedule_is_checked_at_reservation_and_dispatch(tmp_path, monkeypatch, phase, expired):
    venue = Quotes(Clock())
    deadline = venue.clock.ms + 500
    schedule = FeeSchedule("quadratic", Decimal(1), valid_until_ms=deadline)
    monkeypatch.setattr(venue, "get_paper_fees", lambda _market_id: schedule)
    svc = start(tmp_path, venue, "first")
    cls, method = (PredictionPaperLedger, "execute") if phase == "reserve" else (Outbox, "dispatch")
    operation = getattr(cls, method)
    before = []

    def advance(*args, **kwargs):
        before.extend(events(tmp_path))
        venue.clock.ms = deadline - int(not expired)
        return operation(*args, **kwargs)

    monkeypatch.setattr(cls, method, advance)
    result = tick(svc, "first")
    after = events(tmp_path)
    assert before and after[: len(before)] == before
    if phase == "dispatch":
        assert before[-1]["order"]["status"] == "reserved"
    assert result["account"]["reserved"] == "0"
    if not expired:
        assert after[-1]["order"]["status"] == "filled"
        assert after[-1]["posted_ms"] == deadline - 1
        return
    assert result["last_decision"]["reason"] == "fee_schedule_expired"
    assert result["account"]["cash"] == "10"
    assert result["account"]["positions"] == []
    if phase == "reserve":
        assert result["account"]["orders"] == []
    else:
        assert after[-1]["order"]["status"] == "cancelled"
        assert after[-1]["order"]["fills"] == []
