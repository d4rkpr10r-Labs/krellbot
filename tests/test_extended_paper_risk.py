"""Public spot fees, residual dust and stale marks must be visible to combined loss controls."""

import json
import time
from decimal import Decimal

import pytest

from krellbot.application import exposure, live_gate
from tests import test_expanded_scheduled as public

workstation = public.workstation
pytestmark = pytest.mark.usefixtures("fresh_keyring")


@pytest.mark.parametrize("venue", public.MARKETS)
def test_native_wallet_matches_pool_and_loss_after_public_buy_and_stop(home, workstation, monkeypatch, venue):
    from krellbot.application import global_loss

    public.wire(monkeypatch, "1h")
    public.prepare(workstation, venue, "1h")
    assert public.cli.cmd_tick(["--venue", venue]) == 0
    base, quote = public.MARKETS[venue].split("-")
    for after_stop in [False, True]:
        if after_stop:
            public.wire(monkeypatch, "1h", stop=True)
            assert public.cli.cmd_tick(["--venue", venue]) == 0
        wallet = json.loads((home / "run" / f"paper-{venue}.json").read_bytes())
        [pool] = exposure.paper_exposure(home)["pools"]
        assert pool["currency"] == quote and pool["venue"] == venue and pool["status"] == "matches"
        cash = Decimal(wallet["balances"][quote])
        quantity = Decimal(wallet["balances"][base])
        assert Decimal(pool["cash"]) == cash
        if quantity:
            [position] = pool["positions"]
            assert position["market"] == public.MARKETS[venue]
            assert Decimal(position["quantity"]) == quantity
            assert position["valuation"]["source"] == "closed_candle"
            price = Decimal(position["valuation"]["price"])
        else:
            assert not pool["positions"]
            price = 0
        assert pool["valuation"]["state"] == "fresh"
        net = cash + quantity * price - Decimal(1000)
        assert Decimal(pool["valuation"]["net_after_fees"]) == net < 0
        if not after_stop:
            live_gate.check_paper_loss(home, update={"revision": 0, "limits": {quote: "0.01"}, "max_age_seconds": 300})
            assert live_gate.freeze_state(home).engaged
            assert Decimal(global_loss.report(home)["usage"][quote]["loss"]) == -net
    assert live_gate.freeze_state(home).engaged


@pytest.mark.parametrize("venue", public.MARKETS)
def test_operations_names_the_public_schedule_and_current_arm(home, workstation, monkeypatch, venue):
    from krellbot.application import operations_status

    public.wire(monkeypatch, "1h")
    # A same-second journal cannot disambiguate two arms of the same pack.
    monkeypatch.setattr(time, "time", lambda: public.NOW / 1000 - 1)
    public.prepare(workstation, venue, "1h")
    public.wire(monkeypatch, "1h")
    assert public.cli.cmd_tick(["--venue", venue]) == 0
    report = operations_status.snapshot(
        home, now_ms=public.NOW + 6, scheduler={"installed": True, "enabled": True, "kind": "container"}
    )
    [item] = report["spot"]
    assert not item["file_only"] and item["venue"] == venue and item["market"] == public.MARKETS[venue]
    assert item["health"] == "checked"
    assert item["last_ms"] == public.NOW and item["next_ms"] == report["schedule"]["next_tick_ms"] > public.NOW


@pytest.mark.parametrize("venue", public.MARKETS)
def test_unarmed_wallet_still_counts_and_cannot_reuse_a_stale_quote(home, workstation, monkeypatch, venue):

    from krellbot import config

    public.wire(monkeypatch, "1h")
    public.prepare(workstation, venue, "1h")
    assert public.cli.cmd_tick(["--venue", venue]) == 0
    monkeypatch.setattr(time, "time_ns", lambda: (public.NOW + 300001) * 1000000)
    [pool] = exposure.paper_exposure(home)["pools"]
    assert pool["venue"] == venue and pool["valuation"]["state"] == "stale"
    assert pool["positions"][0]["valuation"]["price"] is None
    assert pool["valuation"]["net_after_fees"] is None
    # Removing the funding evidence makes even the seed unknown. Keep the wallet.
    config.config_path(home).unlink()
    [orphan] = exposure.paper_exposure(home)["pools"]
    assert orphan["venue"] == venue and orphan["valuation"]["state"] == "unknown"
    assert orphan["positions"][0]["valuation"]["price"] is None
    assert orphan["valuation"]["net_after_fees"] is None


def test_recurring_plan_reports_one_wallet_and_current_protection(home, monkeypatch):
    from krellbot.application.protection_report import protection_report
    from tests import test_recurring_protection_matrix as orders

    monkeypatch.setattr(time, "time", lambda: orders.recurring.fixture.NOW_S - 1)
    orders.recurring.arm(home, orders.guarded())
    bars = ("10", "10", "8", "10", "10", "10")
    statuses = []
    for step in range(1, len(bars) + 1):
        receipt = orders.recurring.step(home, monkeypatch, *bars[:step])
        [protection] = protection_report(home)["runs"]
        statuses.append(protection["status"])
        [pool] = exposure.paper_exposure(home)["pools"]
        wallet = orders.recurring.fixture._wallet(home, "kraken")
        assert pool["venue"] == "kraken" and pool["currency"] == "USD"
        assert pool["status"] == "matches"
        assert Decimal(pool["cash"]) == Decimal(wallet["balances"]["USD"])
        if step in (4, 5):
            assert protection["locks"][0]["rule"] == receipt["reason"] == "cooldown"
            assert not pool["positions"]
    assert statuses[:2] == ["clear", "clear"]
    assert statuses[3:] == ["locked", "locked", "clear"]


@pytest.mark.parametrize("venue", public.MARKETS)
def test_same_second_public_tick_does_not_claim_attribution_to_a_new_arm(home, workstation, monkeypatch, venue):
    from krellbot.application import operations_status

    public.wire(monkeypatch, "1h")
    public.prepare(workstation, venue, "1h")
    assert public.cli.cmd_tick(["--venue", venue]) == 0
    report = operations_status.snapshot(
        home, now_ms=public.NOW + 6, scheduler={"installed": True, "enabled": True, "kind": "container"}
    )
    [item] = report["spot"]
    assert not item["file_only"] and item["health"] == "waiting" and item["last_ms"] is None


def test_registry_cannot_restore_a_removed_runtime_wallet_authorization(home, monkeypatch):
    from krellbot.application import paper

    path = home / "run" / "paper-kraken.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"{}")
    monkeypatch.setattr(paper.kb_secrets, "VENUES", ("coinbase",))
    monkeypatch.setattr(
        paper, "project_paper_pnl_ledger", lambda *a, **kw: pytest.fail("unauthorized wallet projection")
    )
    report = exposure.paper_exposure(home)
    assert report["sources"]["spot"] == "unavailable" and not report["pools"]
