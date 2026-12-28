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
    document = pack("depth_constrained")
    document["execution"]["entries"][0]["limit_price"] = "9"
    grid = Session(home, monkeypatch, document, tape)
    grid.start()
    grid.tick(3)
    result = grid.tick(4)["result"]
    assert [(fill["side"], D(fill["qty"])) for fill in result["fills"]] == [("buy", 3), ("sell", 1)]
    (pool,) = paper_exposure(home)["pools"]
    assert D(pool["open_cost"]) == 18
    assert D(pool["valuation"]["net_after_fees"]) == D(pool["cash"]) + 22 - 400


def test_paid_funding_can_exceed_posted_cash_while_the_mark_still_covers_maintenance(home, monkeypatch):
    from tests.test_forward_margin import Margin, tape

    market = tape()
    market["rates"][4]["rate"] = "-0.6"
    market["marks"][4].update(open="60", high="60", low="60", close="60")
    account = Margin(home, monkeypatch, market)
    account.start()
    account.tick(3)
    account.tick(4)
    (pool,) = paper_exposure(home)["pools"]
    assert D(pool["open_cost"]) == 500
    assert D(pool["collateral_before_mark"]) == -220
    assert D(pool["valuation"]["open_value"]) == 580
    assert D(pool["valuation"]["net_after_fees"]) == 80


def test_loss_freeze_does_not_strand_a_restarted_account(home, monkeypatch):
    from tests.test_forward_basket import Basket
    from tests.test_forward_maker import Desk
    from tests.test_forward_margin import Margin
    from tests.test_ns06_jobs import _auth_headers, _bootstrap_session, _build_app

    for kind in ("basket", "grid", "margin", "maker"):
        unit = "USDT" if kind == "margin" else "USD"
        root = home / kind
        root.mkdir()
        if kind == "maker":
            run = Desk(root, monkeypatch)
            run.record(([("99", "3")], [("101", "2")]))
            run.start()
            run.record(([("99", "1"), ("98", "4")], [("100", "5")]))
            run.advance()
        else:
            fixtures = {"grid": Session, "margin": Margin, "basket": Basket}
            run = fixtures[kind](root, monkeypatch)
            run.start()
            if kind == "grid":
                run.tape["frames"][3]["close"] = "9"
            elif kind == "margin":
                run.tape["marks"][3].update(high="101", close="101")
        live_gate.check_paper_loss(root, update={"revision": 0, "limits": {unit: "0.01"}, "max_age_seconds": 7200})
        assert not live_gate.freeze_state(root).engaged
        if kind == "maker":
            run.record(([("98", "2")], [("99", "1"), ("100", "3")]))
            run.advance()
        else:
            run.tick(3)
        assert live_gate.freeze_state(root).engaged, kind
        assert paper_exposure(root)["pools"][0]["positions"]
        prior = run.receipt
        run.app = _build_app(root)
        run.auth = _auth_headers(*_bootstrap_session(run.app))
        if kind == "maker":
            assert run.post("read")["receipt"] == prior
            run.close()
            run.record(([("99", "1")], [("101", "3")]))
            assert run.advance()["status"] == "closed"
        else:
            assert run.post({"action": "read"})["receipt"] == prior
            run.post({"action": "close", "receipt": prior})
            assert run.tick(4)["status"] == "closed"
        assert not paper_exposure(root)["pools"][0]["positions"]
        assert live_gate.freeze_state(root).engaged


def test_older_margin_receipt_reads_until_a_normal_step_records_carry(home, monkeypatch):
    from krellbot.application import forward
    from tests.test_forward_margin import Margin

    margin = Margin(home, monkeypatch)
    margin.start()
    margin.tick(3)
    head, body = forward._load(home, margin.id)
    pool = head["pool"]
    pool.pop("collateral_before_mark")
    legacy, data = forward._encode(margin.id, body, pool)
    path = forward._path(home, margin.id)
    path.write_bytes(data)

    assert margin.post({"action": "read"})["receipt"] == legacy["receipt"]
    assert path.read_bytes() == data
    assert "collateral_before_mark" not in margin.pool()
    margin.tick(4)
    assert D(margin.pool()["collateral_before_mark"]) == D(502)


def test_a_checked_margin_receipt_refuses_incorrect_unmarked_collateral(home, monkeypatch):
    from krellbot.application import forward
    from tests.test_forward_margin import Margin

    margin = Margin(home, monkeypatch)
    margin.start()
    margin.tick(3)
    head, body = forward._load(home, margin.id)
    head["pool"]["collateral_before_mark"] = "-1"
    _, data = forward._encode(margin.id, body, head["pool"])
    path = forward._path(home, margin.id)
    path.write_bytes(data)

    assert margin.code({"action": "read"}, 409) == "forward_replay_changed"
    assert path.read_bytes() == data
