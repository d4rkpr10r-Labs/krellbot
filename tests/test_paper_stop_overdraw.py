"""A triggered paper stop cannot sell more than its own market's base balance."""

from decimal import Decimal

import pytest

from krellbot.venues.paper import PaperWalletUnreadable
from tests.test_paper_pair_cursors import PAIRS, Reader, bar, saved, venue_at


@pytest.mark.parametrize("quantity", ["6", "5.000001"])
def test_stop_overdraw_is_refused_before_lot_rounding_or_wallet_changes(tmp_path, quantity):
    pair, other = PAIRS
    reader = Reader({pair: [bar(100)], other: [bar(100)]})
    venue = venue_at(tmp_path, reader)
    venue.place_entry_with_stop("held", Decimal(5), Decimal(8), pair=pair)
    venue.place_entry_with_stop("other", Decimal(10), Decimal(8), pair=other)
    path = tmp_path / "run/paper-kraken.json"
    before = path.read_bytes()
    with pytest.raises(PaperWalletUnreadable):
        venue.record_stop_fill("oversized", Decimal(quantity), Decimal(7), pair=pair, order_coid="held")
    assert path.read_bytes() == before
    assert venue.owned_qty(pair) == 5
    assert venue.owned_qty(other) == 10
    assert venue.resting_stop(pair) == 8

    reader.bars[pair] = [bar(200, "7")]
    venue.snapshot()
    venue_at(tmp_path, reader).snapshot()
    state = saved(tmp_path)
    assert Decimal(state["balances"]["ADA"]) == 0
    assert [f["order_coid"] for f in state["recent_fills"] if f["side"] == "sell"] == ["held"]
    assert [o["pair"] for o in state["open_orders"]] == [other]


def test_unfunded_saved_stop_cannot_consume_the_trigger_bar(tmp_path):
    pair = PAIRS[0]
    reader = Reader({pair: [bar(100)]})
    venue = venue_at(tmp_path, reader)
    venue.place_stop("repair", Decimal(5), Decimal(8), pair=pair)
    path = tmp_path / "run/paper-kraken.json"
    before = path.read_bytes()
    reader.bars[pair] = [bar(200, "7")]
    with pytest.raises(PaperWalletUnreadable):
        venue_at(tmp_path, reader).snapshot()
    assert path.read_bytes() == before
