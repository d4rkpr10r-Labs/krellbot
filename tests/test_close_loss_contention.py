"""Operator paper exits observe the same loss policy even when they are the last action."""

import json
from decimal import Decimal

import pytest

from krellbot.application import exposure, global_loss, live_gate
from tests import test_expanded_scheduled as public

workstation = public.workstation
pytestmark = pytest.mark.usefixtures("fresh_keyring")


def test_settled_sale_reports_pending_until_next_entry_checks_breached_fee(home, workstation, monkeypatch):
    venue = "hollaex"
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
    generation = live_gate.freeze_state(home).generation
    with live_gate.home_file_lock(home, live_gate._ENTRY_LOCK) as held:
        assert held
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
    assert result["code"] == "position_closed" and result["effect"] == "changed"
    assert result["correlation_id"] == "fee-trigger-close"
    wallet = json.loads((home / "run" / f"paper-{venue}.json").read_bytes())
    buy, sale = wallet["recent_fills"]
    assert sale["side"] == "sell" and not wallet["open_orders"]
    assert Decimal(sale["qty"]) == Decimal(buy["managed_qty"])
    assert Decimal(result["sold_qty"]) == Decimal(sale["qty"])
    usage = global_loss.report(home)["usage"][unit]
    assert usage["state"] == "breach" and Decimal(usage["loss"]) >= Decimal(limit)
    assert not live_gate.freeze_state(home).engaged
    with live_gate.entry_decision(home, generation) as allowed:
        assert not allowed
    assert live_gate.freeze_state(home).engaged
    assert live_gate.kill_state(home).reason == "paper_loss_breach"
    assert "loss check pending" in result["message"].lower()
