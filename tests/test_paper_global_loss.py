"""One persisted paper freeze covers a loss in any settlement unit."""

import json
from decimal import Decimal as D

import pytest

from krellbot.application import live_gate
from tests import test_portfolio_asset_exposure as spot
from tests import test_prediction_market_workflow as pm
from tests.test_markets_read_api import HOST, PAPER, call

workstation = pm.workstation
PATH = "/api/v1/paper/global-loss"


def policy(app, headers, limits, revision=0, age=120, status=200):
    body = {"revision": revision, "limits": limits, "max_age_seconds": age}
    code, _, result = call(app, PATH, headers, "PUT", json.dumps(body).encode())
    assert code == status, result
    return result


def holding(home):
    spot._arm(home, spot._armed("eth", "coinbase", "ETH-USD", "1000"))
    spot._wallet(
        home, "coinbase", {"USD": "900", "ETH": "1"}, [spot._fill("mine", "ETH-USD", "buy", "1", "100", "0", 1)]
    )
    spot._journal(home, spot._tick(1, venue="coinbase", pack="eth", pair="ETH-USD", entry_qty="1", entry_coid="mine"))


def mark(home, ms, price):
    from krellbot.application.global_loss import record_mark

    record_mark(home, "coinbase", "ETH-USD", "spot", D(price), ms)


def test_spot_and_kalshi_loss_together_freeze_all_domains_once(workstation, tmp_path):
    app, headers, venues = workstation
    holding(tmp_path)
    mark(tmp_path, venues.ms, "99")
    result = policy(app, headers, {"USD": "1.50", "pUSD": "0.01"})
    assert D(result["usage"]["USD"]["loss"]) == 1
    assert not result["frozen"]
    pm.command(app, headers, "arm", **pm.config("kalshi"))
    filled = pm.command(app, headers, "tick", run_id="weather-kalshi", request_id="first")
    assert filled["last_decision"]["status"] == "filled"
    freeze = live_gate.freeze_state(tmp_path)
    assert freeze.engaged
    report = call(app, PATH, headers)[2]
    assert D(report["usage"]["USD"]["loss"]) == D("1.5875")
    assert report["usage"]["USD"]["state"] == "breach"
    assert report["usage"]["pUSD"]["state"] == "clear"
    denied = call(app, PAPER + "arm", headers, "POST", json.dumps(pm.config("polymarket")).encode())
    assert denied[0] == 409
    venues.kalshi.update(status="finalized", result="yes", settlement_value_dollars="1.0000")
    paid = pm.command(app, headers, "tick", run_id="weather-kalshi", request_id="settle")
    assert paid["last_decision"]["status"] == "settled"
    assert live_gate.freeze_state(tmp_path) == freeze


def test_stale_or_missing_observations_cannot_use_a_paper_fill(workstation, tmp_path):
    app, headers, venues = workstation
    holding(tmp_path)
    result = policy(app, headers, {"USD": "10"})
    assert result["frozen"] and result["usage"]["USD"] == {"state": "unknown", "loss": None}
    mark(tmp_path, venues.ms, "99")
    live_gate.release_kill(tmp_path)
    venues.ms += 121000
    state = live_gate.freeze_state(tmp_path)
    assert call(app, PATH, headers)[2]["usage"]["USD"] == {"state": "stale", "loss": None}
    assert not state.engaged
    with pytest.raises(live_gate.EntryFrozen), live_gate.entry_commit(tmp_path, state.generation):
        pytest.fail("a stale mark permitted a new entry")
    assert live_gate.freeze_state(tmp_path).engaged
    mark(tmp_path, venues.ms, "98")
    mark(tmp_path, venues.ms - 1000, "102")
    assert D(call(app, PATH, headers)[2]["usage"]["USD"]["loss"]) == D(2)
    assert live_gate.freeze_state(tmp_path).engaged


def test_poly_no_bid_independent_of_dollars_and_other_runs(workstation, tmp_path):
    app, headers, venues = workstation
    policy(app, headers, {"USD": "0.01", "pUSD": "10"})
    pm.command(app, headers, "arm", **pm.config("polymarket"))
    filled = pm.command(app, headers, "tick", run_id="weather-polymarket", request_id="first")
    assert filled["last_decision"]["status"] == "filled"
    report = call(app, PATH, headers)[2]
    assert not report["frozen"] and D(report["usage"]["USD"]["loss"]) == 0
    venues.poly.no["bids"] = [{"price": "0.10", "size": "100"}]
    held = pm.command(app, headers, "tick", run_id="weather-polymarket", request_id="reprice")
    assert held["last_decision"]["status"] == "holding"
    assert D(call(app, PATH, headers)[2]["usage"]["pUSD"]["loss"]) == D("1.56")
    result = policy(app, headers, {"pUSD": "1.56"}, report["revision"])
    assert result["frozen"] and result["usage"]["pUSD"]["state"] == "breach"


def test_authenticated_limits_are_opt_in_and_revision_checked(workstation, tmp_path):
    app, headers, _ = workstation
    assert call(app, PATH, [HOST])[0] == 403
    policy(app, headers, {}, status=200)
    policy(app, headers[:-1], {}, status=403)
    for invalid in ({"USD": "0"}, {"USD": 2}, {"USD": "-1"}, {"USD": "1e9"}, {"USD": "NaN"}, {"usd": "10"}):
        policy(app, headers, invalid, status=400)
    policy(app, headers, {}, age=True, status=400)
    policy(app, headers, {}, revision=0, status=409)
    assert not live_gate.freeze_state(tmp_path).engaged


@pytest.mark.usefixtures("home")
def test_real_tick_opens_then_freezes_on_fee_loss_even_without_another_entry(
    workstation, tmp_path, monkeypatch, fresh_keyring
):
    from tests import test_entry_size_preview_matches_tick_sizing as f

    app, headers, venues = workstation
    venues.ms = f.NOW_S * 1000
    policy(app, headers, {"USD": "0.50"})
    f._sol_like_rules(tmp_path, "kraken", "SUIUSD")
    f._arm(tmp_path, "kraken", "SUIUSD", balance="1000", cap="50")
    csv = f._cache(tmp_path, "kraken", "SUIUSD", "9", "10")
    f._real_tick(tmp_path, "kraken", csv, monkeypatch)
    report = call(app, PATH, headers)[2]
    assert len(f._wallet(tmp_path, "kraken")["recent_fills"]) == 1, report
    assert report["frozen"] and report["usage"]["USD"]["state"] == "breach"
    assert D(report["usage"]["USD"]["loss"]) >= D("0.50")
    venues.ms += 3600000
    csv = f._cache(tmp_path, "kraken", "SUIUSD", "9", "10", "8")
    f._real_tick(tmp_path, "kraken", csv, monkeypatch, now=f.NOW_S + 3600)
    assert f._wallet(tmp_path, "kraken")["recent_fills"][-1]["side"] == "sell"


def test_new_breach_after_reservation_cancels_entry_and_releases_cash(workstation, tmp_path, monkeypatch):
    from krellbot.storage.outbox import Outbox

    app, headers, venues = workstation
    holding(tmp_path)
    mark(tmp_path, venues.ms, "100")
    policy(app, headers, {"USD": "2"})
    pm.command(app, headers, "arm", **pm.config("kalshi"))
    dispatch = Outbox.dispatch

    def after_reservation(self, *args, **kwargs):
        mark(tmp_path, venues.ms, "97")
        return dispatch(self, *args, **kwargs)

    monkeypatch.setattr(Outbox, "dispatch", after_reservation)
    result = pm.command(app, headers, "tick", run_id="weather-kalshi", request_id="first")
    assert result["last_decision"]["reason"] == "kill_switch_engaged"
    assert result["account"]["positions"] == []
    assert D(result["account"]["available"]) == 10
    assert live_gate.freeze_state(tmp_path).engaged


def test_damaged_policy_never_opens_a_gate_or_discloses_local_data(workstation, tmp_path):
    app, headers, _ = workstation
    policy(app, headers, {"USD": "1"})
    (tmp_path / "run" / "paper-loss-v1.json").write_text('{"bad": "personal note"}')
    code, _, report = call(app, PATH, headers)
    assert code == 503 and "personal note" not in json.dumps(report)
    state = live_gate.freeze_state(tmp_path)
    with live_gate.entry_decision(tmp_path, state.generation) as allowed:
        assert not allowed
    assert live_gate.freeze_state(tmp_path).engaged


def test_off_grid_best_bid_is_not_a_fresh_mark(workstation, monkeypatch):
    app, headers, venues = workstation
    policy(app, headers, {"USD": "8"})
    pm.command(app, headers, "arm", **pm.config("kalshi"))
    assert (
        pm.command(app, headers, "tick", run_id="weather-kalshi", request_id="priced")["last_decision"]["status"]
        == "filled"
    )
    get = venues.get_json

    def malformed(url):
        response = get(url)
        if "/orderbook" in url:
            response["orderbook_fp"]["yes_dollars"].append(["0.4990", "10.00"])
        return response

    monkeypatch.setattr(venues, "get_json", malformed)
    pm.command(app, headers, "tick", run_id="weather-kalshi", request_id="offgrid")
    status = call(app, PATH, headers)[2]
    assert status["usage"]["USD"] == {"state": "unknown", "loss": None}
    assert status["frozen"]
