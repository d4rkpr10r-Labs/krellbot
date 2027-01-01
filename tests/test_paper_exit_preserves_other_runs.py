"""A strategy's paper exit cannot cancel a different run's protection."""

from decimal import Decimal

import pytest

from krellbot.venues.paper import PaperVenue
from tests.test_close_position_sells_only_owned_qty import EXIT, EXTERNAL, _PaperMarket


@pytest.mark.parametrize("manual", [False, True])
@pytest.mark.parametrize("foreign_first", [False, True])
def test_sale_keeps_the_other_runs_stop_across_restart(home, manual, foreign_first):
    market = _PaperMarket(home)
    wallet = market.make_venue()
    wallet.place_stop("other", EXTERNAL, Decimal(4), pair=market.pair)
    if foreign_first:
        import json

        state = market._state()
        state["open_orders"].reverse()
        market._state_path().write_text(json.dumps(state), encoding="utf-8")
    if manual:
        assert market.close().code == "position_closed"
    else:
        assert market.tick(EXIT) == 0
    assert [qty for _, qty in market.exits()] == [market.qty]
    assert market.base_balance() == EXTERNAL
    assert market.owned() == 0
    assert market.resting_stops() == [EXTERNAL]
    remaining = market.make_venue().order_by_coid("other")
    assert (remaining.qty, remaining.stop_price) == (EXTERNAL, 4)


@pytest.mark.parametrize("manual", [False, True])
def test_no_execution_price_leaves_the_paper_stop_resting(home, monkeypatch, manual):
    market = _PaperMarket(home)
    monkeypatch.setattr(PaperVenue, "modeled_exit_price", lambda self, pair: None)
    if manual:
        assert not market.close().ok
    else:
        assert market.tick(EXIT) == 0
    assert market.exits() == []
    assert market.base_balance() == EXTERNAL + market.qty
    assert market.owned() == market.qty
    assert market.resting_stops() == [market.qty]


@pytest.mark.parametrize("manual", [False, True])
def test_sale_cannot_leave_another_stop_underfunded(home, manual):
    market = _PaperMarket(home)
    market.make_venue().place_stop("other", EXTERNAL + 1, Decimal(4), pair=market.pair)
    if manual:
        assert not market.close().ok
    else:
        assert market.tick(EXIT) == 0
    assert not market.exits()
    assert market.resting_stops() == [market.qty, EXTERNAL + 1]
    assert market.base_balance() == EXTERNAL + market.qty
    assert market.owned() == market.qty


@pytest.mark.parametrize("manual", [False, True])
def test_repaired_stop_known_only_to_the_outbox_can_be_retired(home, manual):
    import json

    from krellbot.storage.database import OperationalStore
    from krellbot.storage.outbox import Outbox
    from tests.test_close_position_sells_only_owned_qty import PACK, VERSION

    market = _PaperMarket(home)
    wallet = market.make_venue()
    wallet.cancel_stops(market.pair)
    store = OperationalStore(home / "ops.sqlite")
    store.connect()
    body = json.dumps(
        {
            "kind": "stop",
            "qty": "5",
            "stop": "6",
            "pair": market.pair,
            "pack_id": PACK,
            "pack_version": VERSION,
            "bar_ts": 1,
        }
    )
    Outbox(store).dispatch(
        "old-repair",
        body,
        lambda cid, _: wallet.place_stop(cid, market.qty, Decimal(6), pair=market.pair),
        mode="paper",
        venue=market.venue,
    )
    wallet.place_stop("other", EXTERNAL, Decimal(4), pair=market.pair)
    if manual:
        assert market.close().code == "position_closed"
    else:
        assert market.tick(EXIT) == 0
    assert market.resting_stops() == [EXTERNAL]
    assert market.base_balance() == EXTERNAL


def test_foreign_stop_filling_during_close_does_not_strand_an_unprotected_remainder(home, monkeypatch):
    import json

    market = _PaperMarket(home)
    market.make_venue().place_stop("other", Decimal(2), Decimal(4), pair=market.pair)
    state = market._state()
    state["open_orders"].reverse()
    market._state_path().write_text(json.dumps(state), encoding="utf-8")
    original = PaperVenue.snapshot
    reads = 0

    def snapshot(self):
        nonlocal reads
        reads += 1
        if reads == 2:
            self.record_stop_fill("other-sale", Decimal(2), Decimal(4), pair=market.pair, order_coid="other")
        return original(self)

    monkeypatch.setattr(PaperVenue, "snapshot", snapshot)
    assert not market.close().ok
    assert market.exits() == []
    assert market.resting_stops() == [market.qty]
    assert market.base_balance() == EXTERNAL + market.qty - 2
