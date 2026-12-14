"""An open clock alone cannot establish executable paper evidence."""

from dataclasses import replace

import pytest

from krellbot.domain import event_contract as ec
from krellbot.domain import event_prices as ep
from krellbot.execution.event_contracts import OutcomeBooks
from krellbot.predictions.polymarket_fees import PaperFeeRate
from tests.test_event_paper_ledger import NOW, OWNER, D, book, execute, ledger, market

OPEN = NOW + 2


@pytest.fixture(params=["kalshi", "polymarket"])
def order(request, tmp_path):
    wallet = ledger(tmp_path, provider=request.param)
    wallet.fund(OWNER, D("5"))
    m = market(open_ts_ms=OPEN, observed_at_ms=OPEN)
    params = {"created_ms": OPEN, "book_observed_ms": OPEN + 1, "now_ms": OPEN + 1}
    if request.param == "polymarket":
        m = replace(
            m,
            id=ec.EventContractId("polymarket", "production", "BINARY-A"),
            provider_status="accepting_orders",
            payoff=replace(m.payoff, currency="pUSD"),
        )
        params.update(book=OutcomeBooks(yes=book(), no=book()), fees=PaperFeeRate(D(0)))
    return wallet, dict(params, market=m)


def other_unit(m):
    return replace(m, payoff=replace(m.payoff, currency="pUSD" if m.id.provider == "kalshi" else "USD"))


@pytest.mark.parametrize(
    ("fault", "reason"),
    [("market", "before_open_time"), ("book", "before_open_time"), ("unit", "settlement_unit_mismatch")],
)
def test_no_commit_or_consumed_depth_on_invalid_evidence(order, fault, reason):
    wallet, params = order
    bad = dict(params)
    if fault == "unit":
        bad["market"] = other_unit(params["market"])
    else:
        bad.update(created_ms=NOW, book_observed_ms=OPEN)
        if fault == "market":
            bad["market"] = replace(params["market"], observed_at_ms=OPEN - 1)
        else:
            bad["book_observed_ms"] = OPEN - 1
    state, rows = wallet.snapshot(OWNER), wallet.store.read_ledger()
    with pytest.raises(ValueError, match=f"^{reason}$"):
        execute(wallet, **bad)
    assert wallet.snapshot(OWNER) == state and wallet.store.read_ledger() == rows
    # A valid decision at opening may use all the depth and the same intent ID.
    receipt = execute(wallet, **params)
    assert (receipt["status"], receipt["filled"], receipt["cash_change"]) == ("partial", "1.75", "-0.8375")


def test_receipt_identity_and_valid_exit_survive_new_bad_evidence(order):
    wallet, params = order
    receipt = execute(wallet, **params)
    rows = wallet.store.read_ledger()
    changed = dict(params, market=replace(other_unit(params["market"]), open_ts_ms=OPEN + 1))
    assert execute(wallet, **changed) == receipt
    with pytest.raises(ValueError, match="intent_id_conflict"):
        execute(wallet, quantity=D(1), **changed)
    sale = {"intent": ep.SELL_YES, "quantity": D("1.75"), "limit_price": D("0.30")}
    with pytest.raises(ValueError, match="settlement_unit_mismatch"):
        execute(wallet, "exit", **sale, **dict(params, market=other_unit(params["market"])))
    assert wallet.store.read_ledger() == rows
    sold = execute(wallet, "exit", **sale, **params)
    assert sold["status"] == "filled" and sold["cash_change"] == "0.525"
    assert wallet.snapshot(OWNER)["positions"][0]["quantity"] == "0"


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"now_ms": OPEN - 1}, "before_open_time"),
        ({"close_ts_ms": OPEN + 1}, "past_close_time"),
        ({"book_observed_ms": OPEN}, "fresh_post_intent_book_required"),
        ({"observed_at_ms": NOW - 1000}, "stale_market"),
    ],
)
def test_existing_time_refusals_take_precedence(order, change, reason):
    wallet, params = order
    updated = {key: value for key, value in change.items() if key in params}
    fields = {key: value for key, value in change.items() if key not in params}
    bad = dict(params, market=replace(other_unit(params["market"]), **fields), **updated)
    with pytest.raises(ValueError, match=f"^{reason}$"):
        execute(wallet, **bad)
    assert len(wallet.store.read_ledger()) == 1


def test_fresh_depth_cannot_execute_a_decision_before_the_revised_opening(order):
    wallet, params = order
    rows = wallet.store.read_ledger()
    with pytest.raises(ValueError, match="^before_open_time$"):
        execute(wallet, **dict(params, created_ms=OPEN - 1))
    assert wallet.store.read_ledger() == rows
    assert execute(wallet, **params)["filled"] == "1.75"


def test_preopening_market_alone_invalidates_an_in_session_order(order):
    wallet, params = order
    rows = wallet.store.read_ledger()
    early = replace(params["market"], observed_at_ms=OPEN - 1)
    with pytest.raises(ValueError, match="^before_open_time$"):
        execute(wallet, **dict(params, market=early))
    assert wallet.store.read_ledger() == rows
