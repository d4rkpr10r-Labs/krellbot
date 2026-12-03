"""History requests through Krell's normal cache-writing tool using native GET envelopes."""

import urllib.error
from urllib.parse import parse_qs, urlsplit

import pytest

from krellbot.data import spot_public
from krellbot.data.cache import read_cache
from krellbot.data.candles import TF_MS
from tests.test_krell_load_candles import _load, _use_transport
from tests.test_public_spot_feeds import row

NOW = 1_800_000_000_000
STEP = TF_MS["1h"]
SYMBOLS = {"okx": "SOL-USDT", "bybit": "SOLUSDT"}


class PublicPages:
    def __init__(self, venue, *, fault=None, oldest=1600, gap=None):
        self.venue = venue
        self.queries = []
        self.fault = fault
        self.oldest = oldest
        self.gap = gap

    def get(self, url, headers):
        parts = urlsplit(url)
        assert headers == {} and parts.scheme == "https"
        query = {key: values[0] for key, values in parse_qs(parts.query).items()}
        self.queries.append(query)
        limit = int(query["limit"])
        if self.venue == "okx":
            assert parts.netloc + parts.path == "www.okx.com/api/v5/market/history-candles"
            assert query["instId"] == "SOL-USDT" and query["bar"] == "1H" and limit <= 300
            boundary = int(query["after"]) if "after" in query else None
        else:
            assert parts.netloc + parts.path == "api.bybit.com/v5/market/kline"
            assert query["category"] == "spot" and query["symbol"] == "SOLUSDT"
            assert query["interval"] == "60" and limit <= 1000
            boundary = int(query["end"]) + 1 if "end" in query else None
        if boundary is not None and self.fault == "rate_limit":
            raise urllib.error.HTTPError(url, 429, "limit", {}, None)
        # Return the boundary row again (some venues overlap pages). Older
        # rows follow in reverse chronological order, with one optional gap.
        start = 0 if boundary is None else (NOW - boundary) // STEP
        stamps = [NOW - age * STEP for age in range(start, self.oldest + 1) if age != self.gap][:limit]
        if boundary is not None and start >= self.oldest:
            stamps = []
        if self.fault == "small_pages":
            stamps = stamps[:100]
        rows = [row(self.venue, stamp, forming=stamp == NOW) for stamp in stamps]
        if boundary is not None and self.fault == "conflict":
            rows[0][4] = "12"
        if boundary is not None and self.fault == "stuck":
            rows = [rows[0]] * limit
        if self.fault == "duplicate_pages":
            first = 0 if boundary is None else start + 1
            rows = [row(self.venue, NOW - first * STEP)] * limit
        if self.venue == "okx":
            return {"code": "0", "data": rows}
        return {"retCode": 0, "result": {"category": "spot", "symbol": "SOLUSDT", "list": rows}}


@pytest.fixture(autouse=True)
def fixed_clock(monkeypatch):
    monkeypatch.setattr(spot_public.time, "time_ns", lambda: NOW * 1_000_000)


@pytest.mark.parametrize("venue", SYMBOLS)
def test_native_history_pages_follow_exchange_open_times_preserving_gaps_and_exact_cache(home, monkeypatch, venue):
    public = PublicPages(venue, gap=325)
    _use_transport(monkeypatch, public)
    result = _load(home, venue=venue, pair="SOL/USDT", timeframe="1h", bars=1500)
    assert result["ok"], result
    assert (result["bars_requested"], result["bars_loaded"], result["bars_shortfall"]) == (1500, 1500, 0)
    assert result["pages_read"] == len(public.queries) == (6 if venue == "okx" else 2)
    assert result["history_end"] == "complete" and result["gaps"] == 1
    assert result["first_ts"] == NOW - 1501 * STEP and result["last_ts"] == NOW - STEP
    cached, _ = read_cache(home, venue, SYMBOLS[venue], "1h")
    assert [c.ts_ms for c in cached] == [NOW - n * STEP for n in range(1501, 0, -1) if n != 325]
    first_page_oldest = NOW - (299 if venue == "okx" else 1000) * STEP
    cursor = public.queries[1]["after" if venue == "okx" else "end"]
    assert int(cursor) == first_page_oldest - (venue == "bybit")


@pytest.mark.parametrize("venue", SYMBOLS)
def test_short_native_history_discloses_only_received_observations(home, monkeypatch, venue):
    _use_transport(monkeypatch, PublicPages(venue, oldest=60))
    result = _load(home, venue=venue, pair="SOL/USDT", timeframe="1h", bars=500)
    assert result["ok"] and result["bars_shortfall"] == 440
    assert result["history_end"] == "provider_page_end" and result["pages_read"] == 2
    assert result["bars_cached"] == result["bars_loaded"] == 60


def test_short_intermediate_pages_can_still_satisfy_the_horizon(home, monkeypatch):
    public = PublicPages("bybit", fault="small_pages")
    _use_transport(monkeypatch, public)
    result = _load(home, venue="bybit", pair="SOL/USDT", timeframe="1h", bars=500)
    assert result["ok"] and result["bars_loaded"] == 500
    assert result["pages_read"] == 6 and result["history_end"] == "complete"


@pytest.mark.parametrize("venue", SYMBOLS)
@pytest.mark.parametrize("fault", ["conflict", "stuck", "rate_limit"])
def test_later_page_failure_preserves_previous_cache_without_a_retry(home, monkeypatch, venue, fault):
    public = PublicPages(venue)
    _use_transport(monkeypatch, public)
    assert _load(home, venue=venue, pair="SOL/USDT", timeframe="1h", bars=50)["ok"]
    cached = read_cache(home, venue, SYMBOLS[venue], "1h")
    public.queries.clear()
    public.fault = fault
    failed = _load(home, venue=venue, pair="SOL/USDT", timeframe="1h", bars=1500)
    assert not failed["ok"]
    assert len(public.queries) == 2 and cached == read_cache(home, venue, SYMBOLS[venue], "1h")
    if fault == "rate_limit":
        assert "rate-limit" in failed["message"]


def test_duplicate_heavy_pages_stop_at_the_budget_without_inventing_history(home, monkeypatch):
    public = PublicPages("okx", fault="duplicate_pages")
    _use_transport(monkeypatch, public)
    result = _load(home, venue="okx", pair="SOL/USDT", timeframe="1h", bars=1500)
    assert result["ok"]
    assert len(public.queries) == result["pages_read"] == spot_public.MAX_HISTORY_PAGES
    assert result["history_end"] == "request_limit" and result["bars_loaded"] == result["pages_read"] - 1
    assert result["bars_shortfall"] == 1500 - result["bars_loaded"]


@pytest.mark.parametrize("bars", [True, 0, 1501])
def test_direct_history_reader_bounds_before_network(bars):
    public = PublicPages("okx")
    with pytest.raises(ValueError):
        spot_public.fetch_spot_history("okx", "SOL-USDT", "1h", public, bars=bars)
    assert public.queries == []
