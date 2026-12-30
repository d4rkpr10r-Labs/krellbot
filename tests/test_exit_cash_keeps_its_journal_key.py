"""Persisting fill attribution must not change the cash ledger's record keys."""

from decimal import Decimal
from types import SimpleNamespace

import pytest

from krellbot import journal
from krellbot.run import daily_loss
from krellbot.run.reconcile import OwnershipIdentity, OwnershipProjection
from krellbot.venues.base import Fill


@pytest.mark.parametrize("venue,pair", [("kraken", "BTCUSD"), ("coinbase", "BTC-USD")])
def test_reload_requires_valid_fill_evidence_for_the_original_sale_key(home, venue, pair):
    now = 1_800_000_000
    identity = OwnershipIdentity(pack_id="starter", venue=venue, pair=pair, mode="live")
    journal.append(
        {
            "ts": now,
            "kind": "tick",
            "venue": venue,
            "pack": "starter",
            "bar_ts": now * 1000,
            "detail": {"pair": pair, "mode": "live", "resolved_coid": "sale", "exit_qty": "1"},
        }
    )
    [(key, _)] = daily_loss.attributed_records(home, identity)
    fill = Fill("trade", "trade", pair, "sell", Decimal(1), Decimal(10), now * 1000, order_coid="sale")

    def measure(fills, previous):
        return daily_loss.measure(
            home,
            identity,
            ownership=OwnershipProjection(Decimal(0)),
            starting_cash=Decimal(100),
            fills=fills,
            candles=[SimpleNamespace(close=Decimal(10))],
            cached=daily_loss.cached_cash_flows(previous),
            fee_bps=0,
            hold_coid=lambda _: "",
        )

    result = measure([fill], None)
    assert result.priced == {key: "10"}
    daily_loss.write_states(home, venue, {"arm": daily_loss.observe(None, result, now=now)})
    saved = daily_loss.read_states(home, venue)["arm"]
    assert saved["cash_flows"] == {key: "10"}
    assert measure([], saved).equity == Decimal(110)
    for evidence in (None, {}, {key: []}, {key: ["broken"]}, {key: [None]}):
        damaged = {**saved, "exit_sources": evidence}
        pending = measure([], damaged)
        assert (pending.equity, pending.reason) == (None, "fill_price_unknown")
        held = daily_loss.observe(damaged, pending, now=now + 1)
        assert held["cash_flows"] == {}
        assert "exit_sources" not in held
        assert measure([fill], held).equity == Decimal(110)
