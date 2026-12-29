"""Disagreeing reports for one sell must not choose the last price in the window."""

from decimal import Decimal
from types import SimpleNamespace

import pytest

from krellbot import journal
from krellbot.run import daily_loss
from krellbot.run.reconcile import OwnershipIdentity, OwnershipProjection
from krellbot.venues.base import Fill


@pytest.mark.parametrize(("venue", "pair"), [("kraken", "BTCUSD"), ("coinbase", "BTC-USD")])
@pytest.mark.parametrize("kind", ["exit", "stop", "pending"])
def test_conflicting_sell_reports_hold_entries_until_the_fill_is_clear(home, venue, pair, kind):
    now = 1800000000
    identity = OwnershipIdentity(pack_id="limit", venue=venue, pair=pair, mode="live")
    pending = kind == "pending"
    if not pending:
        detail = {"pair": pair, "mode": "live", "resolved_coid": "order", kind + "_qty": "1"}
        if kind == "stop":
            detail["stop_fill_ids"] = ["one"]
        journal.append(
            {"ts": now, "kind": "tick", "venue": venue, "pack": "limit", "bar_ts": now * 1000, "detail": detail}
        )

    def report(price, qty="1", market=pair):
        return Fill("one", "one", market, "sell", Decimal(qty), Decimal(price), now * 1000, order_coid="order")

    def measure(rows, state=None):
        return daily_loss.measure(
            home,
            identity,
            ownership=OwnershipProjection(Decimal(int(pending))),
            starting_cash=Decimal(100),
            fills=rows,
            candles=[SimpleNamespace(close=Decimal(10))],
            cached=daily_loss.cached_cash_flows(state),
            fee_bps=0,
            hold_coid=lambda _: "",
            stop_fill_ids=["one"] if pending else [],
            stop_fill_qty=Decimal(int(pending)),
        )

    first = report("10")
    clean = measure([first, report("10.00"), report("999", market="other")])
    assert clean.equity == Decimal(110)
    saved = daily_loss.observe(None, clean, now=now)
    for second in (report("99"), report("10", "2")):
        for rows in ([first, second], [second, first]):
            for prior in (None, saved):
                conflict = measure(rows, prior)
                assert (conflict.equity, conflict.reason, conflict.priced) == (None, "fill_price_unknown", {})
                blocked = daily_loss.observe(prior, conflict, now=now + 1)
                assert not daily_loss.cached_cash_flows(blocked)
                assert daily_loss.assess(Decimal(2), Decimal(100), blocked, now=now + 1) == (
                    "loss_limit_unavailable",
                    "fill_price_unknown",
                )
                assert measure([first], blocked).equity == Decimal(110)


def test_disagreement_on_net_cash_or_managed_quantity_is_a_conflict_even_at_the_same_price():
    def exact(cash, managed):
        return SimpleNamespace(
            pair="BTCUSD", id="sale", side="sell", qty="1", price="10", cash_delta=cash, managed_qty=managed
        )

    first = exact("9.90", "1")
    assert daily_loss._disputed_sell_ids("BTCUSD", [first, exact("9.9", "1.0")]) == set()
    assert daily_loss._disputed_sell_ids("BTCUSD", [first, exact("9.8", "1")]) == {"sale"}
    assert daily_loss._disputed_sell_ids("BTCUSD", [first, exact("9.90", "0.5")]) == {"sale"}
