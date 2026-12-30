"""A corrected sale price cannot reconstruct the opening equity or low kept by an old build."""

from decimal import Decimal
from types import SimpleNamespace

import pytest

from krellbot import journal
from krellbot.run import daily_loss
from krellbot.run.reconcile import OwnershipIdentity, OwnershipProjection
from krellbot.venues.base import Fill


@pytest.mark.parametrize("venue,pair", [("kraken", "BTCUSD"), ("coinbase", "BTC-USD")])
@pytest.mark.parametrize("partial_first", [False, True])
def test_repriced_sale_leaves_legacy_daily_marks_unreliable_until_a_new_day(home, venue, pair, partial_first):
    now = 1_800_000_000
    identity = OwnershipIdentity(pack_id="starter", venue=venue, pair=pair, mode="live")
    journal.append(
        {
            "ts": now,
            "kind": "tick",
            "venue": venue,
            "pack": "starter",
            "bar_ts": now * 1000,
            "detail": {"pair": pair, "mode": "live", "resolved_coid": "sale", "exit_qty": "2"},
        }
    )
    [(key, _)] = daily_loss.attributed_records(home, identity)
    # A legacy opening equity of 130 extrapolated one fill at 10 to both units.
    # Correct proceeds were 25. A later drop to 131 breaches a 2-unit limit.
    state = {
        "day": daily_loss.utc_day(now),
        "day_open": "130",
        "day_low": "130",
        "cash_flows": {key.removeprefix("whole-sells:"): "20"},
    }
    fills = [
        Fill(name, name, pair, "sell", Decimal(1), Decimal(price), now * 1000, order_coid="sale")
        for name, price in [("first", 10), ("second", 15)]
    ]

    def tick(previous, visible, when, close):
        measured = daily_loss.measure(
            home,
            identity,
            ownership=OwnershipProjection(Decimal(1)),
            starting_cash=Decimal(100),
            fills=visible,
            candles=[SimpleNamespace(close=Decimal(close))],
            cached=daily_loss.cached_cash_flows(previous),
            fee_bps=0,
            hold_coid=lambda _: "",
        )
        daily_loss.write_states(home, venue, {"arm": daily_loss.observe(previous, measured, now=when)})
        return daily_loss.read_states(home, venue)["arm"]

    if partial_first:
        state = tick(state, fills[:1], now, 10)
        assert state["equity"] is None
    state = tick(state, fills, now + 1, 10)
    assert Decimal(state["equity"]) == 135
    state = tick(state, [], now + 2, 6)
    assert Decimal(state["equity"]) == 131
    assert daily_loss.assess(Decimal(2), Decimal(100), state, now=now + 2) == (
        "loss_limit_unavailable",
        "legacy_sale_basis",
    )
    tripped = tick(state, [], now + 3, 2)
    assert daily_loss.assess(Decimal(2), Decimal(100), tripped, now=now + 3) == ("daily_loss_limit", None)
    assert daily_loss.assess(None, Decimal(100), state, now=now + 2) == (None, None)

    tomorrow = now + 86400
    fresh = tick(tripped, [], tomorrow, 6)
    assert fresh["day_open"] == fresh["day_low"] == "131"
    assert daily_loss.assess(Decimal(2), Decimal(100), fresh, now=tomorrow) == (None, None)
