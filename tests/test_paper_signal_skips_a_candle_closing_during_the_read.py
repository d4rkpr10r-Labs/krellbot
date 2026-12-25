"""A paper strategy decides only on candles that had closed when its price read began.

A public read can start before a candle closes and end after it. The wallet
may still price from what came back, but the strategy sees only candles closed
at the earlier of the clock readings around the read, and the tick says
plainly that it skipped the candle that closed meanwhile. A check decides only
the newest closed candle, so the next check decides the skipped one unless a
newer candle has closed by then. Nothing is refused, so exits and stops go on.
A read that fails inside the transport is never sent again as a closed-only
read.
"""

import contextlib
import io
import json
import time
from decimal import Decimal
from types import SimpleNamespace

import pytest

from krellbot import cli, journal, tls
from krellbot.data import spot_public
from krellbot.data.candles import TF_MS
from tests.test_octobot_additional_paper_venues import MARKETS, metadata
from tests.test_paper_venue_acceptance import _arm, _read_position_and_run, _validate_pack, workstation  # noqa: F401
from tests.test_public_spot_feeds import ROUTES, envelope, row

HOUR = TF_MS["1h"]
END = 1_797_213_600_000  # A candle closes here.
PAIR = "BTC-USDT"
SKIPPED = (
    "skipped a candle that closed during the price read;"
    " the next check uses it unless a newer candle has closed by then"
)

# Every venue whose scheduled paper read keeps the forming candle for prices.
# Hyperliquid's feed returns only candles closed when its request starts.
VENUE_PAIRS = {
    **{venue: spot_public.SPOT_FEEDS[venue].pair for venue in ROUTES},
    "kraken": "XXBTZUSD",
    "coinbase": "BTC-USD",
    "binance": "BTCUSDT",
    "mexc": "BTCUSDT",
}


def _reply(venue, bars, *, confirmed):
    """``venue``'s public candle reply for ``bars`` (start, close); the last is unconfirmed unless ``confirmed``."""
    if venue == "kraken":
        rows = [[ts // 1000, c, c, c, c, c, "1", 1] for ts, c in bars]
        return {"error": [], "result": {"XXBTZUSD": rows, "last": bars[-1][0] // 1000}}
    if venue == "coinbase":
        keys = ("open", "high", "low", "close")
        return {"candles": [{"start": str(ts // 1000), "volume": "1", **dict.fromkeys(keys, c)} for ts, c in bars]}
    if venue == "binance":
        return [[ts, c, c, c, c, "100", ts + HOUR - 1, "0", 0, "0", "0", "0"] for ts, c in bars]
    if venue == "mexc":
        return [[ts, c, c, c, c, "100", ts + HOUR, "1000"] for ts, c in bars]
    last = len(bars) - 1
    rows = [row(venue, ts, close=c, forming=i == last and not confirmed) for i, (ts, c) in enumerate(bars)]
    return envelope(venue, rows, ROUTES[venue][3][0])


class _Clock:
    def __init__(self, now):
        self.now = now

    def install(self, monkeypatch):
        monkeypatch.setattr(time, "time", lambda: self.now / 1000)
        monkeypatch.setattr(time, "time_ns", lambda: self.now * 1_000_000)


class _Feed:
    """One venue's public candles. Each reply arrives at END + 202 ms."""

    def __init__(self, venue, clock, bars):
        self.venue, self.clock, self.bars = venue, clock, bars
        self.confirmed = False
        self.reads = []

    def _answer(self):
        self.reads.append(self.clock.now)
        self.clock.now = max(self.clock.now, END + 202)
        return _reply(self.venue, self.bars, confirmed=self.confirmed)

    def get(self, url, options):
        if self.venue == "coinbase" and "start" in options:
            return {"candles": []}  # The page after the newest candle.
        return self._answer()

    @contextlib.contextmanager
    def urlopen(self, request, timeout=None):  # Kraken's public read
        yield io.BytesIO(json.dumps(self._answer()).encode())


@pytest.mark.parametrize(
    ("next_check", "newer", "decided", "fills", "free_cash", "holdings"),
    [
        # Before the following close, the next check decides the skipped candle, once.
        (END + 202, [], [(END - HOUR, "entry")], ["buy"], "745.1969625", [{"symbol": "BTC", "qty": "19.21155"}]),
        # After it, a check decides only the newest closed candle: the skipped one is never decided.
        (END + HOUR + 60_000, [(END + HOUR, "13.5")], [(END, "flat")], [], "1000", []),
    ],
    ids=["before the next close", "after the next close"],
)
def test_a_candle_skipped_during_the_read_is_decided_by_the_next_check_unless_a_newer_one_has_closed(
    home,
    workstation,  # noqa: F811
    monkeypatch,
    capsys,
    next_check,
    newer,
    decided,
    fills,
    free_cash,
    holdings,
):
    clock = _Clock(END - 1)
    clock.install(monkeypatch)
    venue = "bitmart"
    _arm(workstation, venue, PAIR, _validate_pack(workstation, venue, PAIR))
    # The last candle is still forming when the read starts. Its close of 13
    # would cross above the 2-candle average and buy.
    rows = [row(venue, END + (i - 4) * HOUR, close=c) for i, c in enumerate(["12", "11", "10", "13"])]
    reads = []

    class Public:
        def get(self, url, headers):
            if url == MARKETS[venue][1]:
                return metadata(venue)
            reads.append(clock.now)
            clock.now = max(clock.now, END + 202)
            return envelope(venue, rows)

    transport = Public()
    assert cli.cmd_tick(["--venue", venue], transport=transport) == 0
    assert f"{venue} {PAIR}: {SKIPPED}" in capsys.readouterr().out
    assert reads == [END - 1]
    [first] = [e for e in journal.read_records_lenient(home) if e["kind"] == "tick"]
    assert first["bar_ts"] == END - 2 * HOUR  # The newest candle closed when the read began.
    position, history = _read_position_and_run(workstation)
    assert position["holdings"] == [] and Decimal(position["free_cash"]) == 1000
    assert history["recent_fills"] == []

    # The next check reads the skipped candle's final close and the candles after it.
    clock.now = next_check
    tail = row(venue, END, close="13.25")
    tail[1:5] = ["13", "14", "12.90", "13.25"]
    rows.append(tail)
    rows.extend(row(venue, ts, close=close) for ts, close in newer)
    assert cli.cmd_tick(["--venue", venue], transport=transport) == 0
    assert SKIPPED not in capsys.readouterr().out
    assert set(reads[1:]) == {next_check}
    ticks = [e for e in journal.read_records_lenient(home) if e["kind"] == "tick"]
    assert [(e["bar_ts"], e["detail"]["reason"]) for e in ticks[1:]] == decided
    position, history = _read_position_and_run(workstation)
    assert [fill["side"] for fill in history["recent_fills"]] == fills
    assert Decimal(position["free_cash"]) == Decimal(free_cash)
    assert position["holdings"] == holdings


@pytest.mark.parametrize("venue", sorted(VENUE_PAIRS))
def test_every_scheduled_paper_venue_keeps_a_candle_closing_during_the_read_out_of_signals(
    home, monkeypatch, capsys, venue
):
    clock = _Clock(END - 1)
    clock.install(monkeypatch)
    monkeypatch.setattr(cli, "_ensure_paper_instrument_rules", lambda *args, **kwargs: None)  # Not under test.
    pair = VENUE_PAIRS[venue]
    feed = _Feed(venue, clock, [(END - 2 * HOUR, "10"), (END - HOUR, "13")])
    monkeypatch.setattr(tls, "urlopen", feed.urlopen)
    pack = home / "pack.json"
    pack.write_text(json.dumps({"timeframe": "1h"}), encoding="utf-8")
    armed = SimpleNamespace(venue=venue, pair=pair, mode="paper", pack_path=str(pack), starting_cash=Decimal(1000))
    _wallet, signals = cli.venue_for_tick(home, [armed], transport=feed, fetch=cli._default_fetch)

    assert [c.ts_ms for c in signals(venue, pair)] == [END - 2 * HOUR]
    assert f"{venue} {pair}: {SKIPPED}" in capsys.readouterr().out
    # A fresh read after the close carries the exchange's final candle.
    feed.confirmed = True
    assert [(c.ts_ms, c.close) for c in signals(venue, pair)] == [(END - 2 * HOUR, 10), (END - HOUR, 13)]
    assert SKIPPED not in capsys.readouterr().out
    assert feed.reads == [END - 1, END + 202]


@pytest.mark.parametrize(
    ("started", "ended", "skipped"),
    [
        (END - 1, END + HOUR, True),  # The clock jumps forward across two closes.
        (END + 202, END - 1, True),  # It steps back across a close.
        (END - HOUR // 2, END - HOUR // 2 - 1000, False),  # It steps back without crossing one.
    ],
)
def test_a_clock_step_during_the_read_cuts_at_the_earlier_reading(monkeypatch, capsys, started, ended, skipped):
    now = started
    bars = [SimpleNamespace(ts_ms=ts) for ts in (END - 2 * HOUR, END - HOUR, END)]

    def prices(venue, pair):
        nonlocal now
        now = ended
        return list(bars)

    monkeypatch.setattr(cli, "_pack_timeframe", lambda armed: "1h")
    signals = cli._closed_signal_reader(
        prices, [SimpleNamespace(pair=PAIR)], clock=lambda: now / 1000, keeps_forming=lambda: True
    )
    assert [bar.ts_ms for bar in signals("bitmart", PAIR)] == [END - 2 * HOUR]
    assert (SKIPPED in capsys.readouterr().out) is skipped


def test_a_public_read_whose_interval_cannot_be_read_gives_no_signal(monkeypatch):
    monkeypatch.setattr(cli, "_pack_timeframe", lambda armed: None)
    signals = cli._closed_signal_reader(
        lambda *args: [SimpleNamespace(ts_ms=END - HOUR)],
        [SimpleNamespace(pair=PAIR)],
        clock=lambda: END / 1000,
        keeps_forming=lambda: True,
    )
    with pytest.raises(cli.CandleFetchError, match="UnknownCandleTimeframe") as err:
        signals("bitmart", PAIR)
    assert err.value.pair == PAIR


def _public_readers(home, transport, fetch):
    pack = home / "pack.json"
    pack.write_text(json.dumps({"timeframe": "1h"}), encoding="utf-8")
    records = [SimpleNamespace(pair=PAIR, pack_path=str(pack))]
    source = cli._PaperPriceFetch(fetch)
    prices = cli._build_fetch_reader(records, fetch=source, transport=transport)
    return cli._closed_signal_reader(prices, records, clock=time.time, keeps_forming=lambda: source.keeps_forming)


@pytest.mark.parametrize("scheduled", [False, True])
def test_a_four_argument_reader_is_read_once_and_its_candles_pass_unchanged(home, monkeypatch, scheduled):
    clock = _Clock(END - 1)
    clock.install(monkeypatch)
    public = object()
    closed = [SimpleNamespace(ts_ms=END - 2 * HOUR)]
    reads = []

    def legacy(venue, pair, tf, transport, /):
        reads.append((venue, pair, tf, transport))
        clock.now = END + 1
        return closed

    if scheduled:
        # The scheduler swaps in the venue's public transport and forwards to _default_fetch.
        monkeypatch.setattr(spot_public, "public_transport_for", {"bitmart": public}.__getitem__)
        monkeypatch.setattr(cli, "_default_fetch", legacy)
    signals = _public_readers(home, object() if scheduled else public, cli._public_tick_fetch if scheduled else legacy)
    assert signals("bitmart", PAIR) == closed
    assert reads == [("bitmart", PAIR, "1h", public)]


def test_a_reader_that_takes_neither_call_fails_as_a_read(home):
    signals = _public_readers(home, object(), lambda venue, pair: [])
    with pytest.raises(cli.CandleFetchError, match="TypeError") as err:
        signals("bitmart", PAIR)
    assert err.value.pair == PAIR


def test_a_reader_whose_signature_cannot_be_read_still_keeps_the_forming_candle_out_of_signals(home, monkeypatch):
    _Clock(END + 1).install(monkeypatch)
    calls = []

    class Opaque:
        __signature__ = "unreadable"  # inspect.signature cannot read it.

        def __call__(self, venue, pair, tf, transport, **options):
            calls.append(options)
            return [SimpleNamespace(ts_ms=END - HOUR), SimpleNamespace(ts_ms=END)]

    signals = _public_readers(home, object(), Opaque())
    assert [candle.ts_ms for candle in signals("bitmart", PAIR)] == [END - HOUR]
    assert calls == [{"include_forming": True}]


def test_a_type_error_inside_the_scheduled_read_fails_it_without_a_second_request(home, monkeypatch):
    _Clock(END).install(monkeypatch)
    public = object()
    reads = []

    def modern(venue, pair, tf, transport, **options):
        reads.append((venue, pair, tf, transport, options))
        raise TypeError("private transport detail")

    monkeypatch.setattr(spot_public, "public_transport_for", {"bitmart": public}.__getitem__)
    monkeypatch.setattr(cli, "_default_fetch", modern)
    signals = _public_readers(home, object(), cli._public_tick_fetch)
    with pytest.raises(cli.CandleFetchError, match="TypeError") as err:
        signals("bitmart", PAIR)
    assert err.value.pair == PAIR
    assert "private transport detail" not in str(err.value)
    assert reads == [("bitmart", PAIR, "1h", public, {"include_forming": True})]


def test_a_type_error_inside_a_coinbase_read_never_passes_its_forming_candle_on(home, monkeypatch):
    _Clock(END).install(monkeypatch)
    requests = []

    class BrokenPublic:
        def get(self, url, params):
            requests.append(url)
            if len(requests) == 1:
                raise TypeError("bad response")
            forming = {"start": str(END // 1000), "low": "9", "high": "14", "open": "10", "close": "13", "volume": "5"}
            return {"candles": [forming] if len(requests) == 2 else []}

    signals = _public_readers(home, BrokenPublic(), cli._default_fetch)
    with pytest.raises(cli.CandleFetchError, match="TypeError"):
        signals("coinbase", PAIR)
    assert len(requests) == 1
