"""A live sell needs named fills covering its journaled quantity."""

from decimal import Decimal
from types import SimpleNamespace

import pytest

from krellbot import journal
from krellbot.run import daily_loss
from krellbot.run.reconcile import OwnershipIdentity, OwnershipProjection
from krellbot.venues.base import Fill

NOW = 1_800_000_000
ORDER = "recorded-sell"
PACK = "limit-fixture"


@pytest.mark.parametrize(("venue", "pair"), [("kraken", "BTCUSD"), ("coinbase", "BTC-USD")])
@pytest.mark.parametrize("legacy", [False, True])
def test_unpriced_sell_waits_for_the_remaining_named_fills_and_never_caches_that_part(home, venue, pair, legacy):
    identity = OwnershipIdentity(pack_id=PACK, venue=venue, pair=pair, mode="live")
    journal.append(
        {
            "ts": NOW,
            "kind": "tick",
            "venue": venue,
            "pack": PACK,
            "bar_ts": NOW * 1000,
            "detail": {"pair": pair, "mode": "live", "resolved_coid": ORDER, "exit_qty": "2"},
        }
    )
    [(key, _)] = daily_loss.attributed_records(home, identity)
    # Earlier builds cached any quantity at the price of the visible subset.
    old_key = key.removeprefix("whole-sells:")
    previous = {"cash_flows": {old_key: "20"}} if legacy else None

    def fill(id, qty, price, order):
        return Fill(
            id=id,
            coid=id,
            pair=pair,
            side="sell",
            qty=Decimal(qty),
            price=Decimal(price),
            ts_ms=NOW * 1000,
            order_coid=order,
        )

    def measure(state, fills):
        return daily_loss.measure(
            home,
            identity,
            ownership=OwnershipProjection(Decimal(0)),
            starting_cash=Decimal(100),
            fills=fills,
            candles=[SimpleNamespace(close=Decimal(10))],
            cached=daily_loss.cached_cash_flows(state),
            fee_bps=0,
            hold_coid=lambda _: "",
        )

    first = fill("first", "1", "10", ORDER)
    unrelated = fill("other-account", "2", "1", "another-order")
    partial = measure(previous, [first, unrelated])
    assert (partial.equity, partial.reason, partial.priced) == (None, "fill_price_unknown", {})
    partial_state = daily_loss.observe(previous, partial, now=NOW)
    assert daily_loss.cached_cash_flows(partial_state) == {}
    assert daily_loss.assess(Decimal(2), Decimal(100), partial_state, now=NOW) == (
        "loss_limit_unavailable",
        "fill_price_unknown",
    )
    complete = measure(partial_state, [first, unrelated, fill("last", "1", "15", ORDER)])
    assert complete.equity == Decimal(125)
    verified = daily_loss.observe(partial_state, complete, now=NOW + 60)
    assert measure(verified, []).equity == complete.equity


@pytest.mark.parametrize(("venue", "pair"), [("kraken", "BTCUSD"), ("coinbase", "BTC-USD")])
@pytest.mark.parametrize("cached_first", [False, True])
def test_live_exit_deltas_share_one_fill_set_and_retire_cache_when_the_order_grows(home, venue, pair, cached_first):
    identity = OwnershipIdentity(pack_id=PACK, venue=venue, pair=pair, mode="live")

    def append_delta(offset):
        journal.append(
            {
                "ts": NOW + offset,
                "kind": "tick",
                "venue": venue,
                "pack": PACK,
                "bar_ts": NOW * 1000,
                "detail": {"pair": pair, "mode": "live", "resolved_coid": ORDER, "exit_qty": "1"},
            }
        )

    def measure(fills, cached):
        return daily_loss.measure(
            home,
            identity,
            ownership=OwnershipProjection(Decimal(0)),
            starting_cash=Decimal(100),
            fills=fills,
            candles=[SimpleNamespace(close=Decimal(10))],
            cached=cached,
            fee_bps=0,
            hold_coid=lambda _: "",
        )

    append_delta(0)
    first = Fill("first", "first", pair, "sell", Decimal(1), Decimal(10), NOW * 1000, order_coid=ORDER)
    previous = daily_loss.observe(None, measure([first], {}), now=NOW) if cached_first else None
    append_delta(1)
    partial = measure([first], daily_loss.cached_cash_flows(previous))
    assert (partial.equity, partial.reason, partial.priced) == (None, "fill_price_unknown", {})
    state = daily_loss.observe(previous, partial, now=NOW + 1)
    assert daily_loss.cached_cash_flows(state) == {}

    second = Fill("second", "second", pair, "sell", Decimal(1), Decimal(15), NOW * 1000 + 1, order_coid=ORDER)
    complete = measure([first, second], daily_loss.cached_cash_flows(state))
    assert complete.equity == Decimal(125)
    assert sum(map(Decimal, complete.priced.values())) == Decimal(25)
    assert len(complete.priced) == 2
    assert measure([], complete.priced).equity == Decimal(125)


@pytest.mark.parametrize(("venue", "pair"), [("kraken", "BTCUSD"), ("coinbase", "BTC-USD")])
def test_a_different_fill_of_the_same_live_stop_cannot_price_a_missing_named_fill(home, venue, pair):
    identity = OwnershipIdentity(pack_id=PACK, venue=venue, pair=pair, mode="live")
    journal.append(
        {
            "ts": NOW,
            "kind": "tick",
            "venue": venue,
            "pack": PACK,
            "bar_ts": NOW * 1000,
            "detail": {
                "pair": pair,
                "mode": "live",
                "resolved_coid": ORDER,
                "stop_qty": "1",
                "stop_fill_ids": ["named-fill"],
            },
        }
    )

    def measure(fills):
        return daily_loss.measure(
            home,
            identity,
            ownership=OwnershipProjection(Decimal(0)),
            starting_cash=Decimal(100),
            fills=fills,
            candles=[SimpleNamespace(close=Decimal(10))],
            cached={},
            fee_bps=0,
            hold_coid=lambda _: "",
        )

    other = Fill("other-fill", "other-fill", pair, "sell", Decimal(1), Decimal(10), NOW * 1000, order_coid=ORDER)
    named = Fill("named-fill", "named-fill", pair, "sell", Decimal(1), Decimal(15), NOW * 1000 + 1, order_coid=ORDER)
    pending = measure([other])
    assert (pending.equity, pending.reason, pending.priced) == (None, "fill_price_unknown", {})
    assert measure([other, named]).equity == Decimal(115)


def test_live_stops_cannot_count_the_same_fill_twice_after_a_second_journal_row(home):
    venue, pair = "kraken", "BTCUSD"
    identity = OwnershipIdentity(pack_id=PACK, venue=venue, pair=pair, mode="live")
    fill = Fill("named", "named", pair, "sell", Decimal(1), Decimal(15), NOW * 1000, order_coid=ORDER)

    def append_stop(offset):
        journal.append(
            {
                "ts": NOW + offset,
                "kind": "tick",
                "venue": venue,
                "pack": PACK,
                "bar_ts": NOW * 1000,
                "detail": {
                    "pair": pair,
                    "mode": "live",
                    "resolved_coid": ORDER,
                    "stop_qty": "1",
                    "stop_fill_ids": ["named"],
                },
            }
        )

    def measure(cached):
        return daily_loss.measure(
            home,
            identity,
            ownership=OwnershipProjection(Decimal(0)),
            starting_cash=Decimal(100),
            fills=[fill],
            candles=[SimpleNamespace(close=Decimal(10))],
            cached=cached,
            fee_bps=0,
            hold_coid=lambda _: "",
        )

    append_stop(0)
    first = measure({})
    assert first.equity == Decimal(115)
    previous = daily_loss.observe(None, first, now=NOW)
    append_stop(1)
    duplicate = measure(daily_loss.cached_cash_flows(previous))
    assert (duplicate.equity, duplicate.reason, duplicate.priced) == (None, "fill_price_unknown", {})
    assert daily_loss.cached_cash_flows(daily_loss.observe(previous, duplicate, now=NOW + 1)) == {}


@pytest.mark.parametrize("repeated_row", [False, True])
def test_live_exit_cash_refuses_one_fill_claimed_by_two_orders(home, repeated_row):
    venue, pair = "kraken", "BTCUSD"
    identity = OwnershipIdentity(pack_id=PACK, venue=venue, pair=pair, mode="live")
    other = "other-recorded-sell"
    for offset, order in enumerate((ORDER, other)):
        journal.append(
            {
                "ts": NOW + offset,
                "kind": "tick",
                "venue": venue,
                "pack": PACK,
                "bar_ts": NOW * 1000,
                "detail": {"pair": pair, "mode": "live", "resolved_coid": order, "exit_qty": "1"},
            }
        )

    def measure(fills, cached=None):
        return daily_loss.measure(
            home,
            identity,
            ownership=OwnershipProjection(Decimal(0)),
            starting_cash=Decimal(100),
            fills=fills,
            candles=[SimpleNamespace(close=Decimal(10))],
            cached=cached or {},
            fee_bps=0,
            hold_coid=lambda _: "",
        )

    first = Fill("first", "first", pair, "sell", Decimal(1), Decimal(10), NOW * 1000, order_coid=ORDER)
    second = Fill("second", "second", pair, "sell", Decimal(1), Decimal(15), NOW * 1000 + 1, order_coid=other)
    complete = measure([first, second])
    assert complete.equity == Decimal(125)
    state = daily_loss.observe(None, complete, now=NOW)
    if repeated_row:
        duplicate = Fill("first", "first", pair, "sell", Decimal(1), Decimal(10), NOW * 1000, order_coid=other)
        ambiguous = [first, duplicate]
    else:
        ambiguous = [Fill("first", other, pair, "sell", Decimal(1), Decimal(10), NOW * 1000, order_coid=ORDER)]
    for previous in (None, state):
        pending = measure(ambiguous, daily_loss.cached_cash_flows(previous))
        assert (pending.equity, pending.reason, pending.priced) == (None, "fill_price_unknown", {})
        assert daily_loss.cached_cash_flows(daily_loss.observe(previous, pending, now=NOW + 1)) == {}
    assert measure([first, second]).equity == Decimal(125)
