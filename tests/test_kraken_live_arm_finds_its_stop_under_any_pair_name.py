"""A Kraken key and its order altname must protect the same inventory."""

from decimal import Decimal
from http.client import IncompleteRead
from types import SimpleNamespace

import pytest
import test_kraken_stop_fill_attribution_uses_asset_pair_key as market
from test_kraken_live_arm_reads_balances_under_kraken_asset_codes import funded  # noqa: F401

from krellbot import run


@pytest.fixture
def listed(funded):  # noqa: F811
    row = funded.transport.orders[market.STOP_TXID]
    row["descr"]["pair"] = "XBTUSD" if market.PAIR == market.KEY else market.KEY
    return funded


def writes(arm):
    return [call for call in arm.transport.calls if call.url.endswith(("/CancelOrder", "/AmendOrder", "/AddOrder"))][1:]


@pytest.mark.parametrize("close", [False, True])
def test_cancel_linked_alias_before_only_one_sale(listed, close):
    if close:
        market._close(listed)
    else:
        listed.tick(market._bars("8"))
    cancel, sell = writes(listed)
    assert cancel.url.endswith("/CancelOrder")
    assert cancel.form["txid"] == market.STOP_TXID
    assert sell.url.endswith("/AddOrder")
    assert listed.sells() == [listed.qty]


def test_resting_alias_never_repaired_or_sold(listed):
    listed.tick(market._bars("13"))
    assert all(call.url.endswith("/AmendOrder") for call in writes(listed))
    assert listed.sells() == []


def test_linked_raise_only_amends_own_alias(listed):
    venue = listed.venue()
    venue.raise_linked_stop(market.PAIR, Decimal(7), order_coids={"not-ours"})
    assert not writes(listed)
    venue.raise_linked_stop(market.PAIR, Decimal(7), order_coids={listed.entry_coid})
    [amend] = writes(listed)
    assert amend.url.endswith("/AmendOrder")
    assert amend.form["txid"] == market.STOP_TXID


def test_unknown_stop_market_blocks_close_until_next_snapshot(listed):
    listed.transport.asset_pairs_failures = 1
    assert not market._close(listed).ok
    assert not writes(listed)
    market._close(listed)
    assert listed.sells() == [listed.qty]


def test_unresolved_stop_cannot_trigger_repair_or_exit(listed):
    listed.transport.asset_pairs_failures = 10
    listed.tick(market._bars("13"))
    assert not writes(listed)
    listed.tick(market._bars("13", "8"))
    assert not writes(listed)


def test_different_market_is_never_amended_or_cancelled(listed):
    listed.transport.orders[market.STOP_TXID]["descr"]["pair"] = "ETHUSD"
    venue = listed.venue()
    own = {listed.entry_coid}
    assert venue.own_stops(market.PAIR, own) == []
    venue.raise_linked_stop(market.PAIR, Decimal(7), order_coids=own)
    assert not writes(listed)


def test_readers_agree_without_mutating_the_exchange_snapshot(listed):
    venue = listed.venue()
    snap = venue.snapshot()
    [stop] = snap.open_orders
    original = stop.pair
    assert original != market.PAIR
    intent = SimpleNamespace(pack_id=market.PACK, pair=market.PAIR, mode="live")
    assert run._protected_or_flat(listed.home, intent, venue="kraken", venue_obj=venue, snap=snap)
    orders = run._stop_orders_for(venue, snap.open_orders, market.PAIR)
    assert run._stops_on(orders, market.PAIR) == {market.STOP_TXID: Decimal(0)}
    assert run._stop_sizes(orders, market.PAIR) == {market.STOP_TXID: listed.qty}
    assert run._lowest_sell_stop(orders, market.PAIR) == Decimal(6)
    assert snap.open_orders[0].pair == original
    other = SimpleNamespace(same_pair=lambda *_: True)
    assert run._stops_on(run._stop_orders_for(other, snap.open_orders, market.PAIR), market.PAIR) == {}


def test_unknown_market_does_not_retire_a_protection_obligation(listed):
    venue = listed.venue()
    snap = venue.snapshot()
    intent = SimpleNamespace(pack_id=market.PACK, pair=market.PAIR, mode="live")
    listed.transport.asset_pairs_failures = 2
    assert not run._protected_or_flat(listed.home, intent, venue="kraken", venue_obj=venue, snap=snap)
    assert not writes(listed)


def test_failed_alias_lookup_leaves_same_exit_bar_retryable(listed):
    listed.transport.asset_pairs_failures = 1
    listed.tick(market._bars("8"))
    assert not writes(listed)
    listed.tick(market._bars("8"))
    assert listed.sells() == [listed.qty]


@pytest.mark.parametrize("action", ["exit", "close", "repair"])
@pytest.mark.parametrize("kind", ["stop-loss", "limit"])
def test_other_market_outage_never_blocks_protection(listed, monkeypatch, action, kind):
    transport = listed.transport
    transport.orders[market.STOP_TXID]["descr"]["pair"] = market.PAIR
    other = market.order_info(
        vol="1",
        vol_exec="0",
        status="open",
        pair="ETHUSD",
        side="sell" if kind == "stop-loss" else "buy",
        ordertype=kind,
        stopprice="6" if kind == "stop-loss" else "0",
    )
    rows = {"ETH-ORDER": other}
    if action != "repair":
        rows[market.STOP_TXID] = transport.orders[market.STOP_TXID]
    else:
        del transport.orders[market.STOP_TXID]
        transport._responses.pop(0)
    transport.set_order_books(open_rows=rows, closed_rows={market.ENTRY_TXID: listed._entry_row()})
    get = transport.get
    failed = []

    def selective_get(url, headers=None):
        if "AssetPairs" in url and "ETHUSD" in url:
            failed.append(url)
            raise ConnectionResetError
        return get(url, headers)

    monkeypatch.setattr(transport, "get", selective_get)
    if action == "close":
        assert market._close(listed).ok
    else:
        listed.tick(market._bars("8" if action == "exit" else "13"))
    if action == "repair":
        [repair] = writes(listed)
        assert repair.url.endswith("/AddOrder")
        assert repair.form["ordertype"] == "stop-loss"
        assert Decimal(repair.form["volume"]) == listed.qty
    else:
        cancel, sale = writes(listed)
        assert cancel.form["txid"] == market.STOP_TXID
        assert sale.url.endswith("/AddOrder")
        assert listed.sells() == [listed.qty]
    assert not failed


def test_truncated_arm_lookup_is_visible_and_retryable(listed, monkeypatch):
    def truncated(*args, **kwargs):
        raise IncompleteRead(b"")

    with monkeypatch.context() as patch:
        patch.setattr(listed.transport, "get", truncated)
        listed.tick(market._bars("8"))
        assert not writes(listed)
        assert market._bar_record(listed.home, 0)["intent_refused"] == run.OWNERSHIP_AMBIGUOUS
        with pytest.raises(RuntimeError, match="cannot identify"):
            listed.venue().own_stops(market.PAIR, {listed.entry_coid})
        assert not market._close(listed).ok
        assert not writes(listed)
    market._close(listed)
    assert listed.sells() == [listed.qty]


def test_alias_fill_during_cancel_prevents_second_sale(listed):
    def fill():
        listed.stop_fills()
        listed.transport.balances["XXBT"] = str(market.EXTERNAL)

    listed.transport.on_cancel = fill
    market._close(listed)
    [cancel] = writes(listed)
    assert cancel.form["txid"] == market.STOP_TXID
    assert not listed.sells()


def test_cancel_marker_survives_raw_alias_snapshot(listed):
    venue = listed.venue()
    snap = venue.snapshot()
    armed = SimpleNamespace(pack_id=market.PACK, pair=market.PAIR, mode="live")
    identity = run._ownership_identity(armed, "kraken")
    marker = run._commit_stop_cancel(listed.home, identity, {market.STOP_TXID: listed.qty}, bar_ts=market.ENTRY_BAR)
    state, held = run._reconcile_stop_cancel(
        listed.home,
        armed,
        identity,
        venue,
        snap_orders=snap.open_orders,
        own={listed.entry_coid},
        ownership=None,
        bar_ts=market.ENTRY_BAR,
    )
    assert state == run._CANCEL_RESTING
    assert held == []
    assert marker.exists()
    assert not writes(listed)


def test_incomplete_arm_entry_cannot_disprove_alias(listed):
    listed.transport.pairs[market.KEY] = dict(listed.transport.pairs[market.KEY])
    del listed.transport.pairs[market.KEY]["wsname"]
    listed.transport.orders[market.STOP_TXID]["descr"]["pair"] = "XBT/USD"
    assert not market._close(listed).ok
    assert not writes(listed)


@pytest.mark.parametrize("action", ["exit", "close", "repair"])
def test_key_without_aliases_does_not_authorize_duplicate_orders(listed, action):
    if market.PAIR == market.KEY:
        row = listed.transport.pairs[market.KEY].copy()
        row.pop("altname")
        row.pop("wsname")
        listed.transport.pairs[market.KEY] = row
    else:
        listed.transport.pairs[market.KEY] = {}
    if action == "close":
        assert not market._close(listed).ok
    else:
        listed.tick(market._bars("8" if action == "exit" else "13"))
    assert not writes(listed)


@pytest.mark.parametrize("action", ["exit", "close", "repair"])
def test_missing_wsname_can_still_distinguish_other_market(listed, action):
    transport = listed.transport
    row = transport.pairs[market.KEY].copy()
    row.pop("wsname")
    transport.pairs[market.KEY] = row
    rows = {
        "OTHER": market.order_info(
            vol="1", vol_exec="0", status="open", pair="ETHUSD", side="sell", ordertype="stop-loss", stopprice="6"
        )
    }
    if action != "repair":
        rows[market.STOP_TXID] = transport.orders[market.STOP_TXID]
    else:
        del transport.orders[market.STOP_TXID]
        transport._responses.pop(0)
    transport.set_order_books(open_rows=rows, closed_rows={market.ENTRY_TXID: listed._entry_row()})
    if action == "close":
        assert market._close(listed).ok
    else:
        listed.tick(market._bars("8" if action == "exit" else "13"))
    if action == "repair":
        [repair] = writes(listed)
        assert repair.form["ordertype"] == "stop-loss"
        assert Decimal(repair.form["volume"]) == listed.qty
    else:
        cancel, sale = writes(listed)
        assert cancel.form["txid"] == market.STOP_TXID
        assert sale.form["type"] == "sell"
        assert listed.sells() == [listed.qty]


@pytest.mark.parametrize("close", [True, False])
def test_alias_fills_before_cancel_read_with_balance_masked_and_trade_delayed(listed, monkeypatch, close):
    transport = listed.transport
    original = market.KrakenVenue.cancel_stops
    called = []

    def fill_before_read(venue, *args, **kwargs):
        called.append(True)
        listed.stop_fills()
        transport.trades.clear()
        transport.balances = {"XXBT": str(listed.qty + market.EXTERNAL)}
        return original(venue, *args, **kwargs)

    monkeypatch.setattr(market.KrakenVenue, "cancel_stops", fill_before_read)
    if close:
        market._close(listed)
    else:
        listed.tick(market._bars("8"))
    assert called
    assert not writes(listed)


def test_truncated_pair_comparison_stays_unknown(listed, monkeypatch):
    def truncated(*args, **kwargs):
        raise IncompleteRead(b"")

    monkeypatch.setattr(listed.transport, "get", truncated)
    assert listed.venue().same_pair(market.PAIR, "ETHUSD") is None
