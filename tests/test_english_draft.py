"""English requests can only produce unarmed local draft revisions."""

import json

import pytest

from krellbot.agent.actors import KRELL, Actor
from krellbot.agent.core import AgentToolCore
from krellbot.application.english_drafts import CROSS_EXAMPLE, EXAMPLE
from krellbot.application.strategy import StrategyDraftService
from krellbot.mcp import McpTools
from krellbot.pack import lint

_MEAN = "Mean reversion for ETH/USD on Coinbase with {size} allocation and a {stop} stop"
_CROSS = (
    "Buy BTC/USD on Coinbase when the {fast} SMA crosses above the {slow} SMA and sell on the reverse. "
    "Use 5% allocation and a 3% stop."
)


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


@pytest.mark.parametrize(
    "bad",
    [
        _MEAN.format(size="8.5%", stop="4%"),
        _MEAN.format(size="8%", stop="4.5%"),
        _MEAN.format(size="1,000%", stop="4%"),
        _MEAN.format(size="8%", stop="1,5%"),
        _MEAN.format(size="-8%", stop="4%"),
        _MEAN.format(size="8%", stop="-4%"),
        _MEAN.format(size="08%", stop="4%"),
        _MEAN.format(size="8%", stop="04%"),
        _MEAN.format(size="99999999999999999999%", stop="4%"),
        _MEAN.format(size="8%", stop="99999999999999999999%"),
        _MEAN.format(size="8 percent", stop="4%"),
        _MEAN.format(size="8%", stop="4"),
        _CROSS.format(fast="9.5-hour", slow="23-hour"),
        _CROSS.format(fast="1,000-hour", slow="2,000-hour"),
        _CROSS.format(fast="-9-hour", slow="23-hour"),
        _CROSS.format(fast="1-hour", slow="23-hour"),
        _CROSS.format(fast="23-hour", slow="23-hour"),
        _CROSS.format(fast="9-hour", slow="999-hour"),
        _CROSS.format(fast="9-hour", slow="99999999999999999999-hour"),
    ],
)
def test_numbers_outside_whole_bounded_values_are_refused_not_rounded(home, bad):
    result = McpTools(home).call("draft", english=bad)
    assert result["ok"] is False and result["code"] == "mcp_invalid_request", result
    assert not (home / "drafts").exists()


@pytest.mark.parametrize(
    "size, stop, fast, slow",
    # A crossover needs one bar more than its slow SMA, and packs look back at most 600 bars.
    [(1, 1, 2, 3), (100, 99, 598, 599)],
)
def test_bounds_of_each_number_are_accepted_exactly(home, size, stop, fast, slow):
    mcp = McpTools(home)
    starter = mcp.call("draft", english=_MEAN.format(size=f"{size}%", stop=f"{stop}%"))
    assert starter["ok"], starter
    assert starter["result"]["pack"]["risk"] == {"max_account_pct": size, "stop": {"type": "pct", "pct": stop}}
    cross = mcp.call("draft", english=_CROSS.format(fast=f"{fast}-hour", slow=f"{slow} hour"))
    assert cross["ok"], cross
    indicators = cross["result"]["pack"]["indicators"]
    assert (indicators["fast_sma"]["len"], indicators["slow_sma"]["len"]) == (fast, slow)


def test_refusal_guides_with_both_forms_and_never_echoes_the_request(home):
    sentence = "Mean reversion for ETH/USD on Coinbase with 8.5% allocation and a 4% stop, maybe"
    result = McpTools(home).call("draft", english=sentence)
    assert result["ok"] is False and result["code"] == "mcp_invalid_request"
    message = result["message"]
    for template in ("mean reversion", "range breakout", "dual moving average"):
        assert template in message
    assert EXAMPLE in message and CROSS_EXAMPLE in message
    assert "8.5" not in message and "maybe" not in message
    for example in (EXAMPLE, CROSS_EXAMPLE):
        assert McpTools(home).call("draft", english=example)["ok"], example


def test_refusal_says_the_venue_lacks_the_pair_instead_of_picking_another_quote(home):
    result = McpTools(home).call(
        "draft", english="Range breakout for BTC/USD on Binance with 5% allocation and a 3% stop"
    )
    assert result["ok"] is False
    assert "no hourly paper data for that pair" in result["message"]
    assert "BTC/USD" not in result["message"].split("Example:")[0]
    assert not (home / "drafts").exists()


def test_refusal_names_the_pack_rule_a_resolved_request_breaks(home):
    result = McpTools(home).call("draft", english=_CROSS.format(fast="9-hour", slow="600-hour"))
    assert result["ok"] is False
    assert result["message"].startswith("Not saved. indicators: lookback 601 exceeds max 600")
    assert not (home / "drafts").exists()


def test_english_draft_cannot_be_armed_until_separately_validated(home):
    mcp = McpTools(home)
    saved = mcp.call("draft", english=_MEAN.format(size="2%", stop="4%"))["result"]
    armed = mcp.call(
        "paper_arm",
        revision_id=saved["revision_id"],
        venue="coinbase",
        mode="paper",
        paper_balance="1000",
        daily_loss_limit_pct="5",
    )
    assert armed["ok"] is False and armed["code"] == "mcp_invalid_request", armed
    assert "not validated" in armed["message"]
    assert not (home / "paper").exists() and not (home / "runs").exists()
    assert StrategyDraftService(home).get(saved["revision_id"])["state"] == "draft"


def test_draft_tool_offers_the_english_field_to_krell_and_mcp(home):
    for actor in (KRELL, Actor.mcp(None)):
        spec = next(spec for spec in AgentToolCore(home).specs(actor) if spec.name == "draft")
        assert spec.input_schema["properties"]["english"]["type"] == "string"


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
