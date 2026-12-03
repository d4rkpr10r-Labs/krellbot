from dataclasses import replace
from decimal import Decimal as D

import pytest
from test_event_paper_ledger import NOW, OWNER, execute, ledger, market

from krellbot.domain import event_contract as ec


def observation(state, stamp, result="", value=None):
    return market(
        provider_status=state,
        lifecycle=ec.lifecycle_from_kalshi(state),
        observed_at_ms=stamp,
        result=result,
        settlement_value=None if value is None else D(value),
    )


def test_final_settlement_idempotent_reopen_and_cash_correction_are_traceable(tmp_path):
    wallet = ledger(tmp_path)
    wallet.fund(OWNER, D(10))
    execute(wallet)
    cash = D(wallet.snapshot(OWNER)["cash"])
    for i, state in enumerate(("closed", "determined", "disputed", "amended")):
        status = wallet.observe(observation(state, NOW + 10 + i, "yes"), owner=OWNER)
        assert status["status"] == "pending" and status["lifecycle"] == state
        assert D(wallet.snapshot(OWNER)["cash"]) == cash
    tie = observation("finalized", NOW + 20, "scalar", "0.50")
    first = wallet.observe(tie, owner=OWNER)
    assert first["status"] == "settled" and first["quantity"] == "0" and first["settled_quantity"] == "1.75"
    assert first["payout"] == "0.875" and first["realized_pnl"] == "0.0375"
    n = len(wallet.store.read_ledger())
    assert ledger(tmp_path).observe(tie, owner=OWNER) == first
    assert len(wallet.store.read_ledger()) == n
    disputed = wallet.observe(observation("disputed", NOW + 21), owner=OWNER)
    assert disputed["status"] == "unresolved" and disputed["payout"] == "0.875"
    final = observation("finalized", NOW + 22, "no")
    correction = wallet.observe(final, owner=OWNER)
    assert correction["payout"] == "0" and correction["realized_pnl"] == "-0.8375"
    assert D(wallet.snapshot(OWNER)["cash"]) == cash
    assert wallet.observe(tie, owner=OWNER) == correction
    assert wallet.observe(final, owner=OWNER) == correction


def test_unresolved_blocks_other_market_and_later_valid_answer_releases_gate(tmp_path):
    wallet = ledger(tmp_path)
    wallet.fund(OWNER, D(10))
    execute(wallet)
    unresolved = wallet.observe(observation("finalized", NOW + 2, "yes", "0"), owner=OWNER)
    assert unresolved["status"] == "unresolved" and unresolved["reason"] == "result_value_mismatch"
    with pytest.raises(ValueError, match="strategy_settlement_unresolved"):
        execute(wallet, "2", market=market("SECOND"))
    recovered = wallet.observe(observation("finalized", NOW + 3, "yes", "1"), owner=OWNER)
    assert recovered["status"] == "settled" and recovered["payout"] == "1.75"
    assert execute(wallet, "2", market=market("SECOND"))["filled"] == "1.75"
    assert wallet.snapshot(OWNER)["cash"] == "10.075"


def test_same_timestamp_contradiction_requires_newer_evidence(tmp_path):
    wallet = ledger(tmp_path)
    wallet.fund(OWNER, D(10))
    execute(wallet)
    final = observation("finalized", NOW + 20, "yes")
    wallet.observe(final, owner=OWNER)
    conflict = wallet.observe(replace(final, result="no"), owner=OWNER)
    assert conflict["status"] == "unresolved"
    cash = wallet.snapshot(OWNER)["cash"]
    assert wallet.observe(final, owner=OWNER)["status"] == "unresolved"
    assert wallet.snapshot(OWNER)["cash"] == cash
    assert wallet.observe(replace(final, observed_at_ms=NOW + 21), owner=OWNER)["status"] == "settled"
