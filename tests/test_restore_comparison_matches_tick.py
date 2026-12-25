"""Restore confirmation and the tick must agree before removing a hold."""

from dataclasses import replace
from decimal import Decimal
from http.client import IncompleteRead

import pytest
import test_restored_home_holds_live_entries_until_confirmed as restore

from krellbot.execution import obligations
from krellbot.venues.base import Balance, Truth

pytestmark = pytest.mark.usefixtures("live_capable_release", "home")


def _home(factory, monkeypatch, venue, pair, *, flat=False):
    source = restore._saved_home(
        factory,
        monkeypatch,
        arms=[lambda d: restore._arm(d, venue=venue, pair=pair)],
        records=[] if flat else [restore._entry_record(venue=venue, pair=pair)],
    )
    home = restore._restore(source, factory, monkeypatch)
    restore.live_gate.release_kill(home)
    restore._live(home, monkeypatch, venue=venue, pair=pair)
    return home


def test_coinbase_counts_only_the_runs_held_base(tmp_path_factory, monkeypatch):
    venue = restore.COINBASE
    home = _home(tmp_path_factory, monkeypatch, venue, restore.COINBASE_PAIR)
    transport = restore._coinbase_transport(base="0", stop=True)
    transport._accounts["accounts"][1]["hold"] = {"value": "5", "currency": "BTC"}
    adapter = restore._adapter(venue, home, transport)
    view = restore._compare(home, venue, adapter)
    assert "available funds" in view["account"]["message"]
    assert view["arms"][0]["venue"]["position"] == "5"
    assert view["can_confirm"]
    assert restore._confirm(home, venue, adapter).code == "restore_confirmed"
    assert not restore._sends(venue, transport)


@pytest.mark.parametrize("alias", [None, "5"])
def test_kraken_legacy_balance_wins_even_when_zero(tmp_path_factory, monkeypatch, alias):
    venue = restore.KRAKEN
    pair = "XBTUSD"
    home = _home(tmp_path_factory, monkeypatch, venue, pair)
    stop = replace(
        restore._own_stop(), pair=pair, coid=restore._coid("entry", restore.ENTRY_BAR, venue=venue, pair=pair)
    )
    adapter = restore._Exchange(pair=pair, stops=[stop])
    expected = "0" if alias else "5"
    balances = [Balance("XXBT", Decimal(expected)), Balance("ZUSD", Decimal(100))]
    if alias:
        balances.append(Balance("XBT", Decimal(alias)))
    adapter.snapshot = lambda: Truth(balances=balances, open_orders=[stop], recent_fills=[])
    view = restore._compare(home, venue, adapter)
    assert view["arms"][0]["venue"]["position"] == expected
    assert {"asset": "XXBT", "amount": expected} in view["account"]["balances"]
    assert view["can_confirm"] == (alias is None)
    assert restore._confirm(home, venue, adapter).code == ("restore_unmatched" if alias else "restore_confirmed")
    assert not adapter.sent()


@pytest.mark.parametrize("same", [None, True])
def test_kraken_altname_stop_never_disappears_on_an_unread_parent(tmp_path_factory, monkeypatch, same):
    venue = restore.KRAKEN
    pair = "XXBTZUSD"
    home = _home(tmp_path_factory, monkeypatch, venue, pair, flat=True)
    transport = restore._kraken_transport(base="0", stop=False)
    adapter = restore._adapter(venue, home, transport)
    stop = replace(restore._own_stop(), pair="XBTUSD")
    monkeypatch.setattr(adapter, "snapshot", lambda: Truth(balances=[], open_orders=[stop], recent_fills=[]))
    monkeypatch.setattr(adapter, "_same_stop_market", lambda *_: same)

    def fail(*args, **kwargs):
        raise IncompleteRead(b"")

    monkeypatch.setattr(adapter, "own_stops", fail)
    assert not restore._compare(home, venue, adapter)["can_confirm"]
    assert restore._confirm(home, venue, adapter).code == "restore_unmatched"
    assert not restore._sends(venue, transport)


def test_unread_outbox_blocks_even_a_flat_run(tmp_path_factory, monkeypatch):
    venue = restore.KRAKEN
    pair = restore.KRAKEN_PAIR
    home = _home(tmp_path_factory, monkeypatch, venue, pair, flat=True)
    adapter = restore._Exchange(pair=pair)
    assert restore._compare(home, venue, adapter)["can_confirm"]
    monkeypatch.setattr(obligations, "read_obligations", lambda *_: obligations.ObligationsView(available=False))
    view = restore._compare(home, venue, adapter)
    assert "cannot read its own order records" in view["arms"][0]["message"]
    assert not view["can_confirm"]
    assert restore._confirm(home, venue, adapter).code == "restore_unmatched"


def test_unknown_journal_evidence_explains_the_hold(tmp_path_factory, monkeypatch, capsys):
    venue = restore.KRAKEN
    pair = restore.KRAKEN_PAIR
    home = _home(tmp_path_factory, monkeypatch, venue, pair)
    (home / "journal" / "9999-12.jsonl").write_bytes(b"\xff\n")
    adapter = restore._Exchange(pair=pair, base=restore.OWNED, stops=[restore._own_stop()])
    view = restore._compare(home, venue, adapter)
    assert not view["can_confirm"]
    assert view["arms"][0]["restored"]["position"] is None
    assert view["arms"][0]["restored"]["stop_qty"] is None
    assert "journal" in view["arms"][0]["message"]
    restore._tick(home, venue, adapter, restore.HOLD)
    assert "journal" in capsys.readouterr().out
    assert not adapter.sent()


def test_unknown_stop_market_precedes_fill_lookups(tmp_path_factory, monkeypatch):
    venue = restore.KRAKEN
    pair = "XBTUSD"
    home = _home(tmp_path_factory, monkeypatch, venue, pair, flat=True)
    transport = restore._kraken_transport(base="0", stop=False)
    adapter = restore._adapter(venue, home, transport)
    stop = replace(restore._own_stop(), pair="XXBTZUSD")
    buy = restore.Fill(
        id="T", coid="T", pair=stop.pair, side="buy", qty=Decimal(1), price=Decimal(12), ts_ms=3 * restore.H
    )
    monkeypatch.setattr(adapter, "snapshot", lambda: Truth(balances=[], open_orders=[stop], recent_fills=[buy]))
    lookups = []

    def lookup(*args):
        lookups.append(args)
        return None if len(lookups) == 1 else True

    monkeypatch.setattr(adapter, "_same_stop_market", lookup)
    monkeypatch.setattr(adapter, "same_pair", lookup)
    view = restore._compare(home, venue, adapter)
    assert not view["can_confirm"]
    assert "which market" in view["arms"][0]["message"]
    assert len(lookups) == 1
    assert not restore._sends(venue, transport)
