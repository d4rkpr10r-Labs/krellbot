"""Public marks can include a forming candle. A signal needs proof it closed."""

import time
from decimal import Decimal
from types import SimpleNamespace

import pytest

from krellbot import cli, journal
from krellbot.data.candles import TF_MS
from tests.test_octobot_additional_paper_venues import MARKETS, metadata
from tests.test_paper_venue_acceptance import _arm, _read_position_and_run, _validate_pack, workstation  # noqa: F401
from tests.test_public_spot_feeds import envelope, row

HOUR = TF_MS["1h"]
END = 1_797_213_600_000
PAIR = "BTC-USDT"


def _public_readers(transport, *, fetch=cli._default_fetch):
    records = [SimpleNamespace(pair=PAIR, pack_path="docs/example-pack.json")]
    source = cli._PaperPriceFetch(fetch)
    prices = cli._build_fetch_reader(records, fetch=source, transport=transport)
    signals = cli._closed_signal_reader(prices, records, clock=time.time, keeps_forming=lambda: source.keeps_forming)
    return prices, signals


@pytest.mark.parametrize("received", [END, END + 202])
def test_pre_close_okx_response_cannot_certify_a_close(monkeypatch, received):
    now = END - 1
    monkeypatch.setattr(time, "time_ns", lambda: now * 1_000_000)
    monkeypatch.setattr(time, "time", lambda: now / 1000)
    old = row("okx", END - 2 * HOUR, close="10")
    pending = row("okx", END - HOUR, close="13", forming=True)
    assert pending[-1] == "0"
    rows = [old, pending]
    requests = []

    class Public:
        def get(self, url, headers):
            nonlocal now
            requests.append(now)
            if len(requests) == 3:
                now = received
            return envelope("okx", rows)

    prices, signals = _public_readers(Public())
    assert [c.close for c in prices("okx", PAIR)] == [10, 13]
    assert [c.close for c in signals("okx", PAIR)] == [10]
    with pytest.raises(cli.CandleFetchError, match="CandleIntervalChanged") as err:
        signals("okx", PAIR)
    assert err.value.pair == PAIR
    assert requests == [END - 1] * 3

    # Same unconfirmed row on a fresh request still does not pass the stale-data guard.
    with pytest.raises(cli.CandleFetchError) as err:
        signals("okx", PAIR)
    assert isinstance(err.value.__cause__, ValueError)
    assert "stale public signal" in str(err.value.__cause__)
    rows[-1] = row("okx", END - HOUR, close="12")
    assert [c.close for c in signals("okx", PAIR)] == [10, 12]
    assert requests == [END - 1] * 3 + [received] * 2


@pytest.mark.parametrize("tf", ["1h", "4h", "1d"])
@pytest.mark.parametrize("offset", [0, 60_000])
@pytest.mark.parametrize("backwards", [False, True])
def test_reader_checks_the_entire_observation(monkeypatch, tf, offset, backwards):
    period = TF_MS[tf]
    end = 4 * period + offset
    started, received = (end + 202, end - 1) if backwards else (end - 1, end)
    now = started
    raw = [SimpleNamespace(ts_ms=stamp) for stamp in (end - 2 * period, end - period)]

    def fetch(venue, pair):
        yield from raw

    def timeframe(*args, **kwargs):
        nonlocal now
        # The clock changes after the price iterator has been fully consumed.
        now = received
        return tf

    monkeypatch.setattr(cli, "_pack_timeframe", timeframe)
    reader = cli._closed_signal_reader(fetch, [SimpleNamespace(pair=PAIR)], clock=lambda: now / 1000)
    with pytest.raises(cli.CandleFetchError, match="CandleIntervalChanged"):
        reader("bitmart", PAIR)
    assert [bar.ts_ms for bar in raw] == [end - 2 * period, end - period]
    now = received = end
    assert reader("bitmart", PAIR) == raw


def test_closed_only_legacy_feed_stays_closed_only(monkeypatch):
    now = END - 1
    monkeypatch.setattr(time, "time", lambda: now / 1000)
    closed = [SimpleNamespace(ts_ms=END - 2 * HOUR)]

    def legacy(venue, pair, tf, transport):
        nonlocal now
        now = END + 1
        return closed

    _, signals = _public_readers(None, fetch=legacy)
    assert signals("bitmart", PAIR) == closed


def test_tick_journals_uncertain_signal_once_then_accepts_a_fresh_close(home, workstation, monkeypatch):  # noqa: F811
    now = END - 1
    monkeypatch.setattr(time, "time_ns", lambda: now * 1_000_000)
    monkeypatch.setattr(time, "time", lambda: now / 1000)
    venue = "bitmart"
    _arm(workstation, venue, PAIR, _validate_pack(workstation, venue, PAIR))
    closes = ["12", "11", "10", "13"]
    rows = [row(venue, END + (i - 4) * HOUR, close=c) for i, c in enumerate(closes)]
    requests = []

    class Public:
        def get(self, url, headers):
            nonlocal now
            if url == MARKETS[venue][1]:
                return metadata(venue)
            requests.append(now)
            now = END + 202
            return envelope(venue, rows)

    transport = Public()
    assert cli.cmd_tick(["--venue", venue], transport=transport) == 1
    assert requests == [END - 1]
    [failure] = [e for e in journal.read_records_lenient(home) if e["kind"] == "tick"]
    assert failure["bar_ts"] == 0
    assert failure["detail"]["reason"] == "fetch_error"
    assert failure["detail"]["exception"] == "CandleIntervalChanged"
    assert failure["detail"]["pair"] == PAIR
    position, history = _read_position_and_run(workstation)
    assert position["holdings"] == [] and Decimal(position["free_cash"]) == 1000
    assert history["recent_fills"] == []

    tail = row(venue, END, close="13.25")
    tail[1:5] = ["13", "14", "12.90", "13.25"]
    rows.append(tail)
    assert cli.cmd_tick(["--venue", venue], transport=transport) == 0
    position, history = _read_position_and_run(workstation)
    [fill] = history["recent_fills"]
    assert fill["side"] == "buy"
    assert Decimal(position["free_cash"]) == Decimal("745.1969625")
    assert position["holdings"] == [{"symbol": "BTC", "qty": "19.21155"}]


def test_late_parse_cannot_return_an_expired_close(monkeypatch):
    # A provider interval can start off the UTC hour. Freshness was checked in
    # the price feed before it returned the sole completed candle.
    expiry = END + 60_000
    received = iter([expiry - 1, expiry])
    bars = [SimpleNamespace(ts_ms=expiry - 2 * HOUR)]
    monkeypatch.setattr(cli, "_pack_timeframe", lambda *args, **kwargs: "1h")
    reader = cli._closed_signal_reader(
        lambda *args: bars, [SimpleNamespace(pair=PAIR)], clock=lambda: next(received) / 1000
    )
    with pytest.raises(cli.CandleFetchError, match="CandleIntervalChanged"):
        reader("bitmart", PAIR)


def test_missing_timeframe_does_not_promote_a_price(monkeypatch):
    monkeypatch.setattr(cli, "_pack_timeframe", lambda *args, **kwargs: None)
    reader = cli._closed_signal_reader(
        lambda *args: [SimpleNamespace(ts_ms=END)], [SimpleNamespace(pair=PAIR)], clock=lambda: END / 1000
    )
    with pytest.raises(cli.CandleFetchError, match="UnknownCandleTimeframe"):
        reader("bitmart", PAIR)


def test_type_error_inside_public_transport_is_not_a_legacy_signature(monkeypatch):
    monkeypatch.setattr(time, "time", lambda: END / 1000)
    monkeypatch.setattr(time, "time_ns", lambda: END * 1_000_000)
    requests = []

    class BrokenPublic:
        def get(self, url, params):
            requests.append(url)
            if len(requests) == 1:
                raise TypeError("bad response")
            tail = {"start": str(END // 1000), "low": "9", "high": "14", "open": "10", "close": "13", "volume": "5"}
            return {"candles": [tail]}

    _, signals = _public_readers(BrokenPublic())
    with pytest.raises(cli.CandleFetchError, match="TypeError"):
        signals("coinbase", PAIR)
    assert len(requests) == 1
