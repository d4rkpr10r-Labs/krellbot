"""Operator paper exits observe the same loss policy even when they are the last action."""

import json
from decimal import Decimal

import pytest

from krellbot.application import exposure, global_loss, live_gate
from tests import test_expanded_scheduled as public

workstation = public.workstation
pytestmark = pytest.mark.usefixtures("fresh_keyring")


@pytest.mark.parametrize("venue", public.MARKETS)
def test_exit_fee_breaches_the_loss_limit_before_the_next_tick(home, workstation, monkeypatch, venue):
    public.wire(monkeypatch, "1h")
    public.prepare(workstation, venue, "1h")
    assert public.cli.cmd_tick(["--venue", venue]) == 0
    pair = public.MARKETS[venue]
    unit = pair.split("-")[1]
    [pool] = exposure.paper_exposure(home)["pools"]
    before = -Decimal(pool["valuation"]["net_after_fees"])
    limit = format(before + Decimal("0.01"), "f")
    live_gate.check_paper_loss(home, update={"revision": 0, "limits": {unit: limit}, "max_age_seconds": 300})
    assert not live_gate.freeze_state(home).engaged
    _, result = workstation(
        "/api/v1/commands",
        {
            "schema_version": "1",
            "command": "positions.close",
            "correlation_id": "fee-trigger-close",
            "expected_revision": None,
            "payload": {"venue": venue, "pair": pair, "confirmation": pair},
        },
    )
    assert result["ok"], result
    wallet = json.loads((home / "run" / f"paper-{venue}.json").read_bytes())
    buy, sale = wallet["recent_fills"]
    assert sale["side"] == "sell" and not wallet["open_orders"]
    assert Decimal(sale["qty"]) == Decimal(buy["managed_qty"])
    usage = global_loss.report(home)["usage"][unit]
    assert usage["state"] == "breach" and Decimal(usage["loss"]) >= Decimal(limit)
    assert live_gate.freeze_state(home).engaged
    assert live_gate.kill_state(home).reason == "paper_loss_breach"


def test_typed_close_expires_old_mark_and_prices_remaining_dust_at_new_closed_bar(home, workstation, monkeypatch):
    from krellbot.run import close_position
    from tests import test_hyperliquid_spot_candles as source

    venue, pair = "hollaex", public.MARKETS["hollaex"]
    public.wire(monkeypatch, "1h")
    public.prepare(workstation, venue, "1h")
    assert public.cli.cmd_tick(["--venue", venue]) == 0
    live_gate.check_paper_loss(home, update={"revision": 0, "limits": {"USDT": "100"}, "max_age_seconds": 300})
    later = public.NOW + public.TF_MS["1h"]
    monkeypatch.setattr(public, "NOW", later)
    monkeypatch.setattr(source, "NOW", later)
    public.wire(monkeypatch, "1h")
    assert close_position(home=home, venue=venue, pair=pair, confirmation=pair).ok
    [pool] = exposure.paper_exposure(home)["pools"]
    [dust] = pool["positions"]
    assert Decimal(dust["quantity"]) > 0
    assert dust["valuation"]["source"] == "closed_candle"
    assert dust["valuation"]["observed_ms"] == later
    assert Decimal(dust["valuation"]["price"]) == 92000
    assert global_loss.report(home)["usage"]["USDT"]["state"] == "clear"
    assert not live_gate.freeze_state(home).engaged


@pytest.mark.parametrize("venue", public.MARKETS)
def test_snapshot_stop_crossing_during_close_marks_before_returning_flat(home, workstation, monkeypatch, venue):
    from krellbot.run import close_position

    pair = public.MARKETS[venue]
    unit = pair.split("-")[1]
    public.wire(monkeypatch, "1h")
    public.prepare(workstation, venue, "1h")
    assert public.cli.cmd_tick(["--venue", venue]) == 0
    live_gate.check_paper_loss(home, update={"revision": 0, "limits": {unit: "3"}, "max_age_seconds": 300})
    assert not live_gate.freeze_state(home).engaged
    public.wire(monkeypatch, "1h", stop=True)
    result = close_position(home=home, venue=venue, pair=pair, confirmation=pair)
    assert result.code == "nothing_to_close"
    wallet = json.loads((home / "run" / f"paper-{venue}.json").read_bytes())
    buy, sale = wallet["recent_fills"]
    assert sale["side"] == "sell" and not wallet["open_orders"]
    assert Decimal(sale["qty"]) == Decimal(buy["managed_qty"])
    assert live_gate.freeze_state(home).engaged
    assert global_loss.report(home)["usage"][unit]["state"] == "breach"
    assert live_gate.kill_state(home).reason == "paper_loss_breach"
    [pool] = exposure.paper_exposure(home)["pools"]
    if venue == "hollaex":
        [dust] = pool["positions"]
        assert dust["valuation"]["observed_ms"] == public.NOW + public.TF_MS["1h"]
        assert Decimal(dust["valuation"]["price"]) == 85000
