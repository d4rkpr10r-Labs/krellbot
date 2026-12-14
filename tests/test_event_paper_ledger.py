"""Local IOC accounting with observed market data and an isolated operational store."""

import json
from dataclasses import replace
from decimal import Decimal, localcontext

import pytest

from krellbot.domain import event_contract as ec
from krellbot.domain import event_prices as ep
from krellbot.execution.event_contracts import OutcomeBooks, PredictionPaperLedger, estimate_buy_cost
from krellbot.predictions.fees import FeeSchedule
from krellbot.predictions.polymarket_fees import PaperFeeRate
from krellbot.storage.database import OperationalStore
from krellbot.storage.outbox import Outbox

D = Decimal
OWNER = "strategy:forecast"
OTHER = "strategy:second"
FEES = FeeSchedule("quadratic", D("0"))
NOW = 1_000_000


def market(ticker="BINARY-A", **changes):
    m = ec.EventContractMarket(
        id=ec.EventContractId("kalshi", "production", ticker),
        event_ticker="EVENT",
        series_ticker="SERIES",
        title="Fixture",
        yes_label="Yes",
        provider_status="active",
        lifecycle="open",
        open_ts_ms=0,
        close_ts_ms=NOW + 1_000_000,
        expected_expiration_ts_ms=None,
        latest_expiration_ts_ms=None,
        settled_ts_ms=None,
        can_close_early=False,
        payoff=ec.kalshi_payoff("binary", D(1)),
        price_grid=ep.PriceGrid((ep.PriceBand(D(0), D(1), D("0.01")),)),
        quantity_rule=ep.QuantityRule(),
        result="",
        settlement_value=None,
        settlement_bounds="default",
        is_combination=False,
        exchange_index=None,
        rules_primary="Rules",
        rules_secondary="",
        observed_at_ms=NOW,
    )
    return replace(m, **changes)


def book(bids=(("0.30", "9"),), asks=(("0.41", "0.75"), ("0.53", "1.00"), ("0.55", "2"))):
    return ep.EventContractBook.from_yes_coordinate(
        bids=[(D(p), D(q)) for p, q in bids], asks=[(D(p), D(q)) for p, q in asks]
    )


def ledger(tmp_path, provider="kalshi", account="wallet"):
    return PredictionPaperLedger(
        OperationalStore(tmp_path / "ops.sqlite"), ec.AccountRef(ec.LOCAL_PAPER, provider, account)
    )


def execute(wallet, ident="1", owner=OWNER, **changes):
    provenance = ec.OrderProvenance(
        owner, owner.removeprefix("strategy:"), "a" * 64, "decision-" + ident, "intent-" + ident
    )
    params = {
        "market": market(),
        "book": book(),
        "book_observed_ms": NOW + 1,
        "created_ms": NOW,
        "now_ms": NOW + 1,
        "max_age_ms": 1000,
        "provenance": provenance,
        "intent": ep.BUY_YES,
        "quantity": D("2"),
        "limit_price": D("0.53"),
        "fees": FEES,
    }
    params.update(changes)
    return wallet.execute(**params)


def test_fractional_depth_reservations_retries_and_versioned_fee_evidence(tmp_path):
    wallet = ledger(tmp_path)
    assert wallet.snapshot(OWNER)["available"] == "0"
    assert list(tmp_path.iterdir()) == []
    wallet.fund(OWNER, D("5.000"))
    wallet.fund(OWNER, D("5"))
    with pytest.raises(ValueError, match="already_funded"):
        wallet.fund(OWNER, D("6"))
    fees = FeeSchedule("quadratic", D("1"))
    order = execute(wallet, fees=fees)
    assert order["status"] == "partial"
    assert [(f["price"], f["quantity"]) for f in order["fills"]] == [("0.41", "0.75"), ("0.53", "1")]
    assert order["filled"] == "1.75" and order["unfilled"] == "0.25"
    assert D(order["cash_change"]) == -D("0.8375") - D(order["fee"])
    assert D(order["fee"]) > 0 and order["fee_schedule"]["multiplier"] == "1"
    assert "kalshi" in order["fee_model"]
    rows = wallet.store.read_ledger()
    assert [kind for _, kind, _ in rows] == [
        "prediction_paper_v1",
        "prediction_paper_v1",
        "outbox",
        "prediction_paper_v1",
    ]
    outbox = json.loads(rows[2][2])
    assert outbox["sent"] and outbox["coid"] == order["coid"]
    after = ledger(tmp_path).snapshot(OWNER)
    assert D(after["available"]) == D("5") + D(order["cash_change"]) and after["reserved"] == "0"
    assert after["positions"][0]["cost_basis"] == "0.8375"
    assert after["fees"] == order["fee"]
    assert execute(ledger(tmp_path), fees=fees) == order
    with pytest.raises(ValueError, match="intent_id_conflict"):
        execute(wallet, quantity=D("1"))
    assert len(wallet.store.read_ledger()) == len(rows)


def test_repeated_unchanged_depth_does_not_refill_even_with_a_new_receipt_time(tmp_path):
    wallet = ledger(tmp_path)
    wallet.fund(OWNER, D("5"))
    assert execute(wallet, quantity=D("0.50"))["filled"] == "0.5"
    assert execute(wallet, "2", book_observed_ms=NOW + 2, now_ms=NOW + 2)["filled"] == "1.25"
    assert execute(wallet, "3", book_observed_ms=NOW + 3, now_ms=NOW + 3)["status"] == "cancelled"


def test_exact_fifo_sells_account_and_owner_isolation(tmp_path):
    wallet = ledger(tmp_path)
    wallet.fund(OWNER, D("5"))
    wallet.fund(OTHER, D(20))
    wallet.record_external(market(), leg=ep.YES, quantity=D(100))
    assert execute(wallet)["filled"] == "1.75"
    with pytest.raises(ValueError, match="owned_by_another"):
        execute(wallet, owner=OTHER)
    with pytest.raises(ValueError, match="other_leg"):
        execute(wallet, "2", intent=ep.BUY_NO)
    with pytest.raises(ValueError, match="insufficient_owned"):
        execute(wallet, "3", intent=ep.SELL_YES, quantity=D(2))
    other_wallet = ledger(tmp_path, account="other")
    other_wallet.fund(OWNER, D("5"))
    assert execute(other_wallet)["filled"] == "1.75"
    sell = execute(wallet, "4", intent=ep.SELL_YES, limit_price=D("0.30"), quantity=D(1))
    assert sell["cash_change"] == "0.3"
    after = wallet.snapshot(OWNER)
    assert after["cash"] == "4.4625"
    assert after["positions"][0]["quantity"] == "0.75"
    assert after["positions"][0]["cost_basis"] == "0.3975"
    assert after["realized_pnl"] == "-0.14"
    assert after["external_positions"][0]["quantity"] == "100"
    sell = execute(wallet, "5", intent=ep.SELL_YES, limit_price=D("0.30"), quantity=D("0.75"))
    assert sell["status"] == "filled"
    assert wallet.snapshot(OWNER)["positions"][0]["cost_basis"] == "0"
    assert wallet.snapshot(OTHER)["cash"] == "20" and other_wallet.snapshot(OWNER)["positions"][0]["quantity"] == "1.75"
    with pytest.raises(ValueError):
        wallet.fund("external", D(1))


@pytest.mark.parametrize(
    ("updates", "reason"),
    [
        ({"created_ms": NOW + 1}, "post_intent"),
        ({"now_ms": NOW}, "post_intent"),
        ({"market": market(observed_at_ms=NOW - 2000)}, "stale_market"),
        ({"book": book(bids=(("0.50", "1"),))}, "invalid_book"),
        ({"quantity": D("0.001")}, "invalid_quantity"),
        ({"limit_price": D("0.535")}, "off_grid_limit"),
        ({"quantity": D("1000")}, "insufficient_available"),
        ({"market": market(close_ts_ms=NOW + 1)}, "past_close_time"),
        ({"fees": PaperFeeRate(D("0"))}, "native_book_and_fee_schedule"),
    ],
)
def test_refusals_leave_no_outbox_order_or_reserved_cash(tmp_path, updates, reason):
    wallet = ledger(tmp_path)
    wallet.fund(OWNER, D(1))
    with pytest.raises(ValueError, match=reason):
        execute(wallet, **updates)
    state = wallet.snapshot(OWNER)
    assert state["orders"] == [] and state["reserved"] == "0" and state["cash"] == "1"
    assert len(wallet.store.read_ledger()) == 1


def test_failed_send_preserves_reservation_across_restart_and_never_resubmits(tmp_path, monkeypatch):
    wallet = ledger(tmp_path)
    wallet.fund(OWNER, D(5))
    dispatch = Outbox.dispatch

    def fail_after_commit(box, coid, body, send, **kwargs):
        def power_loss(*_args):
            raise RuntimeError("interrupted")

        return dispatch(box, coid, body, power_loss, **kwargs)

    monkeypatch.setattr(Outbox, "dispatch", fail_after_commit)
    with pytest.raises(RuntimeError, match="interrupted"):
        execute(wallet)
    restarted = ledger(tmp_path)
    assert D(restarted.snapshot(OWNER)["reserved"]) > D(1)
    receipt = execute(restarted)
    assert receipt["status"] == "needs_reconcile"
    with pytest.raises(ValueError, match="reserved_order"):
        execute(restarted, "other")
    with pytest.raises(ValueError, match="unknown_order"):
        restarted.cancel(owner=OTHER, coid=receipt["coid"])
    cancelled = restarted.cancel(owner=OWNER, coid=receipt["coid"])
    assert cancelled["status"] == "cancelled" and execute(restarted) == cancelled
    assert restarted.snapshot(OWNER)["available"] == "5" and restarted.snapshot(OWNER)["positions"] == []


def test_no_fill_ioc_writes_evidence_and_never_marks_an_unobserved_price(tmp_path):
    wallet = ledger(tmp_path)
    wallet.fund(OWNER, D(1))
    out = execute(wallet, limit_price=D("0.40"))
    assert out["status"] == "cancelled" and out["fills"] == [] and out["unfilled"] == "2"
    assert wallet.snapshot(OWNER)["positions"] == []


def test_polymarket_separate_token_prices_and_fee_estimate():
    books = OutcomeBooks(yes=book(), no=book(bids=(("0.22", "10"),), asks=(("0.88", "3"),)))
    assert books.executable(ep.BUY_NO)[0].price == D("0.88")
    assert books.executable(ep.SELL_NO)[0].price == D("0.22")
    with localcontext() as ctx:
        ctx.prec = 2
        fees = PaperFeeRate(D("0.05"))
        assert fees.charge(D("0.50"), D("100")) == D("1.25000")
        assert fees.charge(D("0.42"), D("0.05")) == D("0.00061")
        assert estimate_buy_cost(fees, D("0.42"), D("0.05")) == D("0.02161")
    with pytest.raises(TypeError):
        PaperFeeRate(0.05)


def test_rejects_nonlocal_accounts(tmp_path):
    with pytest.raises(ValueError, match="local_paper_required"):
        PredictionPaperLedger(
            OperationalStore(tmp_path / "ops.sqlite"),
            ec.AccountRef(ec.PRODUCTION_READ_ONLY, "kalshi", "wallet", ec.PRODUCTION),
        )


def test_invalid_depth_does_not_strand_a_reservation_and_trailing_zeroes_are_equivalent(tmp_path):
    wallet = ledger(tmp_path)
    wallet.fund(OWNER, D("2"))
    with pytest.raises(ValueError, match="off_grid_depth"):
        execute(wallet, book=book(asks=(("0.415", "1"),)))
    assert wallet.snapshot(OWNER)["orders"] == []
    order = execute(wallet, book=book(asks=(("0.41000000", "0.25000000"),)))
    assert order["filled"] == "0.25" and order["cash_change"] == "-0.1025"


def test_concurrent_retry_observes_reservation_and_cannot_duplicate_send(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    wallet = ledger(tmp_path)
    wallet.fund(OWNER, D("2"))
    entered, release = Event(), Event()
    real = Outbox.dispatch

    def delayed(box, *args, **kwargs):
        entered.set()
        assert release.wait(5)
        return real(box, *args, **kwargs)

    monkeypatch.setattr(Outbox, "dispatch", delayed)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(execute, ledger(tmp_path))
        try:
            assert entered.wait(5)
            assert execute(wallet)["status"] == "needs_reconcile"
            with pytest.raises(ValueError, match="reserved_order"):
                execute(wallet, "concurrent")
        finally:
            release.set()
        assert pending.result()["status"] == "partial"
    rows = wallet.store.read_ledger()
    assert sum(kind == "outbox" for _, kind, _ in rows) == 1
    assert wallet.snapshot(OWNER)["positions"][0]["quantity"] == "1.75"


def test_cancel_after_reservation_before_send_prevents_a_late_fill(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    wallet = ledger(tmp_path)
    wallet.fund(OWNER, D("2"))
    entered, release = Event(), Event()
    real = Outbox.dispatch

    def delayed(box, *args, **kwargs):
        entered.set()
        assert release.wait(5)
        return real(box, *args, **kwargs)

    monkeypatch.setattr(Outbox, "dispatch", delayed)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(execute, ledger(tmp_path))
        try:
            assert entered.wait(5)
            coid = wallet.snapshot(OWNER)["orders"][0]["coid"]
            assert wallet.cancel(owner=OWNER, coid=coid)["status"] == "cancelled"
        finally:
            release.set()
        assert pending.result()["status"] == "cancelled"
    assert wallet.snapshot(OWNER)["cash"] == "2" and wallet.snapshot(OWNER)["positions"] == []


def test_native_no_fills_are_charged_in_the_token_book_and_cannot_be_derived_from_yes(tmp_path, monkeypatch):
    # Supply a fixture-only status mapper. The provider adapter implements
    # the real normalization; this unit tests execution with normalized data.
    monkeypatch.setitem(ec._STATUS_MAPPERS, "polymarket", lambda status: "open")
    m = market(id=ec.EventContractId("polymarket", "production", "BINARY-A"))
    wallet = ledger(tmp_path, provider="polymarket")
    wallet.fund(OWNER, D(10))
    books = OutcomeBooks(yes=book(), no=book(bids=(("0.21", "10"),), asks=(("0.77", "2"),)))
    params = {
        "market": m,
        "book": books,
        "fees": PaperFeeRate(D("0.05")),
        "intent": ep.BUY_NO,
        "limit_price": D("0.76"),
    }
    # The synthetic market above carries a Kalshi USD payoff. It must not
    # price a Polymarket order, even when the NO ladder and fees are native.
    with pytest.raises(ValueError, match="settlement_unit_mismatch"):
        execute(wallet, **params)
    assert wallet.snapshot(OWNER)["orders"] == []
    params["market"] = replace(m, payoff=replace(m.payoff, currency="pUSD"))
    assert execute(wallet, **params)["status"] == "cancelled"
    params["limit_price"] = D("0.77")
    receipt = execute(wallet, "2", **params)
    assert receipt["cash_change"] == "-1.55771" and receipt["fee"] == "0.01771"
    assert wallet.snapshot(OWNER)["positions"][0]["leg"] == "no"
    with pytest.raises(ValueError, match="native_book"):
        execute(wallet, "3", **{**params, "book": books.yes})
    with pytest.raises(ValueError, match="native_book"):
        execute(wallet, "4", **{**params, "fees": FEES})


def test_getting_a_snapshot_of_checkpointed_data_creates_no_files(tmp_path):
    wallet = ledger(tmp_path)
    wallet.fund(OWNER, D(3))
    wallet.store.connect().close()
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    assert ledger(tmp_path).snapshot(OWNER)["available"] == "3"
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before


def test_a_distant_quote_change_does_not_replenish_consumed_best_depth(tmp_path):
    wallet = ledger(tmp_path)
    wallet.fund(OWNER, D(5))
    initial = book(asks=(("0.41", "2"), ("0.80", "1")))
    p = {"quantity": D("2"), "book": initial}
    assert execute(wallet, **p)["filled"] == "2"

    def new_book(i, rows):
        return execute(wallet, str(i), book=book(asks=rows), book_observed_ms=NOW + i, now_ms=NOW + i, quantity=D(2))

    assert new_book(2, (("0.41", "2"), ("0.80", "9")))["filled"] == "0"
    assert new_book(3, (("0.41", "1.50"), ("0.80", "9")))["filled"] == "0"
    assert new_book(4, (("0.41", "2"), ("0.80", "9")))["filled"] == "0.5"
    with pytest.raises(ValueError, match="observation_superseded"):
        execute(wallet, "stale", book=initial, book_observed_ms=NOW + 2, now_ms=NOW + 5)
    assert wallet.snapshot(OWNER)["positions"][0]["quantity"] == "2.5"


def test_complementary_kalshi_intents_share_consumed_native_depth(tmp_path):
    wallet = ledger(tmp_path)
    wallet.fund(OWNER, D(10))
    levels = book(bids=(("0.36", "1"),), asks=(("0.60", "1"),))
    assert (
        execute(wallet, "buy-no", intent=ep.BUY_NO, book=levels, limit_price=D("0.70"), quantity=D(1))["filled"] == "1"
    )
    assert (
        execute(wallet, "sell-no", intent=ep.SELL_NO, book=levels, limit_price=D("0.40"), quantity=D(1))["filled"]
        == "1"
    )
    assert (
        execute(wallet, "buy-yes", intent=ep.BUY_YES, book=levels, limit_price=D("0.60"), quantity=D(1))["filled"]
        == "0"
    )


def test_reserve_matches_sizing_and_excludes_unmarketable_tail(tmp_path):
    from krellbot.execution.event_contracts import estimate_buy_reserve

    wallet = ledger(tmp_path)
    fees = FeeSchedule("quadratic", D(1))
    levels = book(asks=(("0.41", "1"), ("0.51", "1"), ("0.53", "1")))
    wallet.fund(OWNER, estimate_buy_reserve(fees, D("0.41"), D("1"), 1))
    receipt = execute(wallet, quantity=D(1), limit_price=D("0.41"), fees=fees, book=levels)
    assert receipt["status"] == "filled"
    assert -D(receipt["cash_change"]) == estimate_buy_cost(fees, D("0.41"), D(1))


def test_newer_pause_seen_by_other_owner_blocks_stale_open_after_restart(tmp_path):
    wallet = ledger(tmp_path)
    wallet.fund(OWNER, D(5))
    suspended = market(lifecycle=ec.PAUSED, provider_status="inactive", observed_at_ms=NOW + 2)
    assert wallet.observe(suspended, owner=OTHER)["status"] == "no_position"
    wallet = ledger(tmp_path)
    for stamp in (NOW + 1, NOW + 2):
        with pytest.raises(ValueError, match="market_observation_superseded"):
            execute(wallet, market=market(observed_at_ms=stamp), book_observed_ms=NOW + 5, now_ms=NOW + 5)
    assert wallet.snapshot(OWNER)["orders"] == []
    assert execute(wallet, market=market(observed_at_ms=NOW + 3), book_observed_ms=NOW + 5, now_ms=NOW + 5)["fills"]


def test_final_market_cannot_reopen_from_a_later_response_while_flat(tmp_path):
    wallet = ledger(tmp_path)
    wallet.fund(OWNER, D(5))
    final = market(lifecycle=ec.FINALIZED, provider_status="finalized", result="yes", settlement_value=D(1))
    wallet.observe(final, owner=OTHER)
    wallet.observe(market(lifecycle=ec.PAUSED, provider_status="inactive", observed_at_ms=NOW + 1), owner=OWNER)
    with pytest.raises(ValueError, match="market_observation_superseded"):
        execute(wallet, market=market(observed_at_ms=NOW + 2), book_observed_ms=NOW + 3, now_ms=NOW + 3)
    assert wallet.snapshot(OWNER)["cash"] == "5"


def test_nonopen_observation_between_market_snapshot_and_dispatch_release_cancels_order(tmp_path, monkeypatch):
    wallet = ledger(tmp_path)
    wallet.fund(OWNER, D(5))
    send = Outbox.dispatch

    def market_paused(box, *args, **kwargs):
        # A second owner observes the pause during dispatch. Its source timestamp
        # precedes the intent but supersedes the open snapshot used for that intent.
        wallet.observe(market(lifecycle=ec.PAUSED, provider_status="inactive", observed_at_ms=NOW - 1), owner=OTHER)
        return send(box, *args, **kwargs)

    monkeypatch.setattr(Outbox, "dispatch", market_paused)
    result = execute(wallet, market=market(observed_at_ms=NOW - 2))
    assert result["status"] == "cancelled" and result["fills"] == []
    assert wallet.snapshot(OWNER)["available"] == "5"


def test_terminal_market_inventory_and_depth_stay_with_account_and_subaccount(tmp_path):
    account = ledger(tmp_path)
    sub = PredictionPaperLedger(
        OperationalStore(tmp_path / "ops.sqlite"), ec.AccountRef(ec.LOCAL_PAPER, "kalshi", "wallet", subaccount=1)
    )
    other = ledger(tmp_path, account="other")
    for wallet in (account, sub, other):
        wallet.fund(OWNER, D(5))
    account.record_external(market(), leg=ep.YES, quantity=D(8))
    account.observe(
        market(lifecycle=ec.FINALIZED, provider_status="finalized", result="yes", settlement_value=D(1)), owner=OWNER
    )
    for wallet in (sub, other):
        assert wallet.snapshot(OWNER)["external_positions"] == []
        assert execute(wallet)["filled"] == "1.75"
    blocked = account.snapshot(OWNER)
    assert blocked["cash"] == "5" and blocked["orders"] == [] and blocked["positions"] == []
    with pytest.raises(ValueError, match="market_observation_superseded"):
        execute(account)
