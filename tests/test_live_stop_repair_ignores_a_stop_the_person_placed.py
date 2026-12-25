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


@pytest.mark.parametrize("restore", [False, True])
def test_lost_tick_outside_window_never_duplicates_a_repair(live, tmp_path_factory, restore):
    from shutil import copytree, rmtree

    backup = copytree(live.home, tmp_path_factory.mktemp("backup") / "before")
    assert _tick(live, _bars("13")) == 0
    assert len(live.stop_coids()) == 1
    for name in ["journal"] if not restore else ["journal", "ops.sqlite", "ops.sqlite-wal", "ops.sqlite-shm"]:
        path = live.home / name
        if path.is_dir():
            rmtree(path)
            copytree(backup / name, path)
        else:
            path.unlink(missing_ok=True)
            if (backup / name).exists():
                path.write_bytes((backup / name).read_bytes())
    assert _tick(live, _bars("13", "14", "15", "16", "17")[4:]) == 0
    assert len(live.stop_coids()) == 1
    assert live.sells() == []
    record = repair._bar_record(live.home, 7 * repair.H)
    assert (record.get("intent_refused") == "open_orders_unread") == restore


@pytest.mark.parametrize("live", ["kraken"], indirect=True)
def test_old_numeric_client_reference_cannot_prove_manual_ownership(live):
    _manual_stop(live)["userref"] = 42
    assert _tick(live, _bars("13")) == 0
    assert live.stop_coids() == []
    assert live.sells() == []
    assert repair._bar_record(live.home, 3 * repair.H)["intent_refused"] == "open_orders_unread"


def test_unreadable_other_side_does_not_hide_known_protection(live):
    assert _tick(live, _bars("13")) == 0
    row = _manual_stop(live)
    if live.venue == "kraken":
        del row["descr"]["type"]
    else:
        del row["side"]
    assert _tick(live, _bars("13", "14")) == 0
    assert len(live.stop_coids()) == 1
    assert live.sells() == []
    assert repair._bar_record(live.home, 4 * repair.H).get("intent_refused") != "open_orders_unread"


@pytest.mark.parametrize("live", ["kraken"], indirect=True)
@pytest.mark.parametrize("http", [True, False])
def test_ownership_read_failure_holds_only_this_repair(live, monkeypatch, http):
    from http.client import IncompleteRead

    _manual_stop(live)
    venue = live.make_venue()

    def fail(*args, **kwargs):
        raise IncompleteRead(b"") if http else OSError()

    monkeypatch.setattr(venue, "_own_stops", fail)
    assert _tick(live, _bars("13"), venue) == 0
    assert live.stop_coids() == []
    assert live.sells() == []
    assert repair._bar_record(live.home, 3 * repair.H)["intent_refused"] == "open_orders_unread"


@pytest.mark.parametrize("live", ["kraken"], indirect=True)
def test_stop_reserving_the_arms_coins_holds_both_sends(live, capsys):
    _manual_stop(live)["vol"] = str(repair.EXTERNAL + live.qty)
    assert _tick(live, _bars("13")) == 0
    assert "another stop reserves coins" in capsys.readouterr().out
    assert live.stop_coids() == []
    assert live.sells() == []


def test_buy_stop_does_not_protect_the_arm(live):
    row = _manual_stop(live)
    entry = repair._coid(live.venue, live.pair, intent="entry", bar_ts=repair.ENTRY_BAR)
    if live.venue == "kraken":
        row["descr"]["type"] = "buy"
        row["cl_ord_id"] = entry
    else:
        row["side"] = "BUY"
        row["client_order_id"] = entry + "_stop"
    assert _tick(live, _bars("13")) == 0
    assert len(live.stop_coids()) == 1
    assert live.sells() == []


@pytest.mark.parametrize("source", ["journal", "window", "unresolved"])
def test_each_ownership_source_recognizes_protection_independently(live, source):
    from types import SimpleNamespace

    from krellbot import run

    identity = repair._identity(live)
    arm = SimpleNamespace(pack_id=repair.PACK, pack_version="1.0.0", pair=live.pair)
    client = repair._coid(
        live.venue,
        live.pair,
        intent="entry" if source == "journal" else "stop",
        bar_ts={"journal": repair.ENTRY_BAR, "window": 3 * repair.H, "unresolved": 99 * repair.H}[source],
    )
    pending = SimpleNamespace(venue=live.venue, mode="live", pair=live.pair, pack_id=repair.PACK, coid=client)
    view = SimpleNamespace(unresolved=[pending] if source == "unresolved" else [])
    own = run._own_order_coids(live.home, arm, live.venue, identity, _bars("13")[-1:], view)
    assert client in own
    order = SimpleNamespace(side="sell", coid=client)
    assert run._repair_stops(live.make_venue(), live.pair, [order], own) == [order]


@pytest.mark.parametrize("live", ["coinbase"], indirect=True)
def test_manual_stop_and_an_unread_order_report_the_hold(live, monkeypatch):
    from dataclasses import replace

    from krellbot.venues.base import UnreadOrder

    _manual_stop(live)
    venue = live.make_venue()
    snapshot = venue.snapshot
    monkeypatch.setattr(venue, "snapshot", lambda: replace(snapshot(), unread=(UnreadOrder(),)))
    assert _tick(live, _bars("13"), venue) == 0
    assert live.stop_coids() == []
    assert live.sells() == []
    assert repair._bar_record(live.home, 3 * repair.H)["intent_refused"] == "open_orders_unread"


@pytest.mark.parametrize("live", ["kraken"], indirect=True)
def test_a_restored_child_with_an_unknown_bot_parent_holds_repair(live):
    _manual_stop(live)["refid"] = "parent"
    live.exchange.closed_rows["parent"] = order_info(
        vol=str(live.qty), vol_exec=str(live.qty), status="closed", pair=live.pair, cl_ord_id="abcdef012345678901"
    )
    assert _tick(live, _bars("13")) == 0
    assert live.stop_coids() == []
    assert live.sells() == []
    assert repair._bar_record(live.home, 3 * repair.H)["intent_refused"] == "open_orders_unread"
