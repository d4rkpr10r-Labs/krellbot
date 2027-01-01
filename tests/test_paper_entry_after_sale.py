"""Historical fills cannot acknowledge a new protected paper position."""

import json
from decimal import Decimal

import pytest

from krellbot.run import _dispatch_place
from tests.test_paper_pair_cursors import PAIRS, Reader, bar, venue_at


def closed(home):
    pair = PAIRS[0]
    reader = Reader({market: [bar(100)] for market in PAIRS})
    wallet = venue_at(home, reader)
    wallet.place_entry_with_stop("prior", Decimal(5), Decimal(8), pair=pair)
    wallet.place_exit("sold", Decimal(5), pair=pair)
    return reader, home / "run/paper-kraken.json"


@pytest.mark.parametrize("coid", ["prior", "sold"])
@pytest.mark.parametrize("pair", PAIRS)
def test_closed_order_cannot_supply_a_buy_or_stop(tmp_path, coid, pair):
    reader, path = closed(tmp_path)
    before = path.read_bytes()
    wallet = venue_at(tmp_path, reader)
    with pytest.raises(ValueError, match="already recorded"):
        wallet.place_entry_with_stop(coid, Decimal(50), Decimal(9), pair=pair)
    assert path.read_bytes() == before
    assert wallet.owned_qty(pair) == 0
    assert wallet.resting_stop(pair) is None
    assert wallet.order_outcome(coid, pair=PAIRS[0]).filled_qty == 5
    wallet.place_entry_with_stop("fresh", Decimal(10), Decimal(8), pair=pair)
    assert wallet.owned_qty(pair) == 10
    assert wallet.resting_stop(pair) == 8


def test_empty_outbox_cannot_confirm_an_old_buy_with_new_terms(tmp_path):
    _, path = closed(tmp_path)
    before = path.read_bytes()

    def unavailable(*args):
        pytest.fail("a historical ID requires no market reads")

    wallet = venue_at(tmp_path, unavailable, unavailable)

    def dispatch():
        return _dispatch_place(
            home=tmp_path,
            mode="paper",
            venue="kraken",
            coid="prior",
            body=json.dumps({"kind": "entry", "pair": PAIRS[0], "qty": "50", "stop": "9"}),
            venue_obj=wallet,
        )

    with pytest.raises(ValueError, match="already recorded"):
        dispatch()
    assert dispatch() == ("needs_reconcile", None)
    assert path.read_bytes() == before


def test_resting_order_receipt_is_specific_to_its_market(tmp_path):
    reader, path = closed(tmp_path)
    wallet = venue_at(tmp_path, reader)
    wallet.place_entry_with_stop("fresh", Decimal(10), Decimal(8), pair=PAIRS[0])
    before = path.read_bytes()
    with pytest.raises(ValueError, match="another market"):
        wallet.place_entry_with_stop("fresh", Decimal(50), Decimal(9), pair=PAIRS[1])
    receipt = wallet.place_entry_with_stop("fresh", Decimal(50), Decimal(9), pair=PAIRS[0])
    assert (receipt.pair, receipt.qty, receipt.stop_price) == (PAIRS[0], 10, 8)
    assert path.read_bytes() == before


def test_fired_repair_id_cannot_authorize_another_buy(tmp_path):
    pair = PAIRS[0]
    reader = Reader({pair: [bar(100)]})
    wallet = venue_at(tmp_path, reader)
    wallet.place_entry_with_stop("buy", Decimal(5), Decimal(8), pair=pair)
    wallet.cancel_stops(pair)
    wallet.place_stop("repair", Decimal(5), Decimal(8), pair=pair)
    reader.bars[pair] = [bar(200, low="7"), bar(100)]
    assert wallet.order_outcome("repair", pair=pair).filled_qty == 5
    path = tmp_path / "run/paper-kraken.json"
    before = path.read_bytes()

    def unavailable(*args):
        pytest.fail("a fired stop requires no price or rule reads")

    wallet = venue_at(tmp_path, unavailable, unavailable)
    with wallet.entry_prices("repair", pair):
        assert not wallet.entry_rule_refused("repair", Decimal(10), Decimal(8), pair=pair)
        with pytest.raises(ValueError, match="already recorded"):
            wallet.place_entry_with_stop("repair", Decimal(10), Decimal(8), pair=pair)
    assert wallet.owned_qty(pair) == 0
    assert path.read_bytes() == before


def test_replay_after_attached_stop_fires_credits_nothing(tmp_path):
    pair = PAIRS[0]
    reader = Reader({pair: [bar(100)]})
    wallet = venue_at(tmp_path, reader)
    wallet.place_entry_with_stop("buy", Decimal(5), Decimal(8), pair=pair)
    reader.bars[pair] = [bar(200, low="7"), bar(100)]
    assert wallet.snapshot().open_orders == []
    path = tmp_path / "run/paper-kraken.json"
    before = path.read_bytes()
    wallet = venue_at(tmp_path, reader)
    replay = wallet.place_entry_with_stop("buy", Decimal(50), Decimal(9), pair=pair)
    assert replay.filled_qty == 0
    assert replay.stop_price is None
    assert wallet.owned_qty(pair) == 0
    assert wallet.order_outcome("buy", pair=pair).filled_qty == 5
    assert path.read_bytes() == before
