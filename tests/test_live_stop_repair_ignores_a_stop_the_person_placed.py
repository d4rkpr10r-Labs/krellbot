"""Manual stops are neither protection for the arm nor orders it can change."""

from copy import deepcopy

import pytest
import test_live_missing_stop_is_replaced_not_sold as repair
from fakes.fake_coinbase import order_record
from fakes.fake_kraken import order_info
from test_live_missing_stop_is_replaced_not_sold import _bars, _tick

live = repair.live


def _manual_stop(live):
    if live.venue == "kraken":
        row = order_info(
            vol="0.01",
            vol_exec="0",
            status="open",
            pair=live.pair,
            side="sell",
            ordertype="stop-loss",
            stopprice="5",
        )
        live.exchange.open_rows["manual"] = row
    else:
        row = order_record(
            client_order_id="manual",
            status="OPEN",
            filled_size="0",
            base_size="0.01",
            product_id=live.pair,
            side="SELL",
            stop_price="5",
        )
        live.exchange.order_rows.append(row)
    return row


def test_manual_stop_does_not_block_repair_or_trigger_a_second_repair(live):
    manual = deepcopy(_manual_stop(live))
    assert _tick(live, _bars("13")) == 0
    assert len(live.stop_coids()) == 1
    assert _tick(live, _bars("13", "13")) == 0
    assert len(live.stop_coids()) == 1
    assert live.sells() == []
    if live.venue == "kraken":
        assert live.exchange.open_rows["manual"] == manual
    else:
        assert manual in live.exchange.order_rows


def test_an_entry_child_already_protects_the_arm(live):
    entry = repair._coid(live.venue, live.pair, intent="entry", bar_ts=repair.ENTRY_BAR)
    row = _manual_stop(live)
    if live.venue == "kraken":
        row["refid"] = "parent"
        row["cl_ord_id"] = " "
        live.exchange.closed_rows["parent"] = order_info(
            vol=str(live.qty), vol_exec=str(live.qty), status="closed", pair=live.pair, cl_ord_id=entry
        )
    else:
        row["client_order_id"] = entry + "_stop"
    assert _tick(live, _bars("13")) == 0
    assert live.stop_coids() == []
    assert live.sells() == []


@pytest.mark.parametrize("live", ["kraken"], indirect=True)
def test_unreadable_stop_parent_holds_repair(live):
    _manual_stop(live)["refid"] = "missing"
    assert _tick(live, _bars("13")) == 0
    assert live.stop_coids() == []
    assert live.sells() == []
    assert repair._bar_record(live.home, 3 * repair.H)["intent_refused"] == "open_orders_unread"


def test_unreadable_side_never_justifies_a_replacement(live):
    row = _manual_stop(live)
    if live.venue == "kraken":
        del row["descr"]["type"]
    else:
        del row["side"]
    assert _tick(live, _bars("13")) == 0
    assert live.stop_coids() == []
    assert live.sells() == []
    assert repair._bar_record(live.home, 3 * repair.H)["intent_refused"] == "open_orders_unread"


@pytest.mark.parametrize("live", ["coinbase"], indirect=True)
def test_unreadable_client_reference_cannot_prove_a_manual_stop(live):
    _manual_stop(live)["client_order_id"] = None
    assert _tick(live, _bars("13")) == 0
    assert live.stop_coids() == []
    assert live.sells() == []
    assert repair._bar_record(live.home, 3 * repair.H)["intent_refused"] == "open_orders_unread"


@pytest.mark.parametrize("live", ["kraken"], indirect=True)
def test_a_disappearing_child_holds_repair(live, monkeypatch):
    _manual_stop(live)
    venue = live.make_venue()
    original = live.exchange.post

    def lose_child(url, form, headers):
        # Balance immediately precedes OpenOrders in a snapshot. Only the
        # separate ownership read sees the stop leave the book.
        if url.endswith("/OpenOrders") and not live.exchange.calls[-1].url.endswith("/Balance"):
            live.exchange.open_rows.clear()
        return original(url, form, headers)

    monkeypatch.setattr(live.exchange, "post", lose_child)
    assert _tick(live, _bars("13"), venue) == 0
    assert live.stop_coids() == []
    assert live.sells() == []
    assert repair._bar_record(live.home, 3 * repair.H)["intent_refused"] == "open_orders_unread"
