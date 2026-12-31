"""An invalid paper sale cannot spend another market's holdings or remove protection."""

from decimal import Decimal

import pytest

from krellbot.venues.base import VenueRejectedError
from tests.test_paper_pair_cursors import PAIRS, Reader, bar, saved, venue_at


@pytest.mark.parametrize(
    "quantity,reason",
    [
        ("0", "order_minimum_not_met"),
        ("0.000001", "order_minimum_not_met"),
        ("-1", "order_minimum_not_met"),
        ("NaN", "order_minimum_not_met"),
        ("Infinity", "order_minimum_not_met"),
        ("5.000001", "insufficient_funds"),
        ("6", "insufficient_funds"),
    ],
)
def test_paper_exit_refusal_keeps_wallet_and_stops_until_valid_exit(tmp_path, quantity, reason):
    pair, other = PAIRS
    reader = Reader({pair: [bar(100)], other: [bar(100)]})
    venue = venue_at(tmp_path, reader)
    venue.place_entry_with_stop("first", Decimal(5), Decimal(8), pair=pair)
    venue.place_entry_with_stop("other", Decimal(10), Decimal(8), pair=other)
    path = tmp_path / "run/paper-kraken.json"
    before = path.read_bytes()
    truth = venue.snapshot()
    with pytest.raises(VenueRejectedError) as refusal:
        venue.place_exit("invalid", Decimal(quantity), pair=pair)
    assert refusal.value.code == reason
    assert venue.snapshot() == truth
    assert path.read_bytes() == before

    venue.place_exit("valid", Decimal(5), pair=pair)
    state = saved(tmp_path)
    assert Decimal(state["balances"]["ADA"]) == 0
    assert Decimal(state["balances"]["SUI"]) == 10
    assert [f["coid"] for f in state["recent_fills"] if f["side"] == "sell"] == ["valid"]
    assert [order["pair"] for order in state["open_orders"]] == [other]


@pytest.mark.parametrize(
    "sale,reason", [("0.000001", "profit_price_not_met"), ("2", "protection_mismatch"), ("5", "protection_mismatch")]
)
def test_profit_exit_cannot_leave_a_stop_larger_than_remaining_holdings(tmp_path, sale, reason):
    from krellbot.execution.ladder import Ladder
    from krellbot.execution.recurring import Installment

    pair = PAIRS[0]
    venue = venue_at(tmp_path, Reader({pair: [bar(100)]}))
    venue.place_entry_with_stop("first", Decimal(5), Decimal(8), pair=pair)
    held = Decimal(5 if reason == "profit_price_not_met" else 4)
    venue._state["balances"]["ADA"] = held
    venue._persist()
    path = tmp_path / "run/paper-kraken.json"
    before = path.read_bytes()
    ladder = Ladder(
        level=0, count=2, average=Decimal(9), completed=0, peak=Decimal(10), targets=[1], sell=Decimal(sale)
    )
    order = Installment(
        "arm",
        pair,
        Decimal(5),
        0,
        1,
        1,
        0,
        Decimal(100),
        Decimal(50),
        Decimal(0),
        "profit_pending",
        ladder,
        "first",
        "profit",
    )
    with pytest.raises(VenueRejectedError) as refusal:
        venue.place_exit("profit", Decimal(sale), pair=pair, order=order)
    assert refusal.value.code == order.reason == reason
    assert ladder.completed == 0
    assert ladder.filled == []
    assert path.read_bytes() == before
    assert venue.owned_qty(pair) == held
    assert venue.resting_stop(pair) == 8
