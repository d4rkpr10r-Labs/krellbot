"""Only confirmed strategy holdings contribute to local cost and realized totals."""

from decimal import Decimal, localcontext

from krellbot.application.paper_portfolio import project_paper_portfolio
from krellbot.pack.event_contract import pack_from_run
from tests import test_prediction_market_workflow as prediction
from tests.test_markets_read_api import HOST, call, session
from tests.test_ns06_api import _build_app
from tests.test_portfolio_asset_exposure import _arm, _armed, _fill, _journal, _tick, _tree, _two_venues, _wallet

# Register only in this module. The crypto tests also expose a workstation
# fixture through their plugin, with a different return type.
portfolio_workstation = prediction.workstation

PATH = "/api/v1/portfolio/positions"


def test_only_local_authenticated_reads_and_no_synthetic_balances(home):
    app = _build_app(home)
    headers = session(app)
    before = _tree(home)
    assert call(app, PATH, [HOST])[0] == 403
    assert call(app, PATH, [HOST, ("Origin", "https://example.org"), *headers[2:]])[0] == 403
    code, response_headers, body = call(app, PATH, headers)
    assert code == 200 and body == {"mode": "paper", "totals": [], "positions": [], "incomplete": []}
    assert any(k.lower() == "cache-control" and v == "no-store" for k, v in response_headers.items())
    assert _tree(home) == before


def test_combines_stopped_and_paused_positions_by_currency_without_funding_or_external_inventory(
    home, portfolio_workstation
):
    app, headers, venues = portfolio_workstation
    arm = _armed("strategy", "kraken", "SUIUSD", "1000")
    arm.entries_paused = True
    _arm(home, arm)
    _wallet(
        home,
        "kraken",
        {"SUI": "13", "USD": "973.976"},
        [_fill("mine", "SUIUSD", "buy", "3", "2", "0.024", 1), _fill("outside", "SUIUSD", "buy", "10", "2", "0", 2)],
    )
    _journal(home, _tick(1, venue="kraken", pack="strategy", pair="SUIUSD", entry_qty="3", entry_coid="mine"))
    for provider in ("kalshi", "polymarket"):
        run = prediction.config(provider)
        prediction.command(app, headers, "arm", **run)
        order = prediction.command(app, headers, "tick", run_id=run["run_id"], request_id="open")
        assert order["last_decision"]["status"] == "filled"
        prediction.command(app, headers, "stop", run_id=run["run_id"])

    requests = len(venues.calls)
    before = _tree(home)
    with localcontext() as ctx:
        ctx.prec = 2
        body = project_paper_portfolio(home)
    assert call(app, PATH, headers)[2] == body
    assert len(venues.calls) == requests
    assert _tree(home) == before
    assert body["incomplete"] == []
    assert [(r["venue"], r["state"], r["unit"], Decimal(r["quantity"])) for r in body["positions"]] == [
        ("kraken", "paused", "SUI", Decimal(3)),
        ("kalshi", "stopped", "YES", Decimal(5)),
        ("polymarket", "stopped", "NO", Decimal(5)),
    ]
    assert body["totals"] == [
        {"quote": "USD", "cost_basis": "8.5", "fees": "0.1115", "realized_pnl": "0"},
        {"quote": "pUSD", "cost_basis": "2", "fees": "0.06", "realized_pnl": "0"},
    ]
    venues.kalshi.update(status="finalized", result="yes", settlement_value_dollars="1.0000")
    prediction.command(app, headers, "tick", run_id="weather-kalshi", request_id="settle")
    after = call(app, PATH, headers)[2]
    assert after["positions"][1]["status"] == "settled"
    assert after["totals"][0] == {"quote": "USD", "cost_basis": "6", "fees": "0.1115", "realized_pnl": "2.5"}


def test_uncertain_crypto_inventory_is_flagged_and_excluded_but_confirmed_holdings_remain(home):
    _two_venues(home)
    result = project_paper_portfolio(home)
    assert result["incomplete"] == ["kraken"]
    assert [row["run_id"] for row in result["positions"] if not row["confirmed"]] == ["ada-b"]
    # The unlinked sale can't be attributed and the outside 10 SUI never count.
    assert result["totals"] == [{"quote": "USD", "cost_basis": "1120", "fees": "13.2", "realized_pnl": "20"}]


def test_unreadable_wallet_and_database_never_look_like_no_positions_or_disclose_paths(home):
    _two_venues(home)
    (home / "run" / "paper-kraken.json").write_text("{", encoding="utf-8")
    (home / "run" / "prediction-runs.enabled").touch()
    (home / "ops.sqlite").write_bytes(b"unreadable")
    result = project_paper_portfolio(home)
    assert "kraken" in result["incomplete"] and "prediction_markets" in result["incomplete"]
    assert str(home) not in str(result)


def test_sell_releases_exposure_but_keeps_realized_amount_and_both_fees(portfolio_workstation):
    app, headers, venues = portfolio_workstation
    pack = pack_from_run(prediction.config("polymarket"))
    pack["risk"]["take_profit"] = "0.65"
    prediction.command(app, headers, "arm", pack=pack)
    prediction.command(app, headers, "tick", run_id=pack["id"], request_id="buy")
    venues.poly.no.update(bids=[{"price": "0.70", "size": "10"}], asks=[{"price": "0.75", "size": "10"}])
    prediction.command(app, headers, "tick", run_id=pack["id"], request_id="exit")
    body = call(app, PATH, headers)[2]
    (position,) = body["positions"]
    assert (position["status"], position["state"], position["quantity"]) == ("closed", "exited", "0")
    assert body["totals"] == [{"quote": "pUSD", "cost_basis": "0", "realized_pnl": "1.5", "fees": "0.1125"}]


def test_missing_prediction_database_after_arm_is_incomplete(home):
    (home / "run").mkdir()
    (home / "run" / "prediction-runs.enabled").touch()
    assert project_paper_portfolio(home)["incomplete"] == ["prediction_markets"]
    assert not (home / "ops.sqlite").exists()
