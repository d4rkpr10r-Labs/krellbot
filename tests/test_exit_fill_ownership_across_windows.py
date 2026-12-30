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
def test_a_cached_exit_cannot_fund_another_order_in_a_later_window(home, venue, pair):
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
    partial = measure([first])
    assert partial.reason == "fill_price_unknown"
    state = daily_loss.observe(None, partial, now=NOW)
    cached = daily_loss.cached_cash_flows(state)
    assert len(cached) == 1
    duplicate = Fill("first", "first", pair, "sell", Decimal(1), Decimal(10), NOW * 1000, order_coid=other)
    conflict = measure([duplicate], cached)
    assert (conflict.equity, conflict.reason, conflict.priced) == (None, "fill_price_unknown", {})
    assert daily_loss.cached_cash_flows(daily_loss.observe(state, conflict, now=NOW + 1)) == {}
    assert measure([second], cached).equity == Decimal(125)
    assert measure([first, second]).equity == Decimal(125)
