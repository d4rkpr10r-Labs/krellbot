"""Every display and entry decision expires the same observation at the same instant."""

import pytest

from krellbot.application import exposure, global_loss, live_gate
from tests import test_prediction_market_workflow as pm
from tests.test_basket import basket, recording
from tests.test_forward_grid import Session
from tests.test_forward_maker import Maker
from tests.test_margin_replay import pack, tape
from tests.test_markets_read_api import call
from tests.test_paper_global_loss import PATH, holding, mark, policy

workstation = pm.workstation


def test_oldest_observation_controls_each_currency_and_expires_at_equality(workstation, tmp_path):
    app, headers, venue = workstation
    holding(tmp_path)
    mark(tmp_path, venue.ms - 19999, "96.999999999999999999")
    report = policy(app, headers, {"USD": "5", "USDT": "10"}, age=20)
    assert report["usage"]["USD"]["loss"] == "3.000000000000000001"
    assert report["fresh_for_ms"] == {"USD": 1, "USDT": None}
    venue.ms += 1
    assert call(app, PATH, headers)[2]["usage"]["USD"] == {"state": "stale", "loss": None}


@pytest.mark.parametrize("provider", ["spot", "kalshi", "polymarket"])
def test_mark_at_exact_age_limit_holds_the_next_buy(workstation, tmp_path, provider):
    app, headers, venue = workstation
    if provider == "spot":
        holding(tmp_path)
        mark(tmp_path, venue.ms, "101")
    else:
        cfg = pm.config(provider)
        pm.command(app, headers, "arm", **cfg)
        pm.command(app, headers, "tick", run_id=cfg["run_id"], request_id="buy")
    (pool,) = exposure.paper_exposure(tmp_path)["pools"]
    stamp = pool["positions"][0]["valuation"]["observed_ms"]
    policy(app, headers, {pool["currency"]: "10"}, age=20)
    before = live_gate.freeze_state(tmp_path)
    venue.ms = stamp + 20000
    (expired,) = exposure.paper_exposure(tmp_path)["pools"]
    assert expired["valuation"]["state"] == "stale"
    assert live_gate.freeze_state(tmp_path) == before
    with live_gate.entry_decision(tmp_path, before.generation) as allowed:
        assert not allowed
    assert live_gate.freeze_state(tmp_path).engaged


@pytest.mark.parametrize("kind", ["grid", "basket", "margin", "maker"])
def test_no_raw_forward_price_or_open_value_escapes_an_expired_projection(home, monkeypatch, kind):
    if kind == "maker":
        account = Maker(home, monkeypatch)
        account.observe(1)
        account.post("start")
        account.observe(2)
        account.post("advance")
    else:
        settings = {"grid": (), "margin": (pack(), tape()), "basket": (basket(), recording())}
        account = Session(home, monkeypatch, *settings[kind])
        account.start()
        account.tick(3)
    (fresh,) = exposure.paper_exposure(home)["pools"]
    unit = fresh["currency"]
    assert fresh["positions"]
    live_gate.check_paper_loss(home, update={"revision": 0, "limits": {unit: "999"}, "max_age_seconds": 20})
    assert not live_gate.freeze_state(home).engaged
    account.now += 20000
    (pool,) = exposure.paper_exposure(home)["pools"]
    assert pool["valuation"] == {"state": "stale", "net_after_fees": None, "open_value": None}
    assert all(p["valuation"]["price"] is None and p.get("price") is None for p in pool["positions"])
    assert pool.get("observed_value") is None
    assert global_loss.report(home)["usage"][unit] == {"state": "stale", "loss": None}
    live_gate.check_paper_loss(home)
    assert live_gate.freeze_state(home).engaged


def test_legacy_wallet_and_maker_share_the_shortest_usd_lifetime(home, monkeypatch):
    maker = Maker(home, monkeypatch)
    maker.observe(1)
    maker.post("start")
    maker.observe(2)
    maker.post("advance")
    holding(home)
    mark(home, maker.now - 12001, "99.99")
    live_gate.check_paper_loss(home, update={"revision": 0, "limits": {"USD": "999"}, "max_age_seconds": 20})
    report = global_loss.report(home)
    assert report["fresh_for_ms"] == {"USD": 7999}
    assert report["usage"]["USD"]["state"] == "clear"
    maker.now += 7999
    assert global_loss.report(home)["usage"]["USD"]["state"] == "stale"
    states = {p["pool_id"].split(":")[0]: p["valuation"]["state"] for p in exposure.paper_exposure(home)["pools"]}
    assert states == {"forward": "fresh", "spot": "stale"}
