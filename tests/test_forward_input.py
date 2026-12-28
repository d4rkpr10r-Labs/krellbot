"""Only the server determines the next admissible time, assets and carrying calendar."""

from tests.test_forward_basket import Basket
from tests.test_forward_grid import H, Session
from tests.test_forward_margin import Margin, tape


def test_grid_descriptor_comes_from_account_and_cannot_be_submitted_as_a_command(home, monkeypatch):
    s = Session(home, monkeypatch)
    row = s.start()
    fields = row["next_input"]
    assert fields == {"venue": "kraken", "pairs": ["SUIUSD"], "timeframe": "1h", "open_ms": 3 * H, "rate_due": None}
    s.post({"action": "advance", "receipt": s.receipt, "next_input": fields, "observation": s.sample(3)}, 400)
    assert s.post({"action": "read"}) == row
    assert s.tick(3)["next_input"]["open_ms"] == 4 * H


def test_margin_calendar_and_basket_legs_are_locked(home, monkeypatch):
    s = Margin(home, monkeypatch, tape(every=2))
    assert s.start()["next_input"]["rate_due"] is False
    assert s.tick(3)["next_input"]["rate_due"] is True
    s = Basket(home, monkeypatch)
    assert s.start()["next_input"]["pairs"] == ["BTCUSD", "ETHUSD"]
    assert s.post({"action": "close", "receipt": s.receipt})["next_input"] is None
