"""``market_snapshot`` names the cached file ``backtest`` needs (M39.23).

In J9, after the person pressed Not now on ``load_candles``, no tool result
named the cached candles' file, so a model could not pass ``dataset_csv`` to
``backtest``. ``market_snapshot`` now returns ``dataset_csv`` when candles are
cached for the market: the same home-relative path ``load_candles`` returns,
built by the same cache helper. With nothing cached it carries no
``dataset_csv`` and the refusal is unchanged.

Fakes only: synthetic candles written the way the offline import writes them,
the fake keyring and an isolated home. Backtest numbers are fixtures, never
market performance.
"""

from __future__ import annotations

import math
from decimal import Decimal
from pathlib import Path, PurePosixPath

import pytest

from krellbot.agent import tools_research
from krellbot.agent.actors import KRELL, Actor
from krellbot.agent.assemble import build_agent_core
from krellbot.agent.core import PROVIDER_SAFE_KEYWORDS
from krellbot.application.strategy import StrategyDraftService
from krellbot.data.cache import write_cache
from krellbot.pack.model import Candle
from tests.test_mcp_stdio_server import _payload, _with_client

pytestmark = pytest.mark.usefixtures("fresh_keyring")

HOUR_MS = 3_600_000
START_MS = 1_767_571_200_000
BARS = 300
CURSOR = Actor.mcp("cursor")
MARKET = {"venue": "kraken", "pair": "BTC/USD", "timeframe": "1h"}


def _import_candles(home: Path) -> None:
    """Candles in the cache under Kraken's own symbol, as ``krellbot data import`` files them."""
    candles = []
    previous = 50_000.0
    for index in range(BARS):
        close = 50_000 + 1_500 * math.sin(index / 9) + 700 * math.sin(index / 3.7)
        high, low = max(previous, close) + 50, min(previous, close) - 50
        values = (previous, high, low, close)
        candles.append(Candle(START_MS + index * HOUR_MS, *(Decimal(f"{v:.1f}") for v in values), Decimal(10)))
        previous = close
    write_cache(home, "kraken", "XXBTZUSD", "1h", candles)


def _revision(home: Path) -> str:
    pack = {
        "schema_version": 1,
        "id": "synthetic-cross-9-21",
        "version": "1.0.0",
        "label": "Synthetic cross 9/21",
        "author": "krellbot dataset discovery tests",
        "timeframe": "1h",
        "indicators": {
            "fast": {"fn": "ema", "src": "close", "len": 9},
            "slow": {"fn": "sma", "src": "close", "len": 21},
        },
        "entry": ["fast", "crosses_above", "slow"],
        "exit": ["fast", "crosses_below", "slow"],
        "risk": {"max_account_pct": 2, "stop": {"type": "pct", "pct": 4}},
        "markets": [{"venue": "kraken", "pair": "BTCUSD"}],
    }
    return StrategyDraftService(home).create(pack)["revision_id"]


def _keywords(node: object) -> set[str]:
    """Every schema keyword, at any depth (property names are not keywords)."""
    if isinstance(node, dict):
        found = set(node)
        for name, child in node.items():
            found |= {k for c in child.values() for k in _keywords(c)} if name == "properties" else _keywords(child)
        return found
    if isinstance(node, list):
        return {k for item in node for k in _keywords(item)}
    return set()


def test_the_snapshot_of_imported_candles_names_a_file_backtest_accepts_and_runs(home: Path):
    _import_candles(home)
    core = build_agent_core(home)

    snapshot = core.call(KRELL, "market_snapshot", {**MARKET, "bars": 5})
    assert snapshot["ok"] is True, snapshot
    assert snapshot["rows_total"] == BARS

    run = core.call(
        KRELL,
        "backtest",
        {"revision_id": _revision(home), "venue": "kraken", "dataset_csv": snapshot["dataset_csv"]},
    )

    assert run["ok"] is True, run
    assert run["labels"] == ["simulated"]
    assert run.get("effect") != "needs_confirm"


def test_the_snapshot_path_is_the_one_load_candles_files_for_the_same_market(home: Path):
    _import_candles(home)
    core = build_agent_core(home)

    by_human_pair = core.call(KRELL, "market_snapshot", MARKET)
    by_native_pair = core.call(KRELL, "market_snapshot", {**MARKET, "pair": "XXBTZUSD"})

    assert by_human_pair["dataset_csv"] == by_native_pair["dataset_csv"] == "cache/kraken__XXBTZUSD__1h.csv"
    assert tools_research.dataset_bars(home, by_human_pair["dataset_csv"]) == BARS


def test_the_snapshot_path_is_home_relative_and_inside_the_cache(home: Path):
    _import_candles(home)

    path = build_agent_core(home).call(KRELL, "market_snapshot", MARKET)["dataset_csv"]

    posix = PurePosixPath(path)
    assert not posix.is_absolute() and "\\" not in path and ".." not in posix.parts
    assert posix.parts[0] == "cache" and posix.suffix == ".csv"
    assert (home / path).is_file()
    assert str(home) not in path


def test_with_nothing_cached_the_snapshot_has_no_path_and_the_refusal_is_unchanged(home: Path):
    core = build_agent_core(home)

    snapshot = core.call(KRELL, "market_snapshot", MARKET)
    run = core.call(KRELL, "backtest", {"revision_id": _revision(home), "venue": "kraken"})

    assert snapshot["ok"] is False
    assert snapshot["code"] == "market_snapshot_not_found"
    assert "dataset_csv" not in snapshot
    assert run["ok"] is not True


def test_mcp_clients_get_the_same_dataset_csv(home: Path):
    _import_candles(home)
    expected = build_agent_core(home).call(CURSOR, "market_snapshot", MARKET)["dataset_csv"]

    async def body(client) -> dict:
        return _payload(await client.call_tool("market_snapshot", MARKET))

    result = _with_client(home, body)

    assert result["ok"] is True
    assert result["dataset_csv"] == expected


def test_the_descriptions_say_where_dataset_csv_comes_from_and_the_snapshot_schema_stays_provider_safe(home: Path):
    specs = {spec.name: spec for spec in build_agent_core(home).specs(KRELL)}

    for name in ("backtest", "compare"):
        text = specs[name].description
        assert "dataset_csv" in text and "market_snapshot" in text and "load_candles" in text
    assert "dataset_csv" in specs["market_snapshot"].description
    # Only descriptions changed; the snapshot schema is the one this test can pin whole.
    assert _keywords(specs["market_snapshot"].input_schema) <= PROVIDER_SAFE_KEYWORDS
