"""The first resting paper stop cannot cancel a different run's protection."""

from decimal import Decimal

import pytest

from krellbot.venues.paper import PaperVenue, PaperWalletUnreadable
from tests.test_paper_pair_cursors import PAIRS, Reader, bar, rules, saved, venue_at

PAIR = PAIRS[0]


def two_runs(home):
    reader = Reader({PAIR: [bar(100)]})
    venue = venue_at(home, reader)
    venue.place_entry_with_stop("first", Decimal(10), Decimal(8), pair=PAIR)
    venue.place_entry_with_stop("second", Decimal(5), Decimal(6), pair=PAIR)
    return reader


@pytest.mark.parametrize("forming", [False, True])
@pytest.mark.parametrize("same_bar", [False, True])
def test_only_triggered_stops_sell_once_across_restart(tmp_path, forming, same_bar):
    reader = two_runs(tmp_path)

    def reopen():
        return PaperVenue(
            "kraken",
            rules_provider=rules,
            candle_reader=reader,
            home=tmp_path,
            clock=lambda: 1,
            timeframe_for_pair=(lambda _: "1h") if forming else None,
        )

    reader.bars[PAIR] = [bar(200, "5" if same_bar else "7")]
    wallet = reopen()
    wallet.snapshot()
    if not same_bar:
        assert wallet.owned_qty(PAIR) == 5
        assert wallet.resting_stop(PAIR) == 6
        assert wallet.order_by_coid("second").qty == 5
        assert reopen().resting_stop(PAIR) == 6
        reader.bars[PAIR].append(bar(300, "5"))
    wallet = reopen()
    wallet.snapshot()
    assert wallet.owned_qty(PAIR) == 0
    assert wallet.resting_stop(PAIR) is None
    assert reopen().snapshot() == wallet.snapshot()
    state = saved(tmp_path)
    sales = [row for row in state["recent_fills"] if row["side"] == "sell"]
    assert [(s["order_coid"], Decimal(s["qty"]), Decimal(s["stop_price"])) for s in sales] == [
        ("first", 10, 8),
        ("second", 5, 6),
    ]
    assert [s["id"] for s in sales] == ["stop-ADAUSD-200", "stop-ADAUSD-200-2" if same_bar else "stop-ADAUSD-300"]
    assert state["last_applied_ts_by_pair"][PAIR] == (100 if forming else 200 if same_bar else 300)


@pytest.mark.parametrize(
    "damage",
    [
        {"coid": "first"},
        {"coid": ""},
        {"side": "buy"},
        {"qty": "6"},
        {"qty": "5.0000000000000000000000000001"},
        {"qty": "1e1000000"},
    ],
)
def test_ambiguous_or_overcommitted_stops_refuse_before_a_sale(tmp_path, damage):
    import json

    reader = two_runs(tmp_path)
    state = saved(tmp_path)
    state["open_orders"][1].update(damage)
    path = tmp_path / "run/paper-kraken.json"
    before = json.dumps(state).encode()
    path.write_bytes(before)
    reader.bars[PAIR] = [bar(200, "5")]
    wallet = venue_at(tmp_path, reader)
    with pytest.raises(PaperWalletUnreadable):
        wallet.snapshot()
    assert path.read_bytes() == before
    assert wallet.owned_qty(PAIR) == 15


def test_a_later_stop_is_only_checked_after_the_first_fires(tmp_path):
    reader = two_runs(tmp_path)
    venue = venue_at(tmp_path, reader)
    venue.raise_stop(PAIR, Decimal(9), coid="second")
    reader.bars[PAIR] = [bar(200, "8.5")]
    assert len(venue.snapshot().open_orders) == 2
    assert venue.owned_qty(PAIR) == 15
    reader.bars[PAIR].append(bar(300, "7"))
    sales = [f for f in venue.snapshot().recent_fills if f.side == "sell"]
    assert [(f.order_coid, f.qty) for f in sales] == [("first", 10), ("second", 5)]


@pytest.mark.parametrize("order_id,qty", [("first", 5), ("second", 4)])
def test_stale_or_partial_execution_cannot_take_the_remaining_stop(tmp_path, order_id, qty):
    reader = two_runs(tmp_path)
    reader.bars[PAIR] = [bar(200, "7")]
    venue = venue_at(tmp_path, reader)
    venue.snapshot()
    path = tmp_path / "run/paper-kraken.json"
    before = path.read_bytes()
    with pytest.raises(PaperWalletUnreadable):
        venue.record_stop_fill("wrong", Decimal(qty), Decimal(5), pair=PAIR, order_coid=order_id)
    assert venue.owned_qty(PAIR) == 5
    assert venue.resting_stop(PAIR) == 6
    assert path.read_bytes() == before
