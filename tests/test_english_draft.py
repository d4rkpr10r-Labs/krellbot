"""English requests can only produce unarmed local draft revisions."""

import json

import pytest

from krellbot.agent.actors import KRELL
from krellbot.agent.core import AgentToolCore
from krellbot.application.strategy import StrategyDraftService
from krellbot.mcp import McpTools
from krellbot.pack import lint


@pytest.mark.parametrize(
    "request_text, venue, pair, allocation, stop, sample",
    [
        (
            "Draft an hourly dual moving average for SUI/USD on Kraken with 10% allocation and a 5% stop.",
            "kraken",
            "SUIUSD",
            10,
            5,
            "fast_sma",
        ),
        (
            "Mean reversion for ETH/USD on Coinbase with 8% allocation and a 4% stop",
            "coinbase",
            "ETH-USD",
            8,
            4,
            "basis",
        ),
        (
            "Range breakout for BTC/USDT on Binance with 12% allocation and a 7% stop",
            "binance",
            "BTCUSDT",
            12,
            7,
            "range_top",
        ),
        (
            "Buy BTC/USD on Coinbase when the 9-hour SMA crosses above the 23-hour SMA and sell on the reverse. Use 5% allocation and a 3% stop.",
            "coinbase",
            "BTC-USD",
            5,
            3,
            "fast_sma",
        ),
    ],
)
def test_english_produces_only_a_local_draft_on_both_surfaces(
    home, request_text, venue, pair, allocation, stop, sample
):
    mcp = McpTools(home)
    first = mcp.call("draft", english=request_text)
    assert first["ok"] and first["effect"] == "changed", first
    saved = first["result"]
    assert saved["state"] == "draft" and saved["runnable"] is False
    path = home / "drafts" / saved["strategy_id"] / (saved["revision_id"] + ".json")
    pack = json.loads(path.read_bytes())
    assert not lint.check(pack)
    assert pack["markets"] == [{"venue": venue, "pair": pair}]
    assert pack["timeframe"] == "1h"
    assert pack["risk"] == {"max_account_pct": allocation, "stop": {"type": "pct", "pct": stop}}
    assert sample in pack["indicators"]
    if "23-hour" in request_text:
        assert pack["indicators"]["fast_sma"]["len"] == 9
        assert pack["indicators"]["slow_sma"]["len"] == 23
        assert pack["exit"] == ["fast_sma", "crosses_below", "slow_sma"]
    again = AgentToolCore(home).call(KRELL, "draft", {"english": request_text})
    assert again["effect"] == "unchanged" and again["result"]["revision_id"] == saved["revision_id"]
    assert not (home / "config.json").exists()
    assert not (home / "paper").exists()
    assert not (home / "runs").exists()
    StrategyDraftService(home).validate(saved["revision_id"])
    assert not mcp.call("draft", english=request_text)["ok"]


@pytest.mark.parametrize(
    "bad",
    [
        "buy now",
        "Mean reversion for ETH/USD on Coinbase with 0% allocation and a 4% stop",
        "Mean reversion for ETH/USD on Coinbase with 101% allocation and a 4% stop",
        "Mean reversion for ETH/USD on Coinbase with 5% allocation and a 0% stop",
        "Mean reversion for ETH/USD on Coinbase with 5% allocation and a 100% stop",
        "Mean reversion for ETH/USD on Coinbase with 5% allocation and a 3% stop then start paper",
        "Mean reversion for ETH/USD on Binance with 5% allocation and a 3% stop",
        "Buy BTC/USD on Coinbase when the 30-hour SMA crosses above the 5-hour SMA and sell on the reverse. Use 5% allocation and a 3% stop.",
        "x" * 500,
        None,
        {},
        False,
    ],
)
def test_unsupported_english_intent_does_not_create_any_revision(home, bad):
    result = McpTools(home).call("draft", english=bad)
    assert result["ok"] is False
    assert not (home / "drafts").exists()


def test_no_mixed_commands_or_raw_prompt_retention(home):
    prompt = "Mean reversion for ETH/USD on Coinbase with 5% allocation and a 4% stop"
    client = McpTools(home)
    for extra in ({"pack": {}}, {"prediction_pack": {}}, {"parent_revision_id": "a" * 64}, {"start": True}):
        assert client.call("draft", english=prompt, **extra)["ok"] is False
    assert not client.call("draft", english="MyPrivateSentence")["ok"]
    assert not (home / "drafts").exists()
    journal = b"".join(p.read_bytes() for p in (home / "journal").rglob("*") if p.is_file())
    assert b"agent_action" in journal
    assert b"MyPrivateSentence" not in journal and prompt.encode() not in journal


def test_english_pair_requires_the_actual_quote_and_preserves_kraken_bitcoin(home):
    mcp = McpTools(home)
    eth = "Mean reversion for ET/HUSD on Coinbase with 5% allocation and a 4% stop"
    assert not mcp.call("draft", english=eth)["ok"]
    text = "Range breakout for BTC/USD on Kraken with 10% allocation and a 5% stop"
    result = mcp.call("draft", english=text)
    assert result["ok"] and result["result"]["pack"]["markets"] == [{"venue": "kraken", "pair": "XXBTZUSD"}]
