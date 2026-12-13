"""Only the server determines the next admissible time, assets and carrying calendar."""

from tests.test_basket import basket
from tests.test_basket import recording as basket_recording
from tests.test_forward_grid import H, Session
from tests.test_margin_replay import pack, tape


def test_grid_descriptor_comes_from_account_and_cannot_be_submitted_as_a_command(home, monkeypatch):
    s = Session(home, monkeypatch)
    row = s.start()
    fields = row["next_input"]
    assert fields == {"venue": "kraken", "pairs": ["SUIUSD"], "timeframe": "1h", "open_ms": 3 * H, "rate_due": None}
    s.post({"action": "advance", "receipt": s.receipt, "next_input": fields, "observation": s.sample(3)}, 400)
    assert s.post({"action": "read"}) == row
    assert s.tick(3)["next_input"]["open_ms"] == 4 * H


def test_margin_calendar_and_basket_legs_are_locked(home, monkeypatch):
    bars = tape()
    bars["instrument"]["rate_period_bars"] = 2
    bars["rates"] = bars["rates"][:4:2]
    s = Session(home, monkeypatch, pack(), bars)
    assert s.start()["next_input"]["rate_due"] is False
    s.tape["rates"] = []
    assert s.tick(3)["next_input"]["rate_due"] is True
    s = Session(home, monkeypatch, basket(), basket_recording())
    assert s.start()["next_input"]["pairs"] == ["BTCUSD", "ETHUSD"]
    assert s.post({"action": "close", "receipt": s.receipt})["next_input"] is None
