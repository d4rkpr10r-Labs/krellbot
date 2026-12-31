"""A replayed paper buy and its protective stop report different facts."""

import json
from decimal import Decimal

import pytest

from krellbot.venues.paper import PaperVenue
from tests import test_registry_v2_reconcile_keeps_the_managed_lot as market


def _unavailable(*args):
    pytest.fail("replaying an existing order must not ask for prices or rules")


def _buy(home, monkeypatch, venue):
    market.mocked(monkeypatch)
    rules = market.qualify(home, venue)
    paper = PaperVenue(
        venue,
        rules_provider=lambda _: rules,
        candle_reader=lambda *_: market._bars(2),
        home=home,
        starting_cash=market.CASH,
        clock=lambda: (market.T0 + 2 * market.H) / 1000,
    )
    gross, _ = market.BOUGHT[venue]
    receipt = paper.place_entry_with_stop("entry", gross, Decimal(1140), pair=market.MARKETS[venue])
    return receipt, home / "run" / f"paper-{venue}.json"


@pytest.mark.parametrize("venue", ["hollaex", "hyperliquid"])
def test_replayed_buy_reports_the_original_fill_while_the_stop_keeps_the_managed_lot(home, monkeypatch, venue):
    original, path = _buy(home, monkeypatch, venue)
    gross, protected = market.BOUGHT[venue]
    before = path.read_bytes()
    restarted = PaperVenue(venue, rules_provider=_unavailable, candle_reader=_unavailable, home=home)
    replay = restarted.place_entry_with_stop("entry", Decimal(1), Decimal(99), pair=original.pair)
    assert replay.filled_qty == gross
    assert replay == original
    stop = restarted.order_by_coid("entry")
    assert (stop.side, stop.qty, stop.stop_price) == ("sell", protected, original.stop_price)
    assert path.read_bytes() == before


def _assert_stop_receipt(home, original, path, data):
    path.write_text(json.dumps(data), encoding="utf-8")
    before = path.read_bytes()
    restarted = PaperVenue("hollaex", rules_provider=_unavailable, candle_reader=_unavailable, home=home)
    replay = restarted.place_entry_with_stop("entry", Decimal(1), Decimal(99), pair=original.pair)
    assert replay.side == "sell"
    assert replay.qty == replay.filled_qty == market.BOUGHT["hollaex"][1]
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "damage",
    [{"side": "sell"}, {"pair": "other"}, {"managed_qty": "0.01"}, {"qty": "NaN"}, {"coid": "other"}],
)
def test_unrelated_or_damaged_fill_cannot_change_the_resting_stop_receipt(home, monkeypatch, damage):
    original, path = _buy(home, monkeypatch, "hollaex")
    data = json.loads(path.read_bytes())
    data["recent_fills"][0].update(damage)
    _assert_stop_receipt(home, original, path, data)


def test_conflicting_receipts_do_not_select_an_arbitrary_gross_quantity(home, monkeypatch):
    original, path = _buy(home, monkeypatch, "hollaex")
    data = json.loads(path.read_bytes())
    data["recent_fills"].append({**data["recent_fills"][0], "qty": "1"})
    _assert_stop_receipt(home, original, path, data)


@pytest.mark.parametrize("unreadable", [None, 7])
def test_unreadable_fill_list_keeps_the_existing_stop_receipt(home, monkeypatch, unreadable):
    original, path = _buy(home, monkeypatch, "hollaex")
    data = json.loads(path.read_bytes())
    data["recent_fills"] = unreadable
    _assert_stop_receipt(home, original, path, data)
