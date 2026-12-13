"""Per-observation isolated margin accounts with independent marks and signed carry."""

from decimal import Decimal

import pytest

from krellbot.application import global_loss, live_gate
from krellbot.application.exposure import paper_exposure
from tests.test_forward_grid import H, Session
from tests.test_margin_replay import pack, tape


@pytest.mark.parametrize(
    "side,product,carry",
    [("short", "linear_perpetual", 4), ("long", "linear_perpetual", -4), ("short", "spot_margin_short", -4)],
)
def test_forward_rates_and_isolated_exposure(home, monkeypatch, side, product, carry):
    s = Session(home, monkeypatch, pack(side, product), tape(product))
    first = s.start(2)
    assert not first["result"]["fills"]
    s.tick(2)
    s.tick(3)
    last = s.tick(4)
    result = last["result"]
    assert Decimal(result["carrying_cash"]) == carry
    (pool,) = paper_exposure(home)["pools"]
    assert pool["pool_id"] == "forward:margin:" + s.id and pool["currency"] == "USDT"
    (position,) = pool["positions"]
    assert position["side"] == side + " BTC"
    assert Decimal(position["quantity"]) == 20
    assert position["valuation"]["source"] == "submitted_mark"
    assert Decimal(pool["valuation"]["net_after_fees"]) == carry
    assert Decimal(pool["valuation"]["open_value"]) == 500 + carry
    assert Decimal(pool["cash"]) == 500


def test_independent_mark_liquidation_triggers_loss_gate(home, monkeypatch):
    s = Session(home, monkeypatch, pack(), tape())
    s.start()
    s.tick(3)
    live_gate.check_paper_loss(home, update={"revision": 0, "limits": {"USDT": "350"}, "max_age_seconds": 7200})
    s.tape["marks"][4]["high"] = "150"
    last = s.tick(4)
    assert last["result"]["liquidated"]
    assert last["status"] == "closed"
    assert live_gate.freeze_state(home).engaged
    assert global_loss.report(home)["usage"]["USDT"]["state"] == "breach"
    assert not paper_exposure(home)["pools"][0]["positions"]


def test_freeze_blocks_new_short_and_allows_cover(home, monkeypatch):
    s = Session(home, monkeypatch, pack(), tape())
    s.start()
    s.tick(3)
    live_gate.engage_kill(home, reason="hold", now=10)
    s.post({"action": "close", "receipt": s.receipt})
    close = s.tick(4)
    assert close["status"] == "closed"
    fill = close["result"]["fills"][-1]
    assert fill["side"] == "buy" and fill["reason"] == "manual_exit"
    assert Decimal(close["result"]["carrying_cash"]) == 2


def test_rates_must_arrive_on_their_own_bar(home, monkeypatch):
    s = Session(home, monkeypatch, pack(), tape())
    first = s.start()
    s.now = 4 * H
    for rates in ([], s.tape["rates"][3:5]):
        s.post({"action": "advance", "receipt": s.receipt, "observation": {**s.sample(3), "rates": rates}}, 400)
        assert s.post({"action": "read"}) == first
    live_gate.engage_kill(home, reason="hold", now=10)
    assert not s.tick(3)["result"]["fills"]
