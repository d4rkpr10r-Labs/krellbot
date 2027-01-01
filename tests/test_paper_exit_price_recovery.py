"""An unusable mark cannot consume a paper position or its protective stop."""

from decimal import Decimal

import pytest

from krellbot.pack.model import Candle
from tests.test_paper_pair_cursors import PAIRS, Reader, bar, saved, venue_at


@pytest.mark.parametrize("close", ["0", "-1", "NaN", "Infinity", "0.0001", "1e100"])
def test_bad_exit_mark_preserves_protection_until_a_usable_price_returns(tmp_path, close):
    pair = PAIRS[0]
    reader = Reader({pair: [bar(100)]})
    venue = venue_at(tmp_path, reader)
    venue.place_entry_with_stop("buy", Decimal(5), Decimal(8), pair=pair)
    path = tmp_path / "run/paper-kraken.json"
    before = path.read_bytes()

    mark = Decimal(close)
    reader.bars[pair] = [Candle(200, mark, mark, mark, mark, Decimal(100))]
    with pytest.raises(ValueError, match="no candle available to price exit"):
        venue.place_exit("exit", Decimal(5), pair=pair)
    assert venue.modeled_exit_price(pair) is None
    assert path.read_bytes() == before
    assert venue.owned_qty(pair) == 5
    assert venue.resting_stop(pair) == 8

    reader.bars[pair] = [bar(200)]
    assert venue.modeled_exit_price(pair) == Decimal("9.9950")
    venue.place_exit("exit", Decimal(5), pair=pair)
    state = saved(tmp_path)
    assert Decimal(state["balances"]["ADA"]) == 0
    assert not state["open_orders"]
    assert [(f["coid"], f["side"]) for f in state["recent_fills"]] == [("buy", "buy"), ("exit", "sell")]
