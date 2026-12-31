"""Offline Coinbase order books. A malformed trigger is never a price."""

from decimal import Decimal

import pytest
import test_live_snapshot_never_reads_a_partial_reply_as_empty as market

from krellbot import run

live_home = market.live_home


def _beside_hand_stop(trigger, first):
    book = market._book("OPEN")
    book.totals[market.C_BASE] += Decimal(40)
    row = market._hand_stop()
    row["order_configuration"]["stop_limit_stop_limit_gtc"]["stop_price"] = trigger
    book.rows.insert(0 if first else len(book.rows), row)
    return book


@pytest.mark.parametrize("trigger", ["NaN", "sNaN", "-Infinity", "Infinity", "0", "-1", "bad", None])
@pytest.mark.parametrize("first", [True, False])
def test_bad_trigger_preserves_identity_and_holds_raise_without_aborting_tick(live_home, trigger, first):
    book = _beside_hand_stop(trigger, first)
    market._arm_live(live_home, book, rules=market.C_ALWAYS)
    detail = market._book_tick(live_home, book, market.C_FLAT)
    assert detail["intent_refused"] == run.OPEN_ORDERS_UNREAD
    assert Decimal(detail["owned_qty_after"]) == market.QTY
    assert book.sent() == []
    truth = book.adapter().snapshot()
    assert [o.coid for o in truth.open_orders] == [market.C_ENTRY + "_stop"]
    assert [(o.coid, o.pair) for o in truth.unread] == [("my-own-stop", market.C_PAIR)]


@pytest.mark.parametrize("way", ["exit", "close"])
def test_bad_manual_stop_cannot_block_the_arms_own_exit(live_home, way):
    book = _beside_hand_stop("NaN", True)
    market._arm_live(live_home, book)
    if way == "exit":
        detail = market._book_tick(live_home, book, market.EXIT)
        assert (detail["reason"], detail["intent_refused"]) == ("exit", None)
    else:
        result = market._close(live_home, book, book.adapter())
        assert (result.ok, result.requested_qty) == (True, market.QTY)
    assert book.sent() == [("cancel", [f"order-{market.C_ENTRY}_stop"]), ("sell", market.QTY)]
    assert book.totals[market.C_BASE] == book.held(market.C_BASE) == Decimal(40)


@pytest.mark.parametrize("way", ["exit", "close"])
def test_unreadable_own_stop_does_not_authorize_a_second_sale(live_home, way):
    book = market._book("OPEN", stop="NaN")
    market._arm_live(live_home, book)
    if way == "exit":
        detail = market._book_tick(live_home, book, market.EXIT)
        assert (detail["reason"], detail["intent_refused"]) == ("exit", run.STOP_CANCEL_FAILED)
        assert Decimal(detail["owned_qty_after"]) == market.QTY
    else:
        result = market._close(live_home, book, book.adapter())
        assert (result.ok, result.code) == (False, run.STOP_CANCEL_FAILED)
    assert book.sent() == []
    assert book.totals[market.C_BASE] == market.QTY


def test_readable_manual_stop_still_allows_a_linked_raise(live_home):
    book = _beside_hand_stop("5", True)
    market._arm_live(live_home, book, rules=market.C_ALWAYS)
    market._book_tick(live_home, book, market.C_FLAT)
    assert book.sent() == [("edit", Decimal(market.C_ALWAYS_STOP))]
