"""An in-flight public read cannot exhaust a stop's right to the final low."""

import json
from decimal import Decimal

import pytest

from krellbot.data.candles import TF_MS
from krellbot.venues.paper import PaperVenue
from tests.test_paper_forming_candle_pricing import _bar, _rules

PAIR = "SUIUSD"
HOUR = TF_MS["1h"]
END = 2 * HOUR


class _Observation:
    def __init__(self):
        self.now = END - 1
        self.bars = [_bar(0, close="19"), _bar(HOUR, close="20")]
        self.calls = 0
        self.arrives_at_close = None

    def __call__(self, venue, pair):
        self.calls += 1
        if self.calls == self.arrives_at_close:
            self.now = END
        return self.bars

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
    state = json.loads((home / "run" / "paper-kraken.json").read_text())
    return state["last_applied_ts_by_pair"][PAIR]


@pytest.mark.parametrize("cut", ["entry_cursor", "snapshot"])
def test_final_low_remains_eligible_after_rollover_and_restart(home, cut):
    feed = _Observation()
    if cut == "entry_cursor":
        feed.arrives_at_close = 2  # The first read priced the entry.
    wallet = feed.open_wallet(home)
    wallet.place_entry_with_stop("buy", Decimal(5), Decimal(15), pair=PAIR)
    if cut == "snapshot":
        feed.arrives_at_close = feed.calls + 1
        assert len(wallet.snapshot().open_orders) == 1
    assert feed.now == END
    assert _cursor(home) == 0

    # On a fresh observation the fully closed bar contains a lower low.
    feed.bars[-1] = _bar(HOUR, close="20", low="14")
    truth = feed.open_wallet(home).snapshot()
    assert _cursor(home) == HOUR
    [entry, stop] = truth.recent_fills
    assert (entry.side, entry.price) == ("buy", Decimal("20.01"))
    assert (stop.side, stop.qty, stop.price) == ("sell", Decimal(5), Decimal("14.9925"))
    assert not truth.open_orders
    assert feed.open_wallet(home).snapshot().recent_fills == truth.recent_fills


@pytest.mark.parametrize(
    ("prior_low", "new_tail", "price"),
    [("14", False, "14.9925"), ("14", True, "14.9925"), ("19", True, "11.994")],
)
def test_observed_intrabar_stop_remains_active_over_the_cut(home, prior_low, new_tail, price):
    feed = _Observation()
    wallet = feed.open_wallet(home)
    wallet.place_entry_with_stop("buy", Decimal(5), Decimal(15), pair=PAIR)
    feed.bars[-1] = _bar(HOUR, close="20", low=prior_low)
    if new_tail:
        feed.bars.append(_bar(END, close="12", low="11"))
    feed.arrives_at_close = feed.calls + 1
    truth = wallet.snapshot()
    assert feed.now == END
    assert _cursor(home) == 0
    [entry, stop] = truth.recent_fills
    assert entry.side == "buy"
    assert (stop.side, stop.qty, stop.price) == ("sell", Decimal(5), Decimal(price))
    assert not truth.open_orders
    assert feed.open_wallet(home).snapshot().recent_fills == truth.recent_fills


def test_rollover_never_uses_an_unstarted_bar_to_stop_a_position(home):
    feed = _Observation()
    wallet = feed.open_wallet(home)
    wallet.place_entry_with_stop("buy", Decimal(5), Decimal(15), pair=PAIR)
    feed.bars.append(_bar(END + HOUR, close="12", low="11"))
    feed.arrives_at_close = feed.calls + 1
    truth = wallet.snapshot()
    assert _cursor(home) == 0
    assert len(truth.open_orders) == 1
    assert [f.side for f in truth.recent_fills] == ["buy"]


@pytest.mark.parametrize("repair", [False, True])
@pytest.mark.parametrize("active_ms", [END - 1, END])
def test_initial_cursor_excludes_a_close_after_stop_activation(home, repair, active_ms):
    feed = _Observation()
    wallet = feed.open_wallet(home)
    if repair:
        wallet.place_entry_with_stop("buy", Decimal(5), Decimal(15), pair=PAIR)
        wallet.cancel_stops(PAIR)

    # Cross the boundary after recording the stop time, just before reading
    # candles to seed the cursor. A close exactly at activation is historical.
    wallet._clock = lambda: (END if wallet.order_by_coid("active") else active_ms) / 1000
    place = wallet.place_stop if repair else wallet.place_entry_with_stop
    place("active", Decimal(5), Decimal(15), pair=PAIR)
    state = json.loads((home / "run" / "paper-kraken.json").read_text())
    assert state["open_orders"][0]["ts_ms"] == active_ms
    assert _cursor(home) == (0 if active_ms < END else HOUR)

    feed.now = END
    feed.bars[-1] = _bar(HOUR, close="20", low="14")
    truth = feed.open_wallet(home).snapshot()
    assert _cursor(home) == HOUR
    expected = ["buy", "sell"] if active_ms < END else ["buy"]
    assert [f.side for f in truth.recent_fills] == expected
    assert bool(truth.open_orders) == (active_ms == END)
