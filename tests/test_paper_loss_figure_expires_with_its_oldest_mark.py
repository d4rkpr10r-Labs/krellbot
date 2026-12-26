"""Each currency's paper loss figure says how long it holds: until the oldest mark it rests on passes the age limit.

All marks, books and fills here are synthetic test data, never market data or market performance.
"""

from decimal import Decimal as D

from krellbot.application import exposure, global_loss, live_gate
from tests import test_prediction_market_workflow as pm
from tests.test_forward_grid import Session
from tests.test_markets_read_api import call
from tests.test_paper_global_loss import PATH, holding, mark, policy

workstation = pm.workstation
UNKNOWN = {"state": "unknown", "loss": None}


def test_a_figure_holds_until_its_mark_passes_the_age_limit_and_one_without_holdings_has_no_deadline(
    workstation, tmp_path
):
    app, headers, venues = workstation
    assert call(app, PATH, headers)[2]["fresh_for_ms"] == {}
    holding(tmp_path)
    mark(tmp_path, venues.ms - 19_999, "97")
    report = policy(app, headers, {"USD": "5", "USDT": "10"}, age=20)
    assert D(report["usage"]["USD"]["loss"]) == 3 and report["usage"]["USDT"] == {"state": "clear", "loss": "0"}
    assert report["fresh_for_ms"] == {"USD": 1, "USDT": None}
    freeze = live_gate.freeze_state(tmp_path)
    venues.ms += 1
    # At the limit the mark still reads fresh, as main reads it everywhere, with no time left.
    status = call(app, PATH, headers)[2]
    assert status["usage"]["USD"]["state"] == "clear" and status["fresh_for_ms"] == {"USD": 0, "USDT": None}
    venues.ms += 1
    status = call(app, PATH, headers)[2]
    assert status["usage"] == {"USD": {"state": "stale", "loss": None}, "USDT": {"state": "clear", "loss": "0"}}
    assert status["fresh_for_ms"] == {"USD": 0, "USDT": None}
    # A read decides nothing: the next check or entry attempt does.
    assert live_gate.freeze_state(tmp_path) == freeze


def test_the_oldest_mark_among_a_currencys_accounts_decides_each_currency_on_its_own(
    workstation, tmp_path, monkeypatch
):
    app, headers, venues = workstation
    for provider in ("kalshi", "polymarket"):
        pm.command(app, headers, "arm", **pm.config(provider))
        bought = pm.command(app, headers, "tick", run_id="weather-" + provider, request_id="buy")
        assert bought["last_decision"]["status"] == "filled"
    holding(tmp_path)
    mark(tmp_path, venues.ms, "100")
    report = policy(app, headers, {"USD": "100", "pUSD": "100"}, age=600)
    pools = exposure.paper_exposure(tmp_path)["pools"]
    left = {pool["venue"]: pool["positions"][0]["valuation"]["fresh_for_ms"] for pool in pools}
    # The Kalshi bid is older than the wallet's closed candle, and both are USD.
    assert set(left) == {"coinbase", "kalshi", "polymarket"} and left["kalshi"] < left["coinbase"]
    assert report["fresh_for_ms"] == {"USD": left["kalshi"], "pUSD": left["polymarket"]}
    assert [report["usage"][unit]["state"] for unit in ("USD", "pUSD")] == ["clear", "clear"]
    reads = []
    read = global_loss.read_mark

    def counted(*args, **kwargs):
        reads.append(args[1:4])
        return read(*args, **kwargs)

    monkeypatch.setattr(global_loss, "read_mark", counted)
    assert global_loss.report(tmp_path)["fresh_for_ms"] == report["fresh_for_ms"]
    # Each held mark is read once, as before: the deadline comes from the pass that values it.
    assert len(reads) == len(set(reads)) == 3
    assert global_loss.refusal(tmp_path) is None


def test_a_forward_accounts_last_bar_can_set_the_deadline_beside_a_wallet(home, monkeypatch):
    account = Session(home, monkeypatch)
    account.start()
    account.tick(3)
    (pool,) = exposure.paper_exposure(home)["pools"]
    assert pool["currency"] == "USD" and pool["positions"]
    account.now += 5000
    holding(home)
    mark(home, account.now, "100")
    live_gate.check_paper_loss(home, update={"revision": 0, "limits": {"USD": "999"}, "max_age_seconds": 20})
    # Its bar closed 5 seconds before the wallet's candle was read.
    report = global_loss.report(home)
    assert report["usage"]["USD"]["state"] == "clear" and report["fresh_for_ms"] == {"USD": 15_000}
    account.now += 15_001
    assert global_loss.report(home)["fresh_for_ms"] == {"USD": 0}


def test_a_figure_that_is_unknown_has_no_time_left(workstation, tmp_path, monkeypatch):
    app, headers, _ = workstation
    holding(tmp_path)
    report = policy(app, headers, {"USD": "10", "pUSD": "10"})
    assert report["usage"] == {"USD": UNKNOWN, "pUSD": {"state": "clear", "loss": "0"}}
    assert report["fresh_for_ms"] == {"USD": 0, "pUSD": None}

    def unreadable(_home):
        raise ValueError("unreadable")

    monkeypatch.setattr(exposure, "_events", unreadable)
    # Without the event accounts, a currency with no holding seen cannot be known to have none.
    status = call(app, PATH, headers)[2]
    assert status["usage"] == {"USD": UNKNOWN, "pUSD": UNKNOWN}
    assert status["fresh_for_ms"] == {"USD": 0, "pUSD": 0}
