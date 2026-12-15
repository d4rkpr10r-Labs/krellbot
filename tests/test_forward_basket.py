from decimal import Decimal

import pytest

from krellbot.application import live_gate
from krellbot.application.exposure import paper_exposure
from tests.test_basket import basket, recording
from tests.test_forward_grid import H, Session


def test_one_continuing_wallet_sells_to_fund_rebalance(home, monkeypatch):
    s = Session(home, monkeypatch, basket(), recording())
    assert not s.start(2)["result"]["fills"]
    first = s.tick(2)["result"]
    assert len(first["fills"]) == 2
    s.tick(3)
    result = s.tick(4)["result"]
    assert [(f["side"], f["symbol"]) for f in result["fills"][2:]] == [("sell", "BTC"), ("buy", "ETH")]
    assert result["within_tolerance"]
    (pool,) = paper_exposure(home)["pools"]
    assert pool["pool_id"] == "forward:basket:" + s.id
    assert [p["market"] for p in pool["positions"]] == ["BTCUSD", "ETHUSD"]
    assert Decimal(pool["valuation"]["net_after_fees"]) == Decimal(result["equity"]) - 1000
    assert Decimal(pool["cash"]) == Decimal(result["cash"])


@pytest.mark.parametrize("close", [False, True])
def test_basket_freeze_keeps_reductions_and_manual_exits(home, monkeypatch, close):
    s = Session(home, monkeypatch, basket(), recording())
    s.start()
    s.tick(3)
    live_gate.engage_kill(home, reason="stop", now=11)
    if close:
        s.post({"action": "close", "receipt": s.receipt})
    result = s.tick(4)
    assert result["blocked"]
    assert [f["side"] for f in result["result"]["fills"][2:]] == ["sell"] * (2 if close else 1)
    assert (result["status"] == "closed") == close


def test_aligned_observation_is_atomic(home, monkeypatch):
    s = Session(home, monkeypatch, basket(), recording())
    first = s.start()
    s.now = 4 * H
    obs = s.sample(3)
    obs["series"]["ETHUSD"] = []
    s.post({"action": "advance", "receipt": s.receipt, "observation": obs}, 400)
    assert s.post({"action": "read"}) == first
    assert len(s.tick(3)["result"]["fills"]) == 2
