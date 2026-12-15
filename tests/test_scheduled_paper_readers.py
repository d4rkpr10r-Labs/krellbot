"""Scheduled public transport substitution preserves the paper reader's contract."""

import time
from decimal import Decimal
from types import SimpleNamespace

import pytest

from krellbot import cli
from krellbot.data import spot_public
from tests.test_paper_signal_observation import END, HOUR, PAIR, _public_readers
from tests.test_paper_stop_observation import PAIR as STOP_PAIR
from tests.test_paper_stop_observation import _Observation


def test_scheduled_wrapper_keeps_the_four_argument_public_reader_closed_only(monkeypatch):
    public = object()
    now = END - 1
    requests = []
    closed = [SimpleNamespace(ts_ms=END - 2 * HOUR)]

    def legacy(venue, pair, tf, transport, /):
        nonlocal now
        requests.append((venue, pair, tf, transport))
        now = END
        return closed

    monkeypatch.setattr(time, "time", lambda: now / 1000)
    monkeypatch.setattr(spot_public, "public_transport_for", {"bitmart": public}.__getitem__)
    monkeypatch.setattr(cli, "_default_fetch", legacy)
    _, signals = _public_readers(object(), fetch=cli._public_tick_fetch)
    assert signals("bitmart", PAIR) == closed
    assert requests == [("bitmart", PAIR, "1h", public)]


@pytest.mark.parametrize("reason", ["TypeError", "CandleIntervalChanged"])
def test_scheduled_wrapper_never_retries_failed_or_uncertain_public_reads(monkeypatch, reason):
    public = object()
    now = END - 1
    requests = []

    def modern(venue, pair, tf, transport, **options):
        nonlocal now
        requests.append((venue, pair, tf, transport, options))
        if reason == "TypeError":
            raise TypeError("private transport detail")
        now = END
        return [SimpleNamespace(ts_ms=END - HOUR)]

    monkeypatch.setattr(time, "time", lambda: now / 1000)
    monkeypatch.setattr(spot_public, "public_transport_for", {"bitmart": public}.__getitem__)
    monkeypatch.setattr(cli, "_default_fetch", modern)
    _, signals = _public_readers(object(), fetch=cli._public_tick_fetch)
    with pytest.raises(cli.CandleFetchError, match=reason) as err:
        signals("bitmart", PAIR)
    assert err.value.pair == PAIR
    assert "private transport detail" not in str(err.value)
    assert requests == [("bitmart", PAIR, "1h", public, {"include_forming": True})]


def test_closed_only_snapshot_still_checks_remaining_stop(home, monkeypatch):
    feed = _Observation()
    feed.bars = feed.bars[:1]  # Only the fully closed entry bar. No provisional tail.
    wallet = feed.open_wallet(home)
    wallet.place_entry_with_stop("buy", Decimal(5), Decimal(15), pair=STOP_PAIR)
    resting_stop = wallet.resting_stop
    checked = []

    def observe(pair):
        price = resting_stop(pair)
        checked.append((pair, price))
        return price

    monkeypatch.setattr(wallet, "resting_stop", observe)
    truth = wallet.snapshot()
    assert checked == [(STOP_PAIR, Decimal(15))]
    assert len(truth.open_orders) == 1
    assert [fill.side for fill in truth.recent_fills] == ["buy"]
