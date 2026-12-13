"""Paper cash and risk stay in their original wallets and settlement units."""

import json
from decimal import Decimal, localcontext

import pytest

from tests import test_portfolio_asset_exposure as spot
from tests import test_prediction_market_workflow as events
from tests.test_markets_read_api import HOST, call

workstation = events.workstation
PATH = "/api/v1/paper/exposure"


def report(app, headers):
    status, _, body = call(app, PATH, headers)
    assert status == 200
    assert set(body) == {"schema_version", "mode", "sources", "pools"}
    assert body["mode"] == "paper"
    return body


def fill(app, headers, provider, run_id):
    setup = events.config(provider, run_id=run_id, source="private estimate")
    events.command(app, headers, "arm", **setup)
    return events.command(app, headers, "tick", run_id=run_id, request_id="first")


def test_multiple_quotes_and_independent_allocations_never_become_a_total(workstation, tmp_path):
    app, headers, _ = workstation
    spot._usd_and_usdt(tmp_path)
    fill(app, headers, "kalshi", "weather")
    fill(app, headers, "polymarket", "storm")
    events.command(app, headers, "arm", **events.config("kalshi", run_id="second", capital="19"))
    events.command(app, headers, "stop", run_id="weather")
    before = spot._tree(tmp_path)
    assert call(app, PATH, [HOST])[0] == 403
    with localcontext() as ctx:
        ctx.prec = 3
        body = report(app, headers)
    assert spot._tree(tmp_path) == before
    assert "private estimate" not in json.dumps(body) and str(tmp_path) not in json.dumps(body)
    assert body["sources"] == {"spot": "available", "events": "available"}
    pools = {(pool["pool_id"], pool["currency"]): pool for pool in body["pools"]}
    assert len(body["pools"]) == len(pools) == 5
    assert {key: (Decimal(row["cash"]), Decimal(row["open_cost"])) for key, row in pools.items()} == {
        ("spot:coinbase", "USD"): (Decimal(600), Decimal(400)),
        ("spot:coinbase", "USDT"): (Decimal(397), Decimal(603)),
        ("event:kalshi:weather", "USD"): (Decimal("7.4125"), Decimal("2.5")),
        ("event:kalshi:second", "USD"): (Decimal(19), Decimal(0)),
        ("event:polymarket:storm", "pUSD"): (Decimal("7.94"), Decimal(2)),
    }
    held = pools["event:kalshi:weather", "USD"]
    assert held["positions"][0]["side"] == "yes"
    assert held["positions"][0]["quantity"] == "5"
    assert held["available"] == held["cash"] and held["reserved"] == "0"
    assert pools["event:polymarket:storm", "pUSD"]["positions"][0]["side"] == "no"
    assert pools["spot:coinbase", "USDT"]["status"] == "mismatch"
    assert pools["spot:coinbase", "USD"]["status"] == "matches"


def test_shared_spot_wallet_counted_once_and_partial_risk_stays_unknown(workstation, tmp_path):
    app, headers, _ = workstation
    spot._two_venues(tmp_path)
    pools = report(app, headers)["pools"]
    assert len(pools) == 2
    by_venue = {row["venue"]: row for row in pools}
    kraken = by_venue["kraken"]
    assert kraken["cash"] == "866.956" and kraken["currency"] == "USD"
    assert kraken["open_cost"] is None
    assert kraken["status"] == "mismatch"
    assert by_venue["coinbase"]["open_cost"] == "1000"
    assert all("mark" not in row for row in kraken["positions"])


@pytest.mark.parametrize("provider", ["kalshi", "polymarket"])
def test_settlement_removes_open_risk_from_its_pool_only(workstation, provider):
    app, headers, venues = workstation
    fill(app, headers, provider, "before")
    if provider == "kalshi":
        venues.kalshi.update(status="finalized", result="yes", settlement_value_dollars="1.0000")
    else:
        venues.poly.row.update(closed=True, outcomePrices='["1","0"]', umaResolutionStatus="resolved")
    events.command(app, headers, "tick", run_id="before", request_id="last")
    (pool,) = report(app, headers)["pools"]
    assert pool["open_cost"] == "0" and pool["positions"] == []
    assert Decimal(pool["cash"]) > 10


def test_unavailable_domain_is_never_zero_and_does_not_hide_other_domain(workstation, tmp_path):
    app, headers, _ = workstation
    assert report(app, headers)["pools"] == []
    fill(app, headers, "kalshi", "valid")
    (tmp_path / "config.json").write_bytes(b"broken")
    result = report(app, headers)
    assert result["sources"] == {"events": "available", "spot": "unavailable"}
    assert result["pools"][0]["pool_id"] == "event:kalshi:valid"
    (tmp_path / "ops.sqlite").unlink()
    assert report(app, headers)["sources"]["events"] == "unavailable"


@pytest.mark.parametrize("damage", ["lost_run", "market_changed"])
def test_orphaned_allocations_cannot_be_reported_as_empty(workstation, tmp_path, damage):
    import sqlite3
    from contextlib import closing

    from krellbot.execution.event_contracts import KIND

    app, headers, _ = workstation
    fill(app, headers, "kalshi", "weather")
    with closing(sqlite3.connect(tmp_path / "ops.sqlite")) as db, db:
        if damage == "lost_run":
            db.execute("DELETE FROM prediction_runs")
        else:
            rows = db.execute("SELECT id,payload FROM ledger WHERE kind=?", (KIND,)).fetchall()
            for number, raw in rows:
                payload = json.loads(raw)
                if "position" in payload:
                    payload["position"]["market"] = "UNRELATED"
                    db.execute("UPDATE ledger SET payload=? WHERE id=?", (json.dumps(payload), number))
    assert report(app, headers)["sources"]["events"] == "unavailable"
