"""An old paper exit must not sell a later position, even without its Outbox."""

import json
from decimal import Decimal

import pytest

from krellbot.venues.paper import PaperWalletUnreadable
from tests.test_paper_pair_cursors import PAIRS, Reader, bar, venue_at


def rebought(home):
    pair = PAIRS[0]
    reader = Reader({market: [bar(100)] for market in PAIRS})
    venue = venue_at(home, reader)
    venue.place_entry_with_stop("first", Decimal(5), Decimal(8), pair=pair)
    venue.place_exit("sold", Decimal(5), pair=pair)
    venue.place_entry_with_stop("second", Decimal(10), Decimal(8), pair=pair)
    return venue, reader, home / "run/paper-kraken.json"


@pytest.mark.parametrize("restart", [False, True])
@pytest.mark.parametrize("quantity", ["5", "10"])
def test_repeated_exit_never_consumes_a_later_position(tmp_path, restart, quantity):
    pair = PAIRS[0]
    venue, reader, path = rebought(tmp_path)
    if restart:
        venue = venue_at(tmp_path, reader)
    before = path.read_bytes()
    truth = venue.snapshot()
    with pytest.raises(ValueError, match="already recorded"):
        venue.place_exit("sold", Decimal(quantity), pair=pair)
    assert path.read_bytes() == before
    assert venue.snapshot() == truth
    assert venue.owned_qty(pair) == 10
    assert venue.resting_stop(pair) == 8
    outcome = venue.order_outcome("sold", pair=pair)
    assert (outcome.filled_qty, outcome.fill_ids) == (Decimal(5), ("sold",))
    venue.place_exit("new-sale", Decimal(10), pair=pair)
    assert venue.owned_qty(pair) == 0


def test_exit_lookup_is_scoped_to_market_and_side(tmp_path):
    venue, _, _ = rebought(tmp_path)
    other = PAIRS[1]
    venue.place_entry_with_stop("other", Decimal(5), Decimal(8), pair=other)
    venue.place_exit("sold", Decimal(5), pair=other)
    assert venue.owned_qty(other) == 0
    assert venue.owned_qty(PAIRS[0]) == 10
    venue.place_exit("second", Decimal(10), pair=PAIRS[0])
    assert venue.owned_qty(PAIRS[0]) == 0


@pytest.mark.parametrize(
    "damage", ["container", "row", "coid", "missing_ids", "blank_ids", "padded_market", "side", "pair"]
)
def test_uncertain_sale_history_never_authorizes_another_exit(tmp_path, damage):
    _, reader, path = rebought(tmp_path)
    state = json.loads(path.read_bytes())
    if damage == "container":
        state["recent_fills"] = {}
    elif damage == "row":
        state["recent_fills"][1] = None
    elif damage == "missing_ids":
        del state["recent_fills"][1]["id"], state["recent_fills"][1]["coid"]
    elif damage == "blank_ids":
        state["recent_fills"][1].update(id="", coid=" ")
    elif damage == "padded_market":
        state["recent_fills"][1]["pair"] = f" {PAIRS[0]} "
    else:
        del state["recent_fills"][1][damage]
    damaged = json.dumps(state).encode()
    path.write_bytes(damaged)
    venue = venue_at(tmp_path, reader)
    with pytest.raises(PaperWalletUnreadable):
        venue.place_exit("sold", Decimal(5), pair=PAIRS[0])
    assert path.read_bytes() == damaged
    assert venue.owned_qty(PAIRS[0]) == 10
    assert venue.resting_stop(PAIRS[0]) == 8


def test_empty_outbox_cannot_sell_a_reopened_position(tmp_path):
    from krellbot.run import _dispatch_place

    venue, _, path = rebought(tmp_path)
    before = path.read_bytes()

    def dispatch():
        return _dispatch_place(
            home=tmp_path,
            mode="paper",
            venue="kraken",
            coid="sold",
            body=json.dumps({"kind": "exit", "qty": "5", "pair": PAIRS[0]}),
            venue_obj=venue,
        )

    with pytest.raises(ValueError, match="already recorded"):
        dispatch()
    assert dispatch() == ("needs_reconcile", None)
    assert path.read_bytes() == before
    assert venue.owned_qty(PAIRS[0]) == 10
    assert venue.resting_stop(PAIRS[0]) == 8
