"""Offline arm, restart, sizing and daily-loss checks for both supported venues."""

from decimal import Decimal

import pytest
from fakes.live_grant import write_grant

from krellbot import config
from krellbot.run import daily_loss
from tests import test_web_live_arm_accepts_each_qualified_live_venue as web
from tests.test_daily_loss_limit_holds_entries import LIVE, T0, _arm, _bar_record, _live_state, _live_tick


def _submit(home, monkeypatch, keyring, venue, transport, confirmation="LIVE"):
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    write_grant(home, venue=venue.name, pair=venue.pair)
    web._store_key(keyring, venue)
    pack = web._write_pack(home, venue, max_account_pct=25, markets=(web._other(venue), venue))
    app = web._workstation(home, transport)
    result = web._arm(app, web._session(app), venue=venue.name, pack=pack, confirmation=confirmation)
    assert venue.order_requests(transport) == []
    return result


def _funded(venue):
    transport = venue.transport("trade_only")
    if venue == web.KRAKEN:
        transport._responses.append(
            {
                "error": [],
                "result": {
                    "XXBT": {"balance": "900", "hold_trade": "0"},
                    "ZUSD": {"balance": "250.75", "hold_trade": "50.25"},
                },
            }
        )
    else:
        transport._accounts = {
            "accounts": [
                {"currency": "BTC", "available_balance": {"value": "900"}},
                {
                    "currency": "USD",
                    "available_balance": {"currency": "USD", "value": "200.50"},
                    "hold": {"value": "50.25"},
                },
            ]
        }
    return transport


@pytest.mark.parametrize("venue", [web.KRAKEN, web.COINBASE])
def test_confirmed_arm_uses_only_free_quote_after_reload(home, monkeypatch, fresh_keyring, live_capable_release, venue):
    transport = _funded(venue)
    status, body = _submit(home, monkeypatch, fresh_keyring, venue, transport)
    assert status == 200 and body["code"] == "armed"
    assert "200.50" not in str(body)
    assert config.set_daily_loss_limit(home, venue=venue.name, pair=venue.pair, pct=Decimal(2)) == "changed"
    [armed] = config.load_config(home).armed
    assert armed.starting_cash is None and armed.cap == 25
    view = daily_loss.project(home, armed, now=T0)
    assert view["starting_cash"] == "200.5"
    assert view["limit_amount"] == "4.01"
    assert config.set_daily_loss_limit(home, venue=venue.name, pair=venue.pair, pct=None) == "changed"
    assert config.load_config(home).armed[0].daily_loss_basis == Decimal("200.50")


@pytest.mark.parametrize("venue", [web.KRAKEN, web.COINBASE])
def test_failed_confirmation_does_not_read_balance(home, monkeypatch, fresh_keyring, live_capable_release, venue):
    transport = _funded(venue)
    status, _ = _submit(home, monkeypatch, fresh_keyring, venue, transport, confirmation="NO")
    assert status != 200
    assert not any("Balance" in url or "/accounts" in url for url in venue.calls(transport))
    assert not config.load_config(home).armed


@pytest.mark.parametrize("name", LIVE)
@pytest.mark.parametrize("basis", ["1", "50000", "unavailable"])
def test_daily_loss_gate_does_not_reserve_or_size_the_buy(home, monkeypatch, live_capable_release, name, basis):
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    live = LIVE[name](home)
    write_grant(home, venue=name, pair=live.pair)
    armed = _arm(home, venue=name, pair=live.pair, mode="live", starting_cash=None)
    armed.live_loss_basis = basis
    config.save_config(home, config.Config(armed=[armed]))
    if basis != "unavailable":
        assert config.set_daily_loss_limit(home, venue=name, pair=live.pair, pct=Decimal(1)) == "changed"
    assert _live_tick(live, "10", "12", at=T0) == 0
    if basis == "unavailable":
        assert not live.buys()
        assert _bar_record(home, 1)["intent_refused"] == "loss_limit_unavailable"
        return
    assert Decimal(_live_state(live)["day_open"]) == Decimal(basis)
    [order] = live.buys()
    size = order["volume"] if name == "kraken" else order["order_configuration"]["market_market_ioc"]["base_size"]
    funds = Decimal(100 if name == "kraken" else 1000)
    assert funds * Decimal("0.95") < Decimal(size) * 12 <= funds


@pytest.mark.parametrize("venue", [web.KRAKEN, web.COINBASE])
def test_revocation_during_balance_read_cannot_leave_a_live_arm(
    home, monkeypatch, fresh_keyring, live_capable_release, venue
):
    transport = _funded(venue)
    method = "post" if venue == web.KRAKEN else "get"
    original = getattr(transport, method)

    def revoke(url, *args, **kwargs):
        if url.endswith(("/BalanceEx", "/accounts")):
            web._remove_grant(home, monkeypatch, venue)
        return original(url, *args, **kwargs)

    monkeypatch.setattr(transport, method, revoke)
    status, _ = _submit(home, monkeypatch, fresh_keyring, venue, transport)
    assert status == 403
    assert web._armed_state(home) == (None, None)


@pytest.mark.parametrize(
    "venue,problem",
    [
        (web.KRAKEN, "credit_used"),
        (web.KRAKEN, "missing_hold"),
        (web.KRAKEN, "error"),
        (web.KRAKEN, "zero"),
        (web.COINBASE, "partial"),
        (web.COINBASE, "duplicate"),
        (web.COINBASE, "wrong_currency"),
        (web.COINBASE, "overflow"),
        (web.COINBASE, "nan"),
    ],
)
def test_unverified_basis_holds_entries_and_cannot_set_limit(
    home, monkeypatch, fresh_keyring, live_capable_release, venue, problem
):
    transport = _funded(venue)
    if venue == web.KRAKEN:
        reply = transport._responses[0]
        usd = reply["result"]["ZUSD"]
        if problem == "credit_used":
            usd["credit_used"] = "25"
        elif problem == "missing_hold":
            del usd["hold_trade"]
        elif problem == "error":
            reply["error"] = ["unavailable"]
        else:
            usd["balance"] = usd["hold_trade"]
            reply["result"]["USD"] = {"balance": "177", "hold_trade": "0"}
    else:
        accounts = transport._accounts["accounts"]
        if problem == "partial":
            transport._accounts["has_next"] = True
        elif problem == "duplicate":
            accounts.append(accounts[-1])
        elif problem == "wrong_currency":
            accounts[-1]["available_balance"]["currency"] = "BTC"
        else:
            accounts[-1]["available_balance"]["value"] = "1e9999999" if problem == "overflow" else "NaN"
    status, body = _submit(home, monkeypatch, fresh_keyring, venue, transport)
    assert status == 200 and "entries are held" in body["message"]
    assert (
        config.set_daily_loss_limit(home, venue=venue.name, pair=venue.pair, pct=Decimal(1)) == "starting_cash_unknown"
    )
    [armed] = config.load_config(home).armed
    assert armed.starting_cash is None
    assert daily_loss.project(home, armed, now=T0)["code"] == "loss_limit_unavailable"


@pytest.mark.parametrize("name", LIVE)
def test_missing_basis_preserves_exit_and_protects_only_the_residual(home, monkeypatch, live_capable_release, name):
    from tests.test_daily_loss_limit_holds_entries import _coid, _seed_live_buy

    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    live = LIVE[name](home)
    write_grant(home, venue=name, pair=live.pair)
    armed = _arm(home, venue=name, pair=live.pair, mode="live", starting_cash=None)
    armed.live_loss_basis = "unavailable"
    config.save_config(home, config.Config(armed=[armed]))
    _seed_live_buy(live)
    live.exchange.exit_executes = live.qty * 2 / 5
    assert _live_tick(live, "10", "12", "8.5", at=T0) == 0
    assert live.exits() == [(_coid(2, "exit", venue=name, pair=live.pair), live.qty)]
    assert _live_tick(live, "10", "12", "8.5", "8", at=T0 + 3600) == 0
    residual = live.qty - live.exchange.exit_executes
    assert live.stops() == [(_coid(3, "stop", venue=name, pair=live.pair), residual)]
    assert live.base_balance() == 100 + residual
    assert live.buys() == []


@pytest.mark.parametrize("venue", [web.KRAKEN, web.COINBASE])
def test_workstation_sets_a_limit_from_the_persisted_arm_without_repricing(
    home, monkeypatch, fresh_keyring, live_capable_release, venue
):
    from tests.test_daily_loss_limit_holds_entries import _app, _read_limit, _session, _set_limit

    transport = _funded(venue)
    assert _submit(home, monkeypatch, fresh_keyring, venue, transport)[0] == 200
    calls = venue.calls(transport)
    app = _app(home)
    session = _session(app)
    status, response = _set_limit(app, session, {"venue": venue.name, "pair": venue.pair, "pct": "5"})
    assert status == 200 and response["code"] == "daily_loss_limit_set"
    status, view = _read_limit(app, session, venue=venue.name, pair=venue.pair)
    assert status == 200
    assert (view["starting_cash"], view["limit_amount"]) == ("200.5", "10.025")
    assert venue.calls(transport) == calls
