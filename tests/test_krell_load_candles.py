"""Krell can load public price data (M39.2).

``load_candles`` fetches public candles through the existing public fetchers,
writes the local cache, and says what loaded. It uses no keys. Fakes only: a
fake transport stands in for each venue's public endpoint and the TLS seam
stands in for Kraken's, so no test touches the network. Every candle is
synthetic.
"""

from __future__ import annotations

import json
import time
import urllib.error
from decimal import Decimal
from pathlib import Path

import anyio
import pytest
from mcp import Client
from mcp.types import Implementation

from krellbot import tls
from krellbot.agent import tools_research
from krellbot.agent.actors import KRELL, Actor
from krellbot.agent.assemble import build_agent_core
from krellbot.agent.confirm import ConfirmLedger
from krellbot.agent.core import PROVIDER_SAFE_KEYWORDS, AgentToolCore
from krellbot.agent.tools_research import (
    LOAD_DEFAULT_BARS,
    LOAD_MAX_BARS,
    LOAD_MIN_BARS,
    LOAD_TIMEFRAMES,
    LOAD_VENUES,
    TOOL_LOAD_CANDLES,
)
from krellbot.data import cache as cache_mod
from krellbot.data.cache import read_cache, write_cache
from krellbot.mcp import stdio as mcp_stdio
from krellbot.pack.model import Candle
from tests.fakes.paper_time import pin_observation
from tests.test_agent_read_tools import _arm
from tests.test_krell_loop_api import Client as LoopClient
from tests.test_krell_loop_api import ScriptedModel, reply_text, reply_tools
from tests.test_krell_loop_api import _connect as connect_model
from tests.test_krell_loop_api import _of as events_of

pytestmark = pytest.mark.usefixtures("fresh_keyring")

# A synthetic, 4h-aligned start in the past, so every bar is closed.
BASE_MS = 1_699_977_600_000
H4 = 14_400_000
CURSOR = Actor.mcp("cursor")


def _ts(index: int) -> int:
    return BASE_MS + index * H4


def _candles(count: int, *, start: int = 0) -> list[Candle]:
    return [Candle(_ts(start + i), Decimal(10), Decimal(12), Decimal(9), Decimal(11), Decimal(5)) for i in range(count)]


def _mexc_rows(count: int, *, start: int = 0) -> list[list]:
    return [[_ts(start + i), "10", "12", "9", "11", "5", _ts(start + i) + H4, "50"] for i in range(count)]


def _binance_rows(count: int, *, start: int = 0) -> list[list]:
    return [
        [_ts(start + i), "10", "12", "9", "11", "5", _ts(start + i) + H4, "50", 3, "1", "1", "0"] for i in range(count)
    ]


def _coinbase_rows(count: int) -> list[dict]:
    return [
        {"start": str(_ts(i) // 1000), "low": "9", "high": "12", "open": "10", "close": "11", "volume": "5"}
        for i in range(count)
    ]


class FakeGetTransport:
    """The ``get(url, headers)`` public transport of Binance and MEXC."""

    def __init__(self, payload: object):
        self.payload = payload
        self.urls: list[str] = []

    def get(self, url: str, headers: dict) -> object:
        self.urls.append(url)
        assert headers == {}
        return self.payload


class FakeCoinbaseTransport:
    """One page of candles, then an empty page (the fetcher stops on it)."""

    def __init__(self, rows: list[dict]):
        self.rows = rows
        self.calls: list[tuple[str, dict]] = []

    def get(self, url: str, params: dict) -> dict:
        self.calls.append((url, dict(params)))
        return {"candles": self.rows if len(self.calls) == 1 else []}


def _use_transport(monkeypatch, transport: object) -> None:
    monkeypatch.setattr(tools_research, "public_transport_for", lambda venue: transport)


def _core(home: Path, **kwargs) -> AgentToolCore:
    return build_agent_core(home, **kwargs)


def _load(home: Path, actor: Actor = CURSOR, **params) -> dict:
    params = {"venue": "mexc", "pair": "BTC/USDT", "timeframe": "4h", **params}
    return _core(home).call(actor, TOOL_LOAD_CANDLES, params)


# ---- happy path, one per venue ----------------------------------------------


def test_mexc_candles_load_into_the_cache_and_are_reported(home: Path, monkeypatch):
    transport = FakeGetTransport(_mexc_rows(60))
    _use_transport(monkeypatch, transport)

    result = _load(home, bars=50)

    assert result["ok"] is True, result
    assert result["tool"] == TOOL_LOAD_CANDLES
    assert result["venue"] == "mexc"
    assert result["pair"] == "BTC/USDT"
    assert result["timeframe"] == "4h"
    assert result["bars_loaded"] == 50
    assert result["first_ts"] == _ts(10)
    assert result["last_ts"] == _ts(59)
    assert result["gaps"] == 0
    assert "interval=4h" in transport.urls[0] and "symbol=BTCUSDT" in transport.urls[0]
    cached = read_cache(home, "mexc", "BTCUSDT", "4h")
    assert cached is not None
    assert [c.ts_ms for c in cached[0]] == [_ts(i) for i in range(10, 60)]


def test_binance_candles_load_into_the_cache(home: Path, monkeypatch):
    transport = FakeGetTransport(_binance_rows(60))
    _use_transport(monkeypatch, transport)

    result = _load(home, venue="binance", bars=50)

    assert result["ok"] is True, result
    assert (result["venue"], result["bars_loaded"]) == ("binance", 50)
    assert "symbol=BTCUSDT" in transport.urls[0]
    assert read_cache(home, "binance", "BTCUSDT", "4h") is not None


def test_coinbase_candles_load_into_the_cache(home: Path, monkeypatch):
    transport = FakeCoinbaseTransport(_coinbase_rows(60))
    _use_transport(monkeypatch, transport)

    result = _load(home, venue="coinbase", pair="BTC/USD", bars=50)

    assert result["ok"] is True, result
    assert (result["pair"], result["bars_loaded"]) == ("BTC/USD", 50)
    assert transport.calls[0][0].endswith("/products/BTC-USD/candles")
    assert transport.calls[0][1]["granularity"] == "FOUR_HOUR"
    assert read_cache(home, "coinbase", "BTC-USD", "4h") is not None


def test_kraken_candles_load_through_the_public_fetch(home: Path, monkeypatch):
    requested: list[str] = []
    rows = [[_ts(i) // 1000, "10", "12", "9", "11", "10.5", "5", 3] for i in range(60)]
    body = json.dumps({"error": [], "result": {"XXBTZUSD": rows, "last": rows[-1][0]}}).encode()

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *exc_info) -> bool:
            return False

        def read(self) -> bytes:
            return body

    def fake_urlopen(req, timeout):
        requested.append(req.full_url)
        return Response()

    monkeypatch.setattr(tls, "urlopen", fake_urlopen)

    result = _load(home, venue="kraken", pair="BTC/USD", bars=50)

    assert result["ok"] is True, result
    assert result["bars_loaded"] == 50
    assert requested == ["https://api.kraken.com/0/public/OHLC?pair=XXBTZUSD&interval=240"]
    assert read_cache(home, "kraken", "XXBTZUSD", "4h") is not None


def test_an_injected_fetch_serves_the_call_and_gets_the_venue_symbol(home: Path):
    seen: list[tuple] = []

    def fetch(venue: str, pair: str, timeframe: str) -> list[Candle]:
        seen.append((venue, pair, timeframe))
        return _candles(80)

    result = build_agent_core(home, fetch=fetch).call(
        CURSOR, TOOL_LOAD_CANDLES, {"venue": "coinbase", "pair": "eth/usd", "timeframe": "1d"}
    )

    assert result["ok"] is True, result
    assert seen == [("coinbase", "ETH-USD", "1d")]
    assert (result["pair"], result["bars_loaded"]) == ("ETH/USD", 80)


def test_the_result_is_market_data_with_no_simulated_label(home: Path, monkeypatch):
    _use_transport(monkeypatch, FakeGetTransport(_mexc_rows(60)))

    result = _load(home, bars=50)

    assert result["labels"] == []
    assert "simulated" not in json.dumps(result).lower()


def test_gaps_are_counted_and_missing_bars_do_not_fail_the_load(home: Path, monkeypatch):
    rows = _mexc_rows(40) + _mexc_rows(30, start=44)  # four bars missing in the middle
    _use_transport(monkeypatch, FakeGetTransport(rows))

    result = _load(home, bars=70)

    assert result["ok"] is True, result
    assert (result["bars_loaded"], result["gaps"]) == (70, 4)


def test_fewer_bars_than_asked_are_reported_as_loaded_not_refused(home: Path, monkeypatch):
    _use_transport(monkeypatch, FakeGetTransport(_mexc_rows(55)))

    result = _load(home, bars=500)

    assert result["ok"] is True, result
    assert result["bars_loaded"] == 55


# ---- the cache feeds the other tools ---------------------------------------


def test_market_snapshot_succeeds_after_the_candles_load(home: Path, monkeypatch):
    core = _core(home)
    _use_transport(monkeypatch, FakeGetTransport(_mexc_rows(60)))
    before = core.call(CURSOR, "market_snapshot", {"venue": "mexc", "pair": "BTC/USDT", "timeframe": "4h"})
    assert before["code"] == "market_snapshot_not_found"

    loaded = core.call(CURSOR, TOOL_LOAD_CANDLES, {"venue": "mexc", "pair": "BTC/USDT", "timeframe": "4h", "bars": 50})
    snapshot = core.call(CURSOR, "market_snapshot", {"venue": "mexc", "pair": "BTC/USDT", "timeframe": "4h", "bars": 5})

    assert loaded["ok"] is True
    assert snapshot["ok"] is True, snapshot
    assert snapshot["rows_total"] == 50
    assert [c["ts_ms"] for c in snapshot["candles"]] == [_ts(i) for i in range(55, 60)]
    # The venue's own symbol reads the same market.
    native = core.call(CURSOR, "market_snapshot", {"venue": "mexc", "pair": "BTCUSDT", "timeframe": "4h", "bars": 5})
    assert native["ok"] is True and native["dataset_sha256"] == snapshot["dataset_sha256"]


def test_a_snapshot_asked_by_human_pair_finds_the_arm_of_the_serving_symbol(home: Path, monkeypatch):
    _arm(home, venue="kraken", pair="XXBTZUSD")
    write_cache(home, "kraken", "XXBTZUSD", "4h", _candles(60))
    core = _core(home)

    human = core.call(CURSOR, "market_snapshot", {"venue": "kraken", "pair": "BTC/USD", "timeframe": "4h"})
    native = core.call(CURSOR, "market_snapshot", {"venue": "kraken", "pair": "XXBTZUSD", "timeframe": "4h"})

    assert human["ok"] is True and native["ok"] is True
    assert native["armed_on_paper"] is True
    assert human["armed_on_paper"] is True
    assert human["pair"] == "BTC/USD"


def test_the_result_names_a_cache_file_backtest_can_read(home: Path, monkeypatch):
    _use_transport(monkeypatch, FakeGetTransport(_mexc_rows(60)))

    result = _load(home, bars=50)

    assert result["dataset_csv"] == "cache/mexc__BTCUSDT__4h.csv"
    assert tools_research.dataset_bars(home, result["dataset_csv"]) == 50


def test_new_candles_extend_an_overlapping_cache(home: Path, monkeypatch):
    write_cache(home, "mexc", "BTCUSDT", "4h", _candles(60))  # bars 0..59
    _use_transport(monkeypatch, FakeGetTransport(_mexc_rows(60, start=30)))  # bars 30..89

    result = _load(home, bars=60)

    assert result["ok"] is True
    assert (result["bars_loaded"], result["first_ts"], result["last_ts"]) == (60, _ts(30), _ts(89))
    assert "replaced" not in result
    merged, _digest = read_cache(home, "mexc", "BTCUSDT", "4h")
    assert [c.ts_ms for c in merged] == [_ts(i) for i in range(90)]


def test_a_disjoint_load_never_silently_replaces_a_longer_cached_series(home: Path, monkeypatch):
    write_cache(home, "mexc", "BTCUSDT", "4h", _candles(200))  # bars 0..199
    before = cache_mod.cache_path(home, "mexc", "BTCUSDT", "4h").read_bytes()
    _use_transport(monkeypatch, FakeGetTransport(_mexc_rows(60, start=500)))  # a hole far from the cache

    result = _load(home, bars=60)

    assert result["ok"] is False
    assert result["code"] == "load_candles_would_replace"
    assert "200 bars from 2023-11-14 to 2023-12-17" in result["message"]
    assert "60 bars from" in result["message"]
    assert "ask the person" in result["message"].lower() and "replace_disjoint" in result["message"]
    assert cache_mod.cache_path(home, "mexc", "BTCUSDT", "4h").read_bytes() == before


def test_replace_disjoint_replaces_after_the_person_agrees_and_names_the_kept_copy(home: Path, monkeypatch):
    write_cache(home, "mexc", "BTCUSDT", "4h", _candles(200))
    old_bytes = cache_mod.cache_path(home, "mexc", "BTCUSDT", "4h").read_bytes()
    _use_transport(monkeypatch, FakeGetTransport(_mexc_rows(60, start=500)))

    result = _load(home, bars=60, replace_disjoint=True)

    assert result["ok"] is True, result
    assert result["replaced"]["bars"] == 200
    kept = home / result["replaced"]["dataset_csv"]
    assert kept.read_bytes() == old_bytes
    assert result["replaced"]["dataset_csv"].startswith("datasets/imported/")
    replaced, _digest = read_cache(home, "mexc", "BTCUSDT", "4h")
    assert [c.ts_ms for c in replaced] == [_ts(i) for i in range(500, 560)]


def test_a_disjoint_load_of_at_least_as_many_bars_replaces_a_shorter_series_without_asking(home: Path, monkeypatch):
    write_cache(home, "mexc", "BTCUSDT", "4h", _candles(50))
    _use_transport(monkeypatch, FakeGetTransport(_mexc_rows(60, start=500)))

    result = _load(home, bars=60)

    assert result["ok"] is True
    assert result["replaced"]["bars"] == 50
    assert read_cache(home, "mexc", "BTCUSDT", "4h")[0][0].ts_ms == _ts(500)


def test_replace_disjoint_must_be_a_boolean(home: Path):
    result = build_agent_core(home, fetch=lambda *_a: _candles(80)).call(
        CURSOR, TOOL_LOAD_CANDLES, {"venue": "mexc", "pair": "BTC/USDT", "timeframe": "4h", "replace_disjoint": "yes"}
    )

    assert result["code"] == "mcp_invalid_request"
    assert "replace_disjoint" in result["message"]


def test_coinbase_load_drops_the_bar_still_forming(home: Path, monkeypatch):
    pin_observation(monkeypatch, time.time_ns())
    now_ms = time.time_ns() // 1_000_000
    forming = now_ms - now_ms % H4
    rows = [
        {"start": str((forming - i * H4) // 1000), "low": "9", "high": "12", "open": "10", "close": "11", "volume": "5"}
        for i in range(60)
    ]
    _use_transport(monkeypatch, FakeCoinbaseTransport(rows))

    result = _load(home, venue="coinbase", pair="BTC/USD", bars=50)

    assert result["ok"] is True, result
    assert result["last_ts"] == forming - H4
    assert read_cache(home, "coinbase", "BTC-USD", "4h")[0][-1].ts_ms == forming - H4


# ---- refusals ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("params", "word"),
    [
        ({"venue": "ftx"}, "venue"),
        ({"venue": 7}, "venue"),
        ({"pair": "BTCUSD"}, "pair"),
        ({"pair": "BTC/USD; rm -rf"}, "pair"),
        ({"pair": ""}, "pair"),
        ({"timeframe": "5m"}, "timeframe"),
        ({"timeframe": None}, "timeframe"),
    ],
)
def test_an_unsupported_venue_pair_or_timeframe_is_refused_without_a_fetch(home: Path, params: dict, word: str):
    def fetch(*_args):
        raise AssertionError("no fetch for an unsupported request")

    base = {"venue": "coinbase", "pair": "BTC/USD", "timeframe": "4h"}
    result = build_agent_core(home, fetch=fetch).call(CURSOR, TOOL_LOAD_CANDLES, {**base, **params})

    assert result["ok"] is False
    assert result["code"] == "load_candles_unsupported"
    assert word in result["message"]


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.URLError("no route"),
        TimeoutError("slow"),
        urllib.error.HTTPError("https://venue.test", 503, "down", {}, None),
        RuntimeError("coinbase: pagination exceeded"),
    ],
)
def test_an_unreachable_venue_is_unavailable_and_asked_once(home: Path, error: Exception):
    calls: list[tuple] = []

    def fetch(*args):
        calls.append(args)
        raise error

    result = build_agent_core(home, fetch=fetch).call(
        CURSOR, TOOL_LOAD_CANDLES, {"venue": "kraken", "pair": "BTC/USD", "timeframe": "1h"}
    )

    assert result["code"] == "load_candles_unavailable"
    assert len(calls) == 1
    assert str(error) not in result["message"]
    assert read_cache(home, "kraken", "XXBTZUSD", "1h") is None


def test_a_rate_limited_venue_is_unavailable_and_says_so(home: Path):
    def fetch(*_args):
        raise urllib.error.HTTPError("https://venue.test", 429, "slow down", {}, None)

    result = build_agent_core(home, fetch=fetch).call(
        CURSOR, TOOL_LOAD_CANDLES, {"venue": "kraken", "pair": "BTC/USD", "timeframe": "1h"}
    )

    assert result["code"] == "load_candles_unavailable"
    assert "rate" in result["message"].lower()


@pytest.mark.parametrize(
    "fetch",
    [
        lambda *_a: [],
        lambda *_a: None,
        lambda *_a: (_ for _ in ()).throw(ValueError("kraken: expected exactly one pair key, got 0")),
        lambda *_a: (_ for _ in ()).throw(urllib.error.HTTPError("https://venue.test", 404, "no", {}, None)),
    ],
)
def test_a_venue_with_no_data_for_the_market_is_refused_and_caches_nothing(home: Path, fetch):
    result = build_agent_core(home, fetch=fetch).call(
        CURSOR, TOOL_LOAD_CANDLES, {"venue": "kraken", "pair": "BTC/USD", "timeframe": "1h"}
    )

    assert result["code"] == "load_candles_no_data"
    assert read_cache(home, "kraken", "XXBTZUSD", "1h") is None


def test_a_failed_load_leaves_an_existing_cache_alone(home: Path):
    write_cache(home, "kraken", "XXBTZUSD", "1h", _candles(60))
    before = cache_mod.cache_path(home, "kraken", "XXBTZUSD", "1h").read_bytes()

    def fetch(*_args):
        raise urllib.error.URLError("down")

    build_agent_core(home, fetch=fetch).call(
        CURSOR, TOOL_LOAD_CANDLES, {"venue": "kraken", "pair": "BTC/USD", "timeframe": "1h"}
    )

    assert cache_mod.cache_path(home, "kraken", "XXBTZUSD", "1h").read_bytes() == before


def test_missing_data_refusals_name_load_candles_as_the_next_step(home: Path):
    core = _core(home)

    snapshot = core.call(CURSOR, "market_snapshot", {"venue": "kraken", "pair": "BTC/USD", "timeframe": "4h"})
    assert snapshot["code"] == "market_snapshot_not_found"
    assert snapshot["message"] == (
        "No cached candles for this venue, pair and timeframe yet. Load them with load_candles first."
    )

    pack = home / "packs" / "p.json"
    pack.parent.mkdir(parents=True)
    pack.write_text("{}", encoding="utf-8")
    backtest = core.call(CURSOR, "backtest", {"pack_path": "packs/p.json"})
    assert backtest["code"] == "no_dataset_and_no_fetch"
    assert "load_candles" in backtest["message"]


# ---- bars bounds -------------------------------------------------------------


def test_bars_default_to_500_and_the_bounds_are_50_to_1500():
    assert (LOAD_MIN_BARS, LOAD_DEFAULT_BARS, LOAD_MAX_BARS) == (50, 500, 1500)


@pytest.mark.parametrize("bars", [49, 0, -5, 1501, 10_000, 50.5, "500", True, [500]])
def test_bars_outside_50_to_1500_or_not_a_whole_number_are_refused(home: Path, bars: object):
    def fetch(*_args):
        raise AssertionError("no fetch for bad bars")

    result = build_agent_core(home, fetch=fetch).call(
        CURSOR, TOOL_LOAD_CANDLES, {"venue": "kraken", "pair": "BTC/USD", "timeframe": "1h", "bars": bars}
    )

    assert result["code"] == "mcp_invalid_request"
    assert "50" in result["message"] and "1500" in result["message"]


@pytest.mark.parametrize("bars", [50, 1500])
def test_the_bounds_themselves_are_accepted(home: Path, bars: int):
    result = build_agent_core(home, fetch=lambda *_a: _candles(1600)).call(
        CURSOR, TOOL_LOAD_CANDLES, {"venue": "kraken", "pair": "BTC/USD", "timeframe": "4h", "bars": bars}
    )

    assert result["ok"] is True
    assert result["bars_loaded"] == bars


def test_bars_default_to_500_when_unsent(home: Path):
    result = build_agent_core(home, fetch=lambda *_a: _candles(900)).call(
        CURSOR, TOOL_LOAD_CANDLES, {"venue": "kraken", "pair": "BTC/USD", "timeframe": "4h"}
    )

    assert result["bars_loaded"] == 500


# ---- the tool's shape ----------------------------------------------------------


def test_load_candles_is_a_heavy_research_tool_with_a_provider_safe_schema(home: Path):
    spec = next(s for s in _core(home).specs(KRELL) if s.name == TOOL_LOAD_CANDLES)

    assert (spec.effect, spec.cost, spec.labels) == ("research", "heavy", ())
    schema = spec.input_schema
    assert schema["required"] == ["venue", "pair", "timeframe"]
    props = schema["properties"]
    assert props["venue"] == {"type": "string", "enum": list(LOAD_VENUES), "description": props["venue"]["description"]}
    assert props["timeframe"]["enum"] == list(LOAD_TIMEFRAMES)
    assert (props["bars"]["minimum"], props["bars"]["maximum"]) == (50, 1500)

    def keys(node: object) -> set[str]:
        if isinstance(node, dict):
            found = set(node)
            for name, child in node.items():
                found |= keys(child) if name != "properties" else {k for c in child.values() for k in keys(c)}
            return found
        if isinstance(node, list):
            return {k for item in node for k in keys(item)}
        return set()

    assert keys(schema) <= PROVIDER_SAFE_KEYWORDS
    for typed in (props["venue"], props["timeframe"]):
        assert typed["type"] == "string"


def test_mcp_clients_are_offered_load_candles_and_it_asks_no_key(home: Path, monkeypatch):
    _use_transport(monkeypatch, FakeGetTransport(_mexc_rows(60)))
    server = mcp_stdio.build_server(home, clock=lambda: 1_700_000_100)

    async def session() -> tuple[list, dict]:
        info = Implementation(name="Cursor", version="1.0.0")
        async with Client(server, client_info=info, mode="legacy") as client:
            listing = await client.list_tools()
            called = await client.call_tool(
                TOOL_LOAD_CANDLES, {"venue": "mexc", "pair": "BTC/USDT", "timeframe": "4h", "bars": 50}
            )
            return listing.tools, json.loads(called.content[0].text)

    tools, result = anyio.run(session)

    listed = {tool.name: tool for tool in tools}
    assert listed[TOOL_LOAD_CANDLES].input_schema == tools_research.load_candles_spec().input_schema
    assert result["ok"] is True and result["bars_loaded"] == 50
    assert "key" not in json.dumps(listed[TOOL_LOAD_CANDLES].input_schema).lower()


# ---- the workstation asks first -------------------------------------------------


def test_krell_gets_a_confirm_ticket_and_nothing_loads_until_it_is_spent(home: Path):
    fetched: list[tuple] = []

    def fetch(*args):
        fetched.append(args)
        return _candles(80)

    core = build_agent_core(home, fetch=fetch, confirm=ConfirmLedger())
    params = {"venue": "kraken", "pair": "BTC/USD", "timeframe": "4h", "bars": 60}

    asked = core.call(KRELL, TOOL_LOAD_CANDLES, params)

    assert asked["effect"] == "needs_confirm"
    assert fetched == []
    assert read_cache(home, "kraken", "XXBTZUSD", "4h") is None

    done = core.call(KRELL, TOOL_LOAD_CANDLES, params, confirm_token=asked["confirm"]["ticket_id"])

    assert done["ok"] is True and done["bars_loaded"] == 60
    assert len(fetched) == 1
    assert read_cache(home, "kraken", "XXBTZUSD", "4h") is not None


def test_the_confirm_card_shows_the_default_bars_and_a_heavy_estimate(home: Path):
    fetched: list[tuple] = []
    core = build_agent_core(home, fetch=lambda *a: fetched.append(a) or _candles(900), confirm=ConfirmLedger())
    sent = {"venue": "kraken", "pair": "BTC/USD", "timeframe": "4h"}

    asked = core.call(KRELL, TOOL_LOAD_CANDLES, sent)

    assert asked["effect"] == "needs_confirm"
    assert asked["confirm"]["params"] == {**sent, "bars": LOAD_DEFAULT_BARS}
    assert (asked["confirm"]["estimate"]["cost"], asked["confirm"]["estimate"]["bars"]) == ("heavy", 500)
    assert fetched == []
    # The ticket is bound to the filled params, and the same call as sent spends it.
    done = core.call(KRELL, TOOL_LOAD_CANDLES, sent, confirm_token=asked["confirm"]["ticket_id"])
    assert done["ok"] is True and done["bars_loaded"] == 500


def test_a_null_bars_is_not_sent_so_the_card_shows_the_default_that_runs(home: Path):
    core = build_agent_core(home, fetch=lambda *_a: _candles(900), confirm=ConfirmLedger())
    sent = {"venue": "kraken", "pair": "BTC/USD", "timeframe": "4h", "bars": None}

    asked = core.call(KRELL, TOOL_LOAD_CANDLES, sent)

    assert asked["confirm"]["params"]["bars"] == 500
    assert asked["confirm"]["estimate"]["bars"] == 500
    done = core.call(KRELL, TOOL_LOAD_CANDLES, sent, confirm_token=asked["confirm"]["ticket_id"])
    assert done["ok"] is True and done["bars_loaded"] == 500


def test_the_confirm_card_carries_replace_disjoint_when_krell_sets_it(home: Path):
    core = build_agent_core(home, fetch=lambda *_a: _candles(80), confirm=ConfirmLedger())
    sent = {"venue": "kraken", "pair": "BTC/USD", "timeframe": "4h", "replace_disjoint": True}

    asked = core.call(KRELL, TOOL_LOAD_CANDLES, sent)

    assert asked["confirm"]["params"]["replace_disjoint"] is True
    assert asked["confirm"]["params"]["bars"] == 500


@pytest.mark.parametrize(
    ("fresh", "joins"),
    [
        ((20, 25), True),  # starts one step after the cached last bar: adjacent
        ((19, 25), True),  # one-bar overlap at the high end
        ((21, 25), False),  # a one-bar gap at the high end
        ((4, 9), True),  # ends one step before the cached first bar: adjacent
        ((4, 10), True),  # one-bar overlap at the low end
        ((4, 8), False),  # a one-bar gap at the low end
        ((0, 100), True),  # contains the cache
    ],
)
def test_new_bars_join_a_cached_series_only_when_they_touch_or_overlap_it(fresh: tuple[int, int], joins: bool):
    cached = _candles(10, start=10)  # bars 10..19
    first, last = fresh

    assert tools_research._joins(cached, _candles(last - first + 1, start=first), "4h") is joins


def test_the_workstation_shows_a_confirm_card_then_loads_on_confirm(home: Path, monkeypatch):
    fetched: list[tuple] = []

    def fetch(venue: str, pair: str, timeframe: str) -> list[Candle]:
        fetched.append((venue, pair, timeframe))
        return _candles(80)

    monkeypatch.setattr(tools_research, "default_public_fetch", fetch)
    connect_model(home)
    params = {"venue": "kraken", "pair": "BTC/USD", "timeframe": "4h", "bars": 60}
    model = ScriptedModel([reply_tools(("load_candles", params))])
    client = LoopClient(home, model)

    events = client.stream("/api/v1/krell/messages", {"text": "Load some Bitcoin prices."})

    [card] = events_of(events, "confirm_request")
    assert card["confirm"]["tool"] == TOOL_LOAD_CANDLES
    assert card["confirm"]["params"] == params
    assert fetched == []

    model.then(reply_text("Loaded."))
    after = client.stream("/api/v1/krell/confirm", {"ticket_id": card["confirm"]["ticket_id"], "decision": "confirm"})

    [result] = events_of(after, "tool_result")
    assert result["result"]["ok"] is True
    assert result["result"]["tool"] == TOOL_LOAD_CANDLES
    assert result["result"]["bars_loaded"] == 60
    assert fetched == [("kraken", "XXBTZUSD", "4h")]
    assert read_cache(home, "kraken", "XXBTZUSD", "4h") is not None
