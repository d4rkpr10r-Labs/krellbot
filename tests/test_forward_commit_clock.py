"""A frame may expire between request validation and the locked entry decision."""

from contextlib import contextmanager

import pytest

from krellbot.application import live_gate
from tests.test_forward_grid import H, Session


def _delay_at_admission(session, monkeypatch, delta):
    original = live_gate.entry_decision

    @contextmanager
    def delayed(*args, **kwargs):
        with original(*args, **kwargs) as allowed:
            session.now += delta
            yield allowed

    monkeypatch.setattr(live_gate, "entry_decision", delayed)


@pytest.mark.parametrize("delta", [-1, H - 1, H, H + 1])
def test_only_a_still_closed_current_bar_can_increase_exposure(home, monkeypatch, delta):
    session = Session(home, monkeypatch)
    session.start()
    _delay_at_admission(session, monkeypatch, delta)
    result = session.tick(3)
    if delta == H - 1:
        assert [fill["side"] for fill in result["result"]["fills"]] == ["buy"]
    else:
        assert result["blocked"] and result["result"]["fills"] == []
    assert session.post({"action": "read"}) == result


def test_reductions_still_settle_when_processing_crosses_the_next_close(home, monkeypatch):
    session = Session(home, monkeypatch)
    session.start()
    session.tick(3)
    _delay_at_admission(session, monkeypatch, H)
    second = session.tick(4)
    assert second["blocked"] and len(second["result"]["fills"]) == 1
    closed = session.tick(5)
    assert closed["blocked"]
    assert [fill["side"] for fill in closed["result"]["fills"]] == ["buy", "sell"]
