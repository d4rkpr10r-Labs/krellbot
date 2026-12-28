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
