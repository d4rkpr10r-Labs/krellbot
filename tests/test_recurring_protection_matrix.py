"""Extended paper orders obey the same protection and pause gates as a single buy."""

import json

import pytest

from krellbot.application import live_gate
from krellbot.application.paper import PaperService
from krellbot.venues.paper import PaperVenue
from tests import test_expanded_scheduled as public
from tests import test_recurring_spot_orders as recurring
from tests import test_scaled_spot_orders as scaled
from tests import test_tradingview as alerts

workstation = public.workstation
configured = alerts.configured
pytestmark = pytest.mark.usefixtures("fresh_keyring")


def guarded():
    pack = recurring.plan(every=1, cap="250")
    pack["risk"]["protections"] = {"version": 1, "cooldown": {"lock_bars": 2}}
    return pack


@pytest.mark.parametrize("source", ["signed", "direct"])
def test_stopped_installments_keep_the_cooldown_across_arms(home, monkeypatch, source, request):
    if source == "signed":
        monkeypatch.setattr(alerts, "plan", guarded)
        revision, app, headers = request.getfixturevalue("configured")
        assert (
            alerts._post_json(app, alerts.PATH, alerts.alert(), headers=[*headers, alerts.delivery(revision)])[0] == 200
        )
    else:
        recurring.arm(home, guarded())
    prices = ("10", "10", "8", "10", "10", "10")
    rows = [recurring.step(home, monkeypatch, *prices[:i]) for i in range(1, len(prices) + 1)]
    assert [r["outcome"] for r in rows] == ["filled", "filled", "skipped", "skipped", "skipped", "filled"]
    assert rows[3]["reason"] == rows[4]["reason"] == "cooldown"
    assert rows[3]["allocated"] == rows[4]["allocated"] == "50"


@pytest.mark.parametrize("action", ["pause_entries", "disarm"])
def test_action_between_sizing_and_installment_dispatch_keeps_existing_stop(home, monkeypatch, action):
    recurring.arm(home, recurring.plan(every=1))
    first = recurring.step(home, monkeypatch, "10")
    original = PaperVenue.order_by_coid

    def intercept(venue, coid):
        if coid != first["stop_coid"]:
            assert getattr(PaperService(home), action)(**recurring.MARKET).ok
        return original(venue, coid)

    monkeypatch.setattr(PaperVenue, "order_by_coid", intercept)
    held = recurring.step(home, monkeypatch, "10", "10")
    assert held["outcome"] == "skipped" and held["reason"] == "paused"
    assert held["allocated"] == first["allocated"]
    wallet = recurring.fixture._wallet(home, "kraken")
    assert len(wallet["recent_fills"]) == 1 and wallet["open_orders"][0]["coid"] == first["stop_coid"]


def test_scaled_profit_and_protection_do_not_orphan_a_remaining_order(home, monkeypatch):
    doc = scaled.ladder()
    doc["risk"]["protections"] = guarded()["risk"]["protections"]
    recurring.arm(home, doc)
    for values in (("10",), ("10", "9.8")):
        assert recurring.step(home, monkeypatch, *values)["outcome"] == "filled"
    live_gate.engage_kill(home, reason="test", now=recurring.fixture.NOW_S)
    receipt = recurring.step(home, monkeypatch, "10", "9.8", "10.3", "10.5")
    assert receipt["ladder"]["targets_filled"] == [1]
    state = recurring.fixture._wallet(home, "kraken")
    [remaining] = state["open_orders"]
    assert remaining["coid"] == receipt["stop_coid"]
    recurring.step(home, monkeypatch, "10", "9.8", "10.3", "10.5", "8")
    assert not recurring.fixture._wallet(home, "kraken")["open_orders"]
    assert recurring.fixture._tick_records(home)[-1]["detail"]["protections"]["reason"] == "cooldown"


@pytest.mark.parametrize("venue", public.MARKETS)
@pytest.mark.parametrize("choice", ["managed", "close"])
def test_frozen_public_lots_keep_exit_or_close_once(home, workstation, monkeypatch, venue, choice):
    basic = public.pack

    def protected(name):
        doc = basic(name)
        return {**doc, "risk": {**doc["risk"], "protections": guarded()["risk"]["protections"]}}

    monkeypatch.setattr(public, "pack", protected)
    public.wire(monkeypatch, "1h")
    public.prepare(workstation, venue, "1h")
    assert public.cli.cmd_tick(["--venue", venue]) == 0
    pair = public.MARKETS[venue]
    live_gate.engage_kill(home, reason="test", now=public.NOW // 1000)
    if choice == "managed":
        assert PaperService(home).disarm(venue=venue, pair=pair).ok
        public.wire(monkeypatch, "1h", stop=True)
        assert public.cli.cmd_tick(["--venue", venue]) == 0
    else:
        _, result = workstation(
            "/api/v1/commands",
            {
                "schema_version": "1",
                "command": "positions.close",
                "correlation_id": "test-close",
                "expected_revision": None,
                "payload": {"venue": venue, "pair": pair, "confirmation": pair},
            },
        )
        assert result["ok"], result
    wallet = json.loads((home / "run" / f"paper-{venue}.json").read_bytes())
    buy, sale = wallet["recent_fills"]
    assert sale["side"] == "sell" and not wallet["open_orders"]
    assert public.Decimal(sale["qty"]) == public.Decimal(buy["managed_qty"])
    assert live_gate.freeze_state(home).engaged
