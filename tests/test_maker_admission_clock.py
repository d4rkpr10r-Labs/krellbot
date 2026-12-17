"""Freshness must survive the admission wait and pool check."""

from contextlib import contextmanager
from decimal import Decimal

import pytest

from krellbot.application import forward, forward_maker, live_gate
from krellbot.application.spot_capture import INTERVAL_MS
from tests.test_forward_maker import Maker


@pytest.mark.parametrize("phase", ["lock", "pool", "matching"])
@pytest.mark.parametrize("delay", [-1, 2 * INTERVAL_MS - 1, 2 * INTERVAL_MS])
@pytest.mark.parametrize("start", [True, False])
def test_maker_prices_new_risk_only_with_a_current_book(home, monkeypatch, phase, delay, start):
    m = Maker(home, monkeypatch)
    m.observe(1)
    if not start:
        first = m.post("start")
        m.observe(2)
    original, safe = live_gate.entry_decision, forward.safe_pool

    @contextmanager
    def admission(*args):
        with original(*args) as allowed:
            if phase == "lock":
                m.now += delay
            yield allowed

    def check(*args):
        ok = safe(*args)
        if phase == "pool":
            m.now += delay
        return ok

    step = forward_maker._step

    def match(*args):
        result = step(*args)
        if phase == "matching" and not args[-1]:
            m.now += delay
        return result

    monkeypatch.setattr(forward_maker, "_step", match)
    monkeypatch.setattr(live_gate, "entry_decision", admission)
    monkeypatch.setattr(forward, "safe_pool", check)
    fresh = 0 <= delay < 2 * INTERVAL_MS
    if start and not fresh:
        m.post("start", 409)
        m.post("read", 409)
        assert not list((home / "run" / "maker-v1").glob("*.json"))
        return
    if not start and delay < 0:
        m.post("advance", 409)
        assert m.post("read") == first
        return
    result = m.post("start" if start else "advance")
    assert Decimal(result["inventory"]) == int(fresh and not start)
    assert (Decimal(result["reserved_cash"]) > 0) == fresh
    if not fresh:
        assert result["receipt"] != first["receipt"]
        assert result["frozen"] is True
        assert result["committed_ms"] == m.now
        assert m.post("read") == result
        assert not result["fills"] and not result["orders"]
        assert Decimal(result["reserved_cash"]) == 0


def test_expiry_during_admission_preserves_an_already_authorized_sale(home, monkeypatch):
    m = Maker(home, monkeypatch)
    for i in (1, 2):
        m.observe(i)
        m.post("start" if i == 1 else "advance")
    live_gate.engage_kill(home, reason="halt", now=31)
    live_gate.release_kill(home)
    m.observe(3)
    assert Decimal(m.post("advance")["inventory"]) == 1
    m.observe(4)
    original = live_gate.entry_decision

    @contextmanager
    def admission(*args):
        with original(*args) as allowed:
            m.now += 2 * INTERVAL_MS
            yield allowed

    monkeypatch.setattr(live_gate, "entry_decision", admission)
    result = m.post("advance")
    assert [leg["side"] for leg in result["fills"]] == ["sell"]
    assert Decimal(result["inventory"]) == Decimal(result["reserved_cash"]) == 0
