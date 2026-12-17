"""A provider final must be in the same settlement unit as the paper account."""

import json
from dataclasses import replace

import pytest

from krellbot.application import live_gate
from tests import test_event_paper_window as window
from tests import test_prediction_run_recovery as recovery
from tests.test_event_paper_ledger import NOW, OWNER, D, execute, ledger

order = window.order
fixture = recovery.fixture


@pytest.fixture
def position(order):
    wallet, params = order
    assert execute(wallet, **params)["filled"] == "1.75"
    market = params["market"]
    final = replace(
        market,
        lifecycle="finalized",
        provider_status="finalized" if market.id.provider == "kalshi" else "resolved_winner",
        result="yes",
        observed_at_ms=NOW + 20,
    )
    return wallet, params, final


@pytest.mark.parametrize("correction", [False, True])
def test_wrong_unit_never_pays_or_reverses_cash_and_newer_evidence_recovers_once(position, tmp_path, correction):
    wallet, params, final = position
    if correction:
        paid = wallet.observe(replace(final, observed_at_ms=NOW + 19), owner=OWNER)
        assert paid["payout"] == "1.75"
        final = replace(final, result="no")
    before = wallet.snapshot(OWNER)
    bad = window.other_unit(final)
    blocked = wallet.observe(bad, owner=OWNER)
    assert (blocked["status"], blocked["reason"]) == ("unresolved", "settlement_unit_mismatch")
    for field in ("quantity", "settled_quantity", "cost_basis", "realized_pnl", "payout"):
        assert blocked[field] == before["positions"][0][field]
    assert wallet.snapshot(OWNER)["cash"] == before["cash"]
    rows = wallet.store.read_ledger()
    last = json.loads(rows[-1][2])
    assert last["settlement"]["problem"] == "settlement_unit_mismatch" and last["cash_change"] == "0"
    restarted = ledger(tmp_path, provider=final.id.provider)
    assert restarted.observe(bad, owner=OWNER) == blocked
    other = replace(params["market"], id=replace(final.id, market_ticker="OTHER"))
    with pytest.raises(ValueError, match="strategy_settlement_unresolved"):
        execute(restarted, "new-entry", **dict(params, market=other))
    assert restarted.store.read_ledger() == rows
    valid = replace(final, observed_at_ms=NOW + 21)
    settled = restarted.observe(valid, owner=OWNER)
    assert settled["status"] == "settled" and settled["settled_quantity"] == "1.75"
    assert settled["payout"] == ("0" if correction else "1.75")
    assert settled["realized_pnl"] == ("-0.8375" if correction else "0.9125")
    assert D(restarted.snapshot(OWNER)["cash"]) == D(before["cash"]) + D("-1.75" if correction else "1.75")
    rows = restarted.store.read_ledger()
    assert wallet.observe(valid, owner=OWNER) == settled
    assert wallet.observe(bad, owner=OWNER) == settled
    assert wallet.store.read_ledger() == rows
    assert execute(wallet, "new-entry", **dict(params, market=other))["filled"] == "1.75"


@pytest.mark.parametrize("valid_first", [False, True])
def test_same_timestamp_unit_conflict_requires_a_newer_final(position, valid_first):
    wallet, _, final = position
    bad = window.other_unit(final)
    first, second = (final, bad) if valid_first else (bad, final)
    wallet.observe(first, owner=OWNER)
    cash = wallet.snapshot(OWNER)["cash"]
    conflict = wallet.observe(second, owner=OWNER)
    assert conflict["status"] == "unresolved" and conflict["reason"] == "conflicting_observations"
    assert wallet.observe(first, owner=OWNER)["status"] == "unresolved"
    assert wallet.snapshot(OWNER)["cash"] == cash
    settled = wallet.observe(replace(final, observed_at_ms=NOW + 21), owner=OWNER)
    assert settled["status"] == "settled" and settled["payout"] == "1.75"
    assert wallet.snapshot(OWNER)["cash"] == "5.9125"


def test_preliminary_and_future_results_keep_their_original_meaning(position):
    wallet, _, final = position
    cash = wallet.snapshot(OWNER)["cash"]
    preliminary = replace(final, lifecycle="closed", provider_status="closed", observed_at_ms=NOW + 19)
    assert wallet.observe(preliminary, owner=OWNER)["status"] == "pending"
    future = replace(window.other_unit(final), settled_ts_ms=NOW + 21)
    assert wallet.observe(future, owner=OWNER)["reason"] == "future_settlement"
    assert wallet.snapshot(OWNER)["cash"] == cash


def test_untrusted_unit_text_is_never_copied_to_the_ledger(position):
    wallet, _, final = position
    bad = replace(final, payoff=replace(final.payoff, currency="private provider note"))
    assert wallet.observe(bad, owner=OWNER)["reason"] == "settlement_unit_mismatch"
    assert all("private provider note" not in payload for _, _, payload in wallet.store.read_ledger())


def test_paused_run_under_freeze_can_recover_from_a_wrong_unit(fixture, tmp_path, monkeypatch):
    service, clock, client, config = fixture
    service.command("arm", config)
    request = {"run_id": config["run_id"]}
    fill = service.command("tick", {**request, "request_id": "entry"})
    cash = D(fill["account"]["cash"])
    service.command("pause", request)
    live_gate.engage_kill(tmp_path, reason="test", now=clock.ms // 1000)
    clock.ms += 100
    client.final = True
    official = client.get_paper_market
    with monkeypatch.context() as patch:
        patch.setattr(client, "get_paper_market", lambda key: window.other_unit(official(key)))
        blocked = service.command("tick", {**request, "request_id": "wrong-unit"})
    assert blocked["last_decision"]["status"] == "unresolved"
    assert blocked["last_decision"]["position"]["reason"] == "settlement_unit_mismatch"
    assert D(blocked["account"]["cash"]) == cash
    clock.ms += 100
    result = service.command("tick", {**request, "request_id": "corrected"})
    assert result["last_decision"]["status"] == "settled"
    assert D(result["account"]["cash"]) == cash + D("2.31")
    assert len(result["account"]["orders"]) == 1
