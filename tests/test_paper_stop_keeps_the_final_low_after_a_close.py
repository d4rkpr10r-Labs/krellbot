"""A paper stop keeps a candle's final low to check when a read spans the candle's close.

A stop may fill on any low a read returns, oldest first, but the wallet marks
a candle checked only if it had closed when the read began and, for a stop
just placed or repaired, when the stop became active. A later read, after a
restart too, still checks that candle's final low. A candle that has not
begun is never used, and the sale is saved once.
"""

import json
from decimal import Decimal

import pytest

from krellbot import paths
from krellbot.data.candles import TF_MS
from krellbot.venues.paper import PaperVenue
from tests.test_paper_forming_candle_pricing import _bar, _rules

PAIR = "SUIUSD"
HOUR = TF_MS["1h"]
END = 2 * HOUR  # The candle that opens at HOUR closes here.


class _Feed:
    """One pair's candles. The read numbered ``crosses_close`` ends at ``read_ends_at``."""

    def __init__(self):
        self.now = END - 1
        self.bars = [_bar(0, close="19"), _bar(HOUR, close="20")]
        self.reads = 0
        self.crosses_close = None
        self.read_ends_at = END

    def __call__(self, venue, pair):
        self.reads += 1
        if self.reads == self.crosses_close:
            self.now = self.read_ends_at
        return list(self.bars)

    def open_wallet(self, home):
        return PaperVenue(
            "kraken",
            home=home,
            rules_provider=_rules,
            candle_reader=self,
            starting_cash=Decimal(1000),
            clock=lambda: self.now / 1000,
            timeframe_for_pair=lambda pair: "1h",
        )


def _cursor(home):
    state = json.loads((home / "run" / "paper-kraken.json").read_text(encoding="utf-8"))
    return state["last_applied_ts_by_pair"][PAIR]


@pytest.mark.parametrize("read", ["entry", "repair", "snapshot", "snapshot with the clock stepping back"])
def test_a_read_across_a_close_leaves_the_final_low_to_a_later_check_after_a_restart(home, read):
    feed = _Feed()
    wallet = feed.open_wallet(home)
    if read == "entry":
        feed.crosses_close = 2  # The read that sets the stop's cursor; the first priced the buy.
    wallet.place_entry_with_stop("buy", Decimal(5), Decimal(15), pair=PAIR)
    if read == "repair":
        wallet.cancel_stops(PAIR)
        feed.crosses_close = feed.reads + 1
        wallet.place_stop("repair", Decimal(5), Decimal(15), pair=PAIR)
    if read.startswith("snapshot"):
        if read != "snapshot":
            feed.now, feed.read_ends_at = END, END - 1  # The read starts after the close and ends before it.
        feed.crosses_close = feed.reads + 1
        assert len(wallet.snapshot().open_orders) == 1  # The low seen so far, 19, is above the stop.
    assert feed.now == feed.read_ends_at
    assert _cursor(home) == 0

    # The final candle dipped to 14 just before it closed.
    feed.now = END
    feed.bars[-1] = _bar(HOUR, close="20", low="14")
    truth = feed.open_wallet(home).snapshot()
    assert _cursor(home) == HOUR
    [entry, stop] = truth.recent_fills
    assert (entry.side, entry.price) == ("buy", Decimal("20.01"))
    assert (stop.side, stop.qty, stop.price) == ("sell", Decimal(5), Decimal("14.9925"))
    assert not truth.open_orders
    assert feed.open_wallet(home).snapshot().recent_fills == truth.recent_fills


@pytest.mark.parametrize(
    ("seen_low", "next_candle", "price"),
    [("14", False, "14.9925"), ("14", True, "14.9925"), ("19", True, "11.994")],
)
def test_a_low_seen_during_the_read_fills_the_stop_once_and_keeps_the_candle_open(home, seen_low, next_candle, price):
    feed = _Feed()
    wallet = feed.open_wallet(home)
    wallet.place_entry_with_stop("buy", Decimal(5), Decimal(15), pair=PAIR)
    feed.bars[-1] = _bar(HOUR, close="20", low=seen_low)
    if next_candle:
        feed.bars.append(_bar(END, close="12", low="11"))  # It opens at END, as the read ends.
    feed.crosses_close = feed.reads + 1
    truth = wallet.snapshot()
    assert feed.now == END
    assert _cursor(home) == 0
    [entry, stop] = truth.recent_fills
    assert entry.side == "buy"
    assert (stop.side, stop.qty, stop.price) == ("sell", Decimal(5), Decimal(price))
    assert not truth.open_orders
    assert feed.open_wallet(home).snapshot().recent_fills == truth.recent_fills


def test_a_candle_that_has_not_begun_never_fills_a_stop(home):
    feed = _Feed()
    wallet = feed.open_wallet(home)
    wallet.place_entry_with_stop("buy", Decimal(5), Decimal(15), pair=PAIR)
    feed.bars.append(_bar(END + HOUR, close="12", low="11"))
    feed.crosses_close = feed.reads + 1
    truth = wallet.snapshot()
    assert _cursor(home) == 0
    assert len(truth.open_orders) == 1
    assert [f.side for f in truth.recent_fills] == ["buy"]


@pytest.mark.parametrize("repair", [False, True])
@pytest.mark.parametrize("active_ms", [END - 1, END])
def test_a_close_after_the_stop_became_active_stays_to_check(home, repair, active_ms):
    feed = _Feed()
    wallet = feed.open_wallet(home)
    if repair:
        wallet.place_entry_with_stop("buy", Decimal(5), Decimal(15), pair=PAIR)
        wallet.cancel_stops(PAIR)

    # The clock passes the close after the stop's time is taken and before
    # the read that sets its cursor. A close exactly at activation is history.
    wallet._clock = lambda: (END if wallet.order_by_coid("active") else active_ms) / 1000
    place = wallet.place_stop if repair else wallet.place_entry_with_stop
    place("active", Decimal(5), Decimal(15), pair=PAIR)
    state = json.loads((home / "run" / "paper-kraken.json").read_text(encoding="utf-8"))
    assert state["open_orders"][0]["ts_ms"] == active_ms
    assert _cursor(home) == (0 if active_ms < END else HOUR)

    feed.now = END
    feed.bars[-1] = _bar(HOUR, close="20", low="14")
    truth = feed.open_wallet(home).snapshot()
    assert _cursor(home) == HOUR
    expected = ["buy", "sell"] if active_ms < END else ["buy"]
    assert [f.side for f in truth.recent_fills] == expected
    assert bool(truth.open_orders) == (active_ms == END)


@pytest.mark.parametrize("spans_close", [True, False])
def test_a_stop_sale_on_a_forming_candle_is_saved_once_with_the_cursor(home, monkeypatch, spans_close):
    feed = _Feed()
    wallet = feed.open_wallet(home)
    wallet.place_entry_with_stop("buy", Decimal(5), Decimal(15), pair=PAIR)
    if spans_close:
        feed.bars[-1] = _bar(HOUR, close="20", low="14")
        feed.crosses_close = feed.reads + 1
    else:
        # Well after the close: the closed candle moves the cursor, the forming one fills the stop.
        feed.now = END + HOUR // 2
        feed.bars.append(_bar(END, close="20", low="14"))
    writes = []
    publish = paths.atomic_write

    def record(path, data, *args, **kwargs):
        publish(path, data, *args, **kwargs)
        writes.append((path, data))

    monkeypatch.setattr(paths, "atomic_write", record)
    truth = wallet.snapshot()
    assert [f.side for f in truth.recent_fills] == ["buy", "sell"]
    assert not truth.open_orders
    [(path, data)] = writes
    assert path.read_bytes() == data
    assert _cursor(home) == (0 if spans_close else HOUR)
    assert feed.open_wallet(home).snapshot().recent_fills == truth.recent_fills
    assert len(writes) == 1
