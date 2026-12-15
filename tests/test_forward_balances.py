"""Outstanding grid liquidity and posted costs use the committed account records."""

from decimal import Decimal as D

from krellbot.application import live_gate
from krellbot.application.exposure import paper_exposure
from tests.test_forward_grid import Session
from tests.test_grid_replay import recording


def test_cash_committed_to_the_next_bid_is_not_available(home, monkeypatch):
    grid = Session(home, monkeypatch)
    grid.start()
    grid.tick(3)
    (pool,) = paper_exposure(home)["pools"]
    assert D(pool["cash"]) == 360
    assert D(pool["reserved"]) == 40
    assert D(pool["available"]) == 320
    live_gate.engage_kill(home, reason="stop", now=10)
    grid.post({"action": "close", "receipt": grid.receipt})
    (closing,) = paper_exposure(home)["pools"]
    assert D(closing["reserved"]) == 0
    assert D(closing["available"]) == 360


def test_grid_cost_excludes_fees_and_pnl_subtracts_them_once(home, monkeypatch):
    grid = Session(home, monkeypatch, tape={**recording(), "fee_bps": 25})
    grid.start()
    result = grid.tick(3)["result"]
    (execution,) = result["fills"]
    (pool,) = paper_exposure(home)["pools"]
    assert D(pool["open_cost"]) == D(execution["qty"]) * D(execution["price"])
    assert D(pool["realized_after_fees"]) == -D(execution["fee"])
    assert D(pool["valuation"]["net_after_fees"]) == D(pool["cash"]) + D(execution["qty"]) * 11 - 400
    order = result["levels"][1]["resting"]
    assert D(pool["reserved"]) == D(order["qty"]) * D(order["price"]) * D("1.0025")


def test_partial_sale_retains_basis_for_only_the_unsold_level(home, monkeypatch):
    from tests.test_grid_replay import pack

    tape = recording()
    tape["fee_bps"] = 25
    for bar in tape["frames"]:
        bar["book"] = {"observed_at_ms": bar["ts_ms"] + 3600000, "bids": [], "asks": []}
    tape["frames"][3]["book"]["asks"] = [["9", "3"]]
    tape["frames"][4]["book"]["bids"] = [["14", "1"]]
    grid = Session(home, monkeypatch, pack("depth_constrained"), tape)
    grid.start()
    grid.tick(3)
    result = grid.tick(4)["result"]
    assert [(fill["side"], D(fill["qty"])) for fill in result["fills"]] == [("buy", 3), ("sell", 1)]
    (pool,) = paper_exposure(home)["pools"]
    assert D(pool["open_cost"]) == 18
    assert D(pool["valuation"]["net_after_fees"]) == D(pool["cash"]) + 22 - 400


def test_paid_funding_can_exceed_posted_cash_while_the_mark_still_covers_maintenance(home, monkeypatch):
    from tests.test_margin_replay import pack, tape

    market = tape()
    market["rates"][4]["rate"] = "-0.6"
    market["marks"][4].update(open="60", high="60", low="60", close="60")
    account = Session(home, monkeypatch, pack(), market)
    account.start()
    account.tick(3)
    account.tick(4)
    (pool,) = paper_exposure(home)["pools"]
    assert D(pool["open_cost"]) == -220
    assert D(pool["valuation"]["open_value"]) == 580
    assert D(pool["valuation"]["net_after_fees"]) == 80


def test_loss_freeze_does_not_strand_a_restarted_account(home, monkeypatch):
    from tests.test_basket import basket
    from tests.test_basket import recording as basket_recording
    from tests.test_forward_maker import Maker
    from tests.test_margin_replay import pack as margin
    from tests.test_margin_replay import tape as margin_tape
    from tests.test_ns06_jobs import _auth_headers, _bootstrap_session, _build_app

    for kind in ("basket", "grid", "margin", "maker"):
        unit = "USDT" if kind == "margin" else "USD"
        root = home / kind
        root.mkdir()
        if kind == "maker":
            run = Maker(root, monkeypatch)
            run.observe(1)
            run.post("start")
        else:
            config = {"grid": (), "margin": (margin(), margin_tape()), "basket": (basket(), basket_recording())}
            run = Session(root, monkeypatch, *config[kind])
            run.start()
            if kind == "grid":
                run.tape["frames"][3]["close"] = "9"
            elif kind == "margin":
                run.tape["marks"][3].update(high="101", close="101")
        live_gate.check_paper_loss(root, update={"revision": 0, "limits": {unit: "0.01"}, "max_age_seconds": 7200})
        assert not live_gate.freeze_state(root).engaged
        if kind == "maker":
            run.observe(2)
            run.post("advance")
        else:
            run.tick(3)
        assert live_gate.freeze_state(root).engaged, kind
        assert paper_exposure(root)["pools"][0]["positions"]
        prior = run.receipt
        run.app = _build_app(root)
        run.auth = _auth_headers(*_bootstrap_session(run.app))
        if kind == "maker":
            assert run.post("read")["receipt"] == prior
            run.post("close")
            run.observe(3)
            assert run.post("advance")["status"] == "closed"
        else:
            assert run.post({"action": "read"})["receipt"] == prior
            run.post({"action": "close", "receipt": prior})
            assert run.tick(4)["status"] == "closed"
        assert not paper_exposure(root)["pools"][0]["positions"]
        assert live_gate.freeze_state(root).engaged
