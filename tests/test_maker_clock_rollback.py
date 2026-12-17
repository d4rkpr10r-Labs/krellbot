"""A clock reversal cannot consume a saved quote or release its reservation."""

from contextlib import contextmanager
from decimal import Decimal

import pytest

from krellbot.application import live_gate
from tests.test_forward_maker import Maker


@pytest.mark.parametrize("elapsed", [0, 200])
def test_rollback_preserves_resting_offer_and_journal(home, monkeypatch, elapsed):
    maker = Maker(home, monkeypatch)
    for i in (1, 2):
        maker.observe(i)
        maker.post("start" if i == 1 else "advance")
    live_gate.engage_kill(home, reason="halt", now=31)
    live_gate.release_kill(home)
    maker.observe(3)
    prior = maker.post("advance")
    assert Decimal(prior["reserved_units"]) == 1
    (path,) = (home / "run" / "maker-v1").glob("*.json")
    before = path.read_bytes()
    maker.observe(4)
    maker.now += elapsed
    original = live_gate.entry_decision

    @contextmanager
    def admission(*args):
        with original(*args) as allowed:
            maker.now -= 1
            yield allowed

    with monkeypatch.context() as patch:
        patch.setattr(live_gate, "entry_decision", admission)
        maker.post("advance", 409)
    assert path.read_bytes() == before
    assert maker.post("read") == prior
    maker.now += 1
    result = maker.post("advance")
    assert [leg["side"] for leg in result["fills"]] == ["sell"]
    assert Decimal(result["inventory"]) == 0


def test_clock_rollback_at_admission_cannot_be_masked_by_valuation(home, monkeypatch):
    from krellbot.application import forward

    maker = Maker(home, monkeypatch)
    maker.observe(1)
    prior = maker.post("start")
    maker.observe(2)
    original = live_gate.entry_decision
    safe = forward.safe_pool

    @contextmanager
    def admission(*args):
        with original(*args) as allowed:
            maker.now -= 1
            yield allowed

    def recover(*args):
        maker.now += 1
        return safe(*args)

    monkeypatch.setattr(live_gate, "entry_decision", admission)
    monkeypatch.setattr(forward, "safe_pool", recover)
    maker.post("advance", 409)
    assert maker.post("read") == prior
