"""A paper position is paid or corrected only by a final in its venue's own settlement unit (ADR 1174).

Kalshi settles in USD and Polymarket in pUSD, as `execution.family_risk.UNITS` counts them. A final that names
any other unit pays and corrects nothing. The position reads unresolved with `settlement_unit_mismatch`, keeps its
size and cost, and settles once from a newer final in its venue's unit. Nothing is converted.
"""

import json
from dataclasses import replace

import pytest

from krellbot.application import live_gate
from krellbot.domain.event_contract import SETTLEMENT_CLOCK_TOLERANCE_MS, EventContractId
from krellbot.execution.event_contracts import OutcomeBooks
from krellbot.execution.family_risk import UNITS
from krellbot.predictions.polymarket_fees import PaperFeeRate
from krellbot.storage.outbox import Outbox
from tests import test_prediction_run_recovery as recovery
from tests.test_event_paper_ledger import NOW, OTHER, OWNER, D, book, execute, ledger, market

fixture = recovery.fixture
OTHER_UNIT = {"kalshi": "pUSD", "polymarket": "USD"}
FINAL = {"kalshi": "finalized", "polymarket": "resolved_winner"}


def in_unit(record, unit=None):
    """The same record naming another unit: the other venue's, unless one is given."""
    return replace(record, payoff=replace(record.payoff, currency=unit or OTHER_UNIT[record.id.provider]))


def final_of(record):
    return replace(
        record, lifecycle="finalized", provider_status=FINAL[record.id.provider], result="yes", observed_at_ms=NOW + 20
    )


@pytest.fixture(params=["kalshi", "polymarket"])
def opened(request, tmp_path):
    """A funded strategy and the order arguments for an open market in its venue's unit."""
    wallet = ledger(tmp_path, provider=request.param)
    wallet.fund(OWNER, D("5"))
    params = {"market": market()}
    if request.param == "polymarket":
        params = {
            "market": replace(
                market(),
                id=EventContractId("polymarket", "production", "BINARY-A"),
                provider_status="accepting_orders",
                payoff=replace(market().payoff, currency="pUSD"),
            ),
            "book": OutcomeBooks(yes=book(), no=book()),
            "fees": PaperFeeRate(D(0)),
        }
    return wallet, params


@pytest.fixture
def position(opened):
    """1.75 YES held for 0.8375, and the market's final in the venue's unit."""
    wallet, params = opened
    assert execute(wallet, **params)["filled"] == "1.75"
    return wallet, params, final_of(params["market"])


@pytest.mark.parametrize(
    ("paid", "result", "change"),
    [(False, "yes", "1.75"), (True, "yes", "0"), (True, "no", "-1.75")],
    ids=["first-payout", "same-result-after-payout", "correction-after-payout"],
)
def test_a_final_in_another_unit_pays_or_corrects_nothing_until_a_newer_final_in_the_venue_unit(
    position, tmp_path, paid, result, change
):
    wallet, params, final = position
    if paid:
        assert wallet.observe(replace(final, observed_at_ms=NOW + 19), owner=OWNER)["payout"] == "1.75"
    final = replace(final, result=result)
    before = wallet.snapshot(OWNER)
    bad = in_unit(final)
    blocked = wallet.observe(bad, owner=OWNER)
    assert (blocked["status"], blocked["reason"]) == ("unresolved", "settlement_unit_mismatch")
    for field in ("quantity", "settled_quantity", "cost_basis", "realized_pnl", "payout"):
        assert blocked[field] == before["positions"][0][field]
    assert wallet.snapshot(OWNER)["cash"] == before["cash"]
    rows = wallet.store.read_ledger()
    last = json.loads(rows[-1][2])
    assert last["settlement"]["problem"] == "settlement_unit_mismatch" and last["cash_change"] == "0"
    # A restart, or a second process, reads the same position and repeats nothing.
    restarted = ledger(tmp_path, provider=final.id.provider)
    assert restarted.observe(bad, owner=OWNER) == blocked
    other = replace(params["market"], id=replace(final.id, market_ticker="OTHER"))
    with pytest.raises(ValueError, match="strategy_settlement_unresolved"):
        execute(restarted, "new-entry", **dict(params, market=other))
    assert restarted.store.read_ledger() == rows
    valid = replace(final, observed_at_ms=NOW + 21)
    settled = restarted.observe(valid, owner=OWNER)
    assert settled["status"] == "settled" and settled["settled_quantity"] == "1.75"
    assert settled["payout"] == ("0" if result == "no" else "1.75")
    assert settled["realized_pnl"] == ("-0.8375" if result == "no" else "0.9125")
    assert D(restarted.snapshot(OWNER)["cash"]) == D(before["cash"]) + D(change)
    rows = restarted.store.read_ledger()
    assert wallet.observe(valid, owner=OWNER) == settled
    assert wallet.observe(bad, owner=OWNER) == settled
    assert wallet.store.read_ledger() == rows
    assert execute(wallet, "new-entry", **dict(params, market=other))["filled"] == "1.75"


@pytest.mark.parametrize("valid_first", [False, True])
def test_finals_in_two_units_at_the_same_time_wait_for_a_newer_final(position, valid_first):
    wallet, _, final = position
    bad = in_unit(final)
    first, second = (final, bad) if valid_first else (bad, final)
    wallet.observe(first, owner=OWNER)
    cash = wallet.snapshot(OWNER)["cash"]
    conflict = wallet.observe(second, owner=OWNER)
    assert (conflict["status"], conflict["reason"]) == ("unresolved", "conflicting_observations")
    assert wallet.observe(first, owner=OWNER)["status"] == "unresolved"
    assert wallet.snapshot(OWNER)["cash"] == cash
    settled = wallet.observe(replace(final, observed_at_ms=NOW + 21), owner=OWNER)
    assert settled["status"] == "settled" and settled["payout"] == "1.75"
    assert wallet.snapshot(OWNER)["cash"] == "5.9125"


def test_reads_before_the_final_and_contradictory_finals_keep_their_own_meaning(position):
    wallet, params, final = position
    cash = wallet.snapshot(OWNER)["cash"]
    still_open = in_unit(replace(params["market"], observed_at_ms=NOW + 17))
    assert wallet.observe(still_open, owner=OWNER)["status"] == "open"
    closed = in_unit(replace(final, lifecycle="closed", provider_status="closed", observed_at_ms=NOW + 18))
    assert wallet.observe(closed, owner=OWNER)["status"] == "pending"
    settles_later = NOW + 19 + SETTLEMENT_CLOCK_TOLERANCE_MS + 1
    future = in_unit(replace(final, observed_at_ms=NOW + 19, settled_ts_ms=settles_later))
    assert wallet.observe(future, owner=OWNER)["reason"] == "future_settlement"
    assert wallet.snapshot(OWNER)["cash"] == cash


def test_a_newer_read_before_the_final_gives_a_never_paid_position_its_ordinary_state(position):
    wallet, _, final = position
    cash = D(wallet.snapshot(OWNER)["cash"])
    assert wallet.observe(in_unit(final), owner=OWNER)["reason"] == "settlement_unit_mismatch"
    closed = replace(final, lifecycle="closed", provider_status="closed", observed_at_ms=NOW + 30)
    pending = wallet.observe(closed, owner=OWNER)
    assert (pending["status"], pending["reason"]) == ("pending", None)
    settled = wallet.observe(replace(final, observed_at_ms=NOW + 40), owner=OWNER)
    assert (settled["status"], settled["payout"]) == ("settled", "1.75")
    assert D(wallet.snapshot(OWNER)["cash"]) == cash + D("1.75")


def test_a_position_unresolved_for_another_reason_keeps_that_reason(position):
    wallet, _, final = position
    assert wallet.observe(replace(final, result="maybe"), owner=OWNER)["reason"] == "unknown_result"
    later = in_unit(replace(final, observed_at_ms=NOW + 30))
    assert wallet.observe(later, owner=OWNER)["reason"] == "unknown_result"


def test_a_newer_contradictory_final_replaces_the_unit_reason_with_its_own(tmp_path):
    # Kalshi: 1.75 YES held for 0.8375 and never paid.
    wallet = ledger(tmp_path)
    wallet.fund(OWNER, D("5"))
    assert execute(wallet)["filled"] == "1.75"
    cash = wallet.snapshot(OWNER)["cash"]
    final = final_of(market())
    assert wallet.observe(in_unit(final), owner=OWNER)["reason"] == "settlement_unit_mismatch"
    # A newer final in USD that reports a settlement time a second beyond the tolerance after its read.
    future = replace(final, observed_at_ms=NOW + 21, settled_ts_ms=NOW + 21 + SETTLEMENT_CLOCK_TOLERANCE_MS + 1000)
    assert future.settled_ts_ms == NOW + 6021
    unresolved = wallet.observe(future, owner=OWNER)
    assert (unresolved["status"], unresolved["reason"]) == ("unresolved", "future_settlement")
    assert wallet.snapshot(OWNER)["cash"] == cash


def test_a_final_in_another_unit_cancels_an_outstanding_reservation_and_releases_its_cash(opened, monkeypatch):
    wallet, params = opened
    # A process that stopped before sending its order leaves the reservation behind.
    with monkeypatch.context() as patch:
        patch.setattr(Outbox, "dispatch", lambda *args, **kwargs: None)
        assert execute(wallet, **params)["status"] == "needs_reconcile"
    assert wallet.snapshot(OWNER)["reserved"] != "0"
    # Read by another strategy: a final cancels every reservation on its market, whoever made it.
    assert wallet.observe(in_unit(final_of(params["market"])), owner=OTHER)["status"] == "no_position"
    state = wallet.snapshot(OWNER)
    assert [order["status"] for order in state["orders"]] == ["cancelled"]
    assert (state["cash"], state["reserved"], state["available"]) == ("5", "0", "5")
    assert state["positions"] == []
    # A retry of the same intent returns the cancelled order and sends nothing.
    with monkeypatch.context() as patch:
        patch.setattr(Outbox, "dispatch", lambda *args, **kwargs: pytest.fail("a cancelled order was sent"))
        assert execute(wallet, **params)["status"] == "cancelled"
    assert len(wallet.snapshot(OWNER)["orders"]) == 1


def test_a_final_in_another_unit_still_ends_new_orders_on_its_market(opened):
    wallet, params = opened
    # Read by a strategy that holds nothing there, so only the market's own record closes it, as any final does.
    seen = wallet.observe(in_unit(final_of(params["market"])), owner=OWNER)
    assert seen["status"] == "no_position"
    later = {"created_ms": NOW + 30, "book_observed_ms": NOW + 31, "now_ms": NOW + 31}
    reopened = replace(params["market"], observed_at_ms=NOW + 30)
    with pytest.raises(ValueError, match="market_observation_superseded"):
        execute(wallet, **dict(params, market=reopened, **later))
    assert wallet.snapshot(OWNER)["orders"] == []


def test_untrusted_unit_text_is_never_copied_to_the_ledger(position):
    wallet, _, final = position
    bad = in_unit(final, "private provider note")
    assert wallet.observe(bad, owner=OWNER)["reason"] == "settlement_unit_mismatch"
    assert all("private provider note" not in payload for _, _, payload in wallet.store.read_ledger())


def test_a_position_bought_in_another_unit_is_paid_only_by_a_final_in_its_venue_unit(opened):
    wallet, params = opened
    # Runs bought in any unit before ADR 1168, and the ledger itself still accepts such an order.
    bought_in = in_unit(params["market"])
    assert execute(wallet, **dict(params, market=bought_in))["filled"] == "1.75"
    cash = D(wallet.snapshot(OWNER)["cash"])
    final = final_of(bought_in)
    assert wallet.observe(final, owner=OWNER)["reason"] == "settlement_unit_mismatch"
    assert D(wallet.snapshot(OWNER)["cash"]) == cash
    venue_final = in_unit(replace(final, observed_at_ms=NOW + 21), UNITS[final.id.provider])
    assert wallet.observe(venue_final, owner=OWNER)["payout"] == "1.75"
    assert wallet.observe(venue_final, owner=OWNER)["payout"] == "1.75"
    assert D(wallet.snapshot(OWNER)["cash"]) == cash + D("1.75")


def test_a_paused_run_under_an_entry_freeze_settles_once_its_final_names_the_venue_unit(fixture, tmp_path, monkeypatch):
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
        patch.setattr(client, "get_paper_market", lambda key: in_unit(official(key)))
        blocked = service.command("tick", {**request, "request_id": "wrong-unit"})
    assert blocked["last_decision"]["status"] == "unresolved"
    assert blocked["last_decision"]["position"]["reason"] == "settlement_unit_mismatch"
    assert D(blocked["account"]["cash"]) == cash
    clock.ms += 100
    result = service.command("tick", {**request, "request_id": "corrected"})
    assert result["last_decision"]["status"] == "settled"
    assert D(result["account"]["cash"]) == cash + D("2.31")
    assert len(result["account"]["orders"]) == 1
