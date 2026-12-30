"""A live grant controls only its market, even across a restart during an exit."""

import json
from dataclasses import replace

import pytest

from krellbot import cli, config, journal, run
from krellbot.api import app as workstation
from krellbot.application import live_gate
from tests import test_live_authorization_api as api
from tests import test_live_exit_residual_stays_owned as fills
from tests import test_live_kill_switch_keeps_exits_and_stops as scheduler

pytestmark = pytest.mark.usefixtures("live_capable_release")
NOW = 1_700_000_000
OTHER = "ADAUSD"
ROUTE = "/api/v1/operations/live-authorization"


def _overlap(live):
    """Keep the short-lived Kraken market first, with a version waiting to apply."""
    fills._arm(live.home, venue=live.venue, pair=live.pair)
    fills._seed_owned(live.home, venue=live.venue, pair=live.pair, qty=live.qty)
    state = config.load_config(live.home)
    [running] = state.armed
    path = live.home / "other.json"
    pack = json.loads((live.home / f"{fills.PACK}.json").read_text())
    pack.update(id="other", markets=[{"venue": "kraken", "pair": OTHER}])
    path.write_text(json.dumps(pack))
    state.armed.insert(
        0, replace(running, venue="kraken", pair=OTHER, pack_id="other", pack_path=str(path), pending_version="2.0.0")
    )
    config.save_config(live.home, state)


def _grant(home, venue, pair, until):
    assert live_gate.grant_authorization(
        home, venue=venue, pair=pair, confirmation="LIVE", now=NOW, expires_at=until
    ).ok


def _exit_and_protect(live, *, other_held):
    # Each tick reopens the venue adapter from the same fake exchange after
    # a restart. The acknowledgement alone must never count as a fill.
    sold = live.qty * 2 / 5
    live.exchange.exit_executes = sold
    for closes in [("10",), ("10", "9"), ("10", "9", "8")]:
        rc = fills._tick(live, fills._bars(*closes))
        assert rc == (1 if other_held and live.venue == "kraken" else 0)
    assert live.exits() == [(fills._exit_coid(live), live.qty)]
    assert live.stops() == [(fills._stop_coid(live, fills.EXIT_BAR + fills.H), live.qty - sold)]
    assert live.buys() == []
    assert fills._journaled_exits(live.home, fills._exit_coid(live)) == [sold]
    assert fills._owned(live) == live.qty - sold
    assert live.base_balance() == fills.EXTERNAL + live.qty - sold
    assert fills._unresolved(live.home) == {}
    if other_held:
        assert config.find_armed(config.load_config(live.home), "kraken", OTHER).pending_version == "2.0.0"
        if live.venue == "kraken":
            denied = [r["detail"] for r in journal.read_records_lenient(live.home) if r.get("pack") == "other"]
            assert [d["code"] for d in denied] == [live_gate.CODE_LIVE_NOT_AUTHORIZED] * 3


def test_an_ungranted_first_arm_never_costs_its_neighbour_an_exit_or_stop(home, monkeypatch):
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    monkeypatch.setattr(live_gate, "_resolve_now", lambda now: NOW if now is None else now)
    live = fills._KrakenLive(home)
    _overlap(live)
    _grant(home, live.venue, live.pair, NOW + 3600)
    _exit_and_protect(live, other_held=True)


@pytest.mark.parametrize("adapter", [fills._KrakenLive, fills._CoinbaseLive])
@pytest.mark.parametrize("change", ["grant", "expire", "revoke"])
def test_other_grant_changes_leave_the_exit_and_stop_intact(home, monkeypatch, adapter, change):
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    live = adapter(home)
    _overlap(live)
    monkeypatch.setattr(workstation, "_now_seconds", lambda: NOW)
    app = api._build_app(home)
    headers = api._bootstrap(app)
    markets = {(live.venue, live.pair): NOW + 3600, ("kraken", OTHER): NOW + 300}
    for (venue, pair), expiry in markets.items():
        body = {"venue": venue, "pair": pair, "expires_at": expiry, "confirmation": "LIVE"}
        status, _, raw, _ = api._post_json(app, ROUTE, body, headers)
        assert status == 200 and json.loads(raw)["ok"]

    # A new workstation must recover both exact expiries without process state.
    restarted = api._build_app(home)
    session = api._bootstrap(restarted)
    status, _, raw, _ = api._get(restarted, ROUTE, session)
    assert status == 200
    expiries = json.loads(raw)["authorization"]["expiries"]
    assert {(g["venue"], g["pair"]): g["expires_at"] for g in expiries} == markets
    if change == "revoke":
        assert live_gate.revoke_authorization(home, venue="kraken", pair=OTHER, now=NOW + 1).ok
    tick_at = NOW + (300 if change == "expire" else 2)
    monkeypatch.setattr(live_gate, "_resolve_now", lambda now: tick_at if now is None else now)
    if live.venue != "kraken" and change != "grant":
        refused = scheduler._Venue()
        assert (
            run.tick(
                home=home, venue="kraken", venue_obj=refused, reader=lambda *_: pytest.fail("ungranted market read")
            )
            == 1
        )
        assert refused.calls == []
        assert journal.read_records_lenient(home)[-1]["detail"]["code"] == live_gate.CODE_LIVE_NOT_AUTHORIZED
    _exit_and_protect(live, other_held=change != "grant")


def test_ungranted_market_does_not_make_a_mixed_venue_safe(home, monkeypatch):
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    live = fills._KrakenLive(home)
    _overlap(live)
    # Model a legacy mixed-mode home directly. The normal save path refuses it.
    raw = json.loads((home / "config.json").read_text())
    raw["armed"][-1]["mode"] = "paper"
    (home / "config.json").write_text(json.dumps(raw))
    venue = scheduler._Venue()
    venue.mode = "paper"
    assert run.tick(home=home, venue=live.venue, venue_obj=venue, reader=lambda *_: pytest.fail("market read")) == 1
    assert venue.calls == []


@pytest.mark.parametrize("offline", [False, True])
def test_scheduled_grant_does_not_depend_on_arm_order(home, monkeypatch, fresh_keyring, live_capable_release, offline):
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", "1")
    monkeypatch.setattr(live_gate, "_resolve_now", lambda now: NOW if now is None else now)
    live = fills._KrakenLive(home)
    _overlap(live)
    _grant(home, live.venue, live.pair, NOW + 3600)
    scheduler._store_kraken_key(fresh_keyring)
    monkeypatch.setattr("krellbot.venues.kraken.time.sleep", lambda _seconds: None)
    transport = scheduler._kraken_account()
    rc = cli.cmd_tick(
        scheduler._cmd_tick_args(home, offline=offline, closes=scheduler.EXIT),
        fetch=lambda *_: scheduler._bars(scheduler.EXIT),
        transport=transport,
    )
    assert rc == 1
    adds = [c.form for c in transport.calls if c.url.endswith("/AddOrder")]
    assert [(f["type"], f["ordertype"], f["volume"], f["pair"]) for f in adds] == [
        ("sell", "market", "5.00000", "SUIUSD")
    ]
