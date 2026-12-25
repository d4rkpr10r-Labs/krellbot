"""English requests can only produce unarmed local draft revisions."""

import copy
import json

import pytest

from krellbot.agent.actors import KRELL, Actor
from krellbot.agent.audit import read_agent_activity
from krellbot.agent.core import DRAFT_EXAMPLE_PACK, AgentToolCore
from krellbot.agent.krell_loop import wrap_tool_result
from krellbot.application import english_drafts
from krellbot.application.english_drafts import CROSS_EXAMPLE, EXAMPLE, GUIDANCE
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
    assert pack["author"] == "krell"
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
    assert "no hourly paper pair by that name" in result["message"]
    # It names the pair the venue has, for the person to choose; it never picks it.
    assert result["message"].endswith("Its hourly pairs: BTC/USDT.")
    assert not (home / "drafts").exists()


def test_refusal_names_an_unknown_venue_as_unknown_with_example_ids(home):
    result = McpTools(home).call(
        "draft", english="Mean reversion for ETH/USD on Fakex with 8% allocation and a 4% stop"
    )
    assert result["ok"] is False and result["code"] == "mcp_invalid_request"
    message = result["message"]
    assert "venue id is unknown" in message
    for venue in ("coinbase", "kraken", "binance"):
        assert venue in message
    assert "fakex" not in message.lower() and "pair" not in message
    assert not (home / "drafts").exists()


def test_refusal_for_a_pair_name_the_venue_lacks_makes_no_false_claim_about_its_data(home):
    # Kraken has hourly bitcoin data, as XXBTZUSD, which the request reads as BTC/USD.
    result = McpTools(home).call(
        "draft", english="Range breakout for XBT/USD on Kraken with 10% allocation and a 5% stop"
    )
    assert result["ok"] is False
    message = result["message"]
    assert "no hourly paper data" not in message
    assert message == (
        "Not saved. That venue lists no hourly paper pair by that name. Its hourly pairs: BTC/USD, SUI/USD, ETH/USD."
    )
    assert not (home / "drafts").exists()


def test_refusal_says_a_listed_pair_without_hourly_data_has_none(home, monkeypatch):
    table = english_drafts.coverage()
    table["spot"]["coinbase"]["instruments"]["ETH-USD"] = ["4h", "1d"]
    monkeypatch.setattr(english_drafts, "coverage", lambda: table)
    result = McpTools(home).call("draft", english=EXAMPLE)
    assert result["ok"] is False
    assert result["message"].startswith("Not saved. That venue has no hourly paper data for that pair.")
    assert not (home / "drafts").exists()


def test_a_starter_that_is_not_hourly_is_never_saved(home, monkeypatch):
    rows = english_drafts.list_examples()
    for row in rows:
        row["pack"]["timeframe"] = "4h"
    monkeypatch.setattr(english_drafts, "list_examples", lambda: copy.deepcopy(rows))
    for sentence in (EXAMPLE, CROSS_EXAMPLE):
        result = McpTools(home).call("draft", english=sentence)
        assert result["ok"] is False and result["code"] == "mcp_invalid_request", result
    assert not (home / "drafts").exists()


def test_a_reviewed_revision_is_named_when_the_same_request_comes_again(home):
    mcp = McpTools(home)
    saved = mcp.call("draft", english=EXAMPLE)["result"]
    StrategyDraftService(home).validate(saved["revision_id"])
    again = mcp.call("draft", english=EXAMPLE)
    assert again["ok"] is False and again["code"] == "mcp_invalid_request"
    assert f"already has a reviewed revision: {saved['revision_id']}." in again["message"]
    assert StrategyDraftService(home).get(saved["revision_id"])["state"] == "validated"


def test_lookalike_letters_outside_ascii_are_refused_not_folded(home):
    # U+212A KELVIN SIGN lowercases to an ASCII "k", so only the ASCII guard stops this.
    sentence = "Range breakout for BTC/USD on \u212araken with 10% allocation and a 5% stop"
    assert sentence.lower().isascii()
    result = McpTools(home).call("draft", english=sentence)
    assert result["ok"] is False and result["message"] == GUIDANCE
    assert not (home / "drafts").exists()


def test_english_input_is_limited_to_240_characters_even_when_the_rest_is_spaces(home):
    mcp = McpTools(home)
    padded = EXAMPLE + " " * (241 - len(EXAMPLE))
    refused = mcp.call("draft", english=padded)
    assert refused["ok"] is False and refused["message"] == GUIDANCE
    assert not (home / "drafts").exists()
    assert mcp.call("draft", english=EXAMPLE + " " * (240 - len(EXAMPLE)))["ok"]


def test_a_saved_english_draft_leaves_the_sentence_nowhere_under_the_home(home):
    calls = [(Actor.mcp(None), EXAMPLE), (KRELL, CROSS_EXAMPLE)]
    for actor, sentence in calls:
        result = AgentToolCore(home).call(actor, "draft", {"english": sentence})
        assert result["ok"] and result["effect"] == "changed", result
    files = [path for path in home.rglob("*") if path.is_file()]
    assert any(path.parent.name == "journal" for path in files)
    assert any(path.parent.parent.name == "drafts" for path in files)
    for path in files:
        data = path.read_bytes()
        for _, sentence in calls:
            for form in (sentence, sentence.lower(), sentence.rstrip(".").lower()):
                assert form.encode() not in data, path


def test_a_saved_english_draft_is_audited_with_its_revision_id_and_never_the_sentence(home):
    saved = McpTools(home).call("draft", english=EXAMPLE)
    assert saved["ok"]
    McpTools(home).call("draft", english="buy now")
    refused, ok = read_agent_activity(home, tool="draft")
    assert ok["detail"]["outcome"] == "ok"
    assert ok["detail"]["params"] == {"english": "***", "revision_id": saved["result"]["revision_id"]}
    assert refused["detail"]["outcome"] == "refused"
    assert refused["detail"]["params"] == {"english": "***"}


def test_an_english_draft_result_says_it_is_unvalidated_and_how_to_validate_it(home):
    results = [
        McpTools(home).call("draft", english=EXAMPLE),
        AgentToolCore(home).call(KRELL, "draft", {"english": EXAMPLE}),
    ]
    for result in results:
        assert result["ok"] and result["result"]["state"] == "draft"
        note = result["result"]["note"]
        assert note == english_drafts.NOTE
        assert "unvalidated draft" in note and "not adjusted to this market" in note
        assert "call validate with its revision_id" in note
        # Krell's model reads it, as MCP clients do.
        assert note in wrap_tool_result("draft", result)
    assert "note" not in McpTools(home).call("draft", pack=copy.deepcopy(DRAFT_EXAMPLE_PACK))["result"]


def test_drafts_that_differ_only_in_size_stop_or_lengths_get_their_own_labels(home):
    mcp = McpTools(home)
    sentences = [
        _MEAN.format(size="8%", stop="4%"),
        _MEAN.format(size="9%", stop="4%"),
        _MEAN.format(size="8%", stop="5%"),
        _CROSS.format(fast="9-hour", slow="23-hour"),
        _CROSS.format(fast="10-hour", slow="23-hour"),
        _CROSS.format(fast="9-hour", slow="24-hour"),
    ]
    labels = [mcp.call("draft", english=sentence)["result"]["pack"]["label"] for sentence in sentences]
    assert len(set(labels)) == len(labels)
    assert labels[0] == "Mean reversion ETH/USD, 8% allocation, 4% stop"
    assert labels[3] == "Dual moving average BTC/USD, 9h/23h SMA, 5% allocation, 3% stop"
    # The starter's own lengths are named too, so the same strategy reads the same either way.
    sentence = "Dual moving average for SUI/USD on Kraken with 10% allocation and a 5% stop"
    starter = mcp.call("draft", english=sentence)["result"]
    cross = mcp.call(
        "draft",
        english="Buy SUI/USD on Kraken when the 10-hour SMA crosses above the 30-hour SMA and sell on the reverse. "
        "Use 10% allocation and a 5% stop.",
    )["result"]
    assert starter["pack"]["label"] == "Dual moving average SUI/USD, 10h/30h SMA, 10% allocation, 5% stop"
    assert cross["revision_id"] == starter["revision_id"] and cross["outcome"] == "existing"


@pytest.mark.parametrize("english", [None, "", "   "])
def test_an_unset_english_field_beside_a_pack_keeps_the_pack_path(home, english):
    for actor in (KRELL, Actor.mcp(None)):
        params = {"pack": copy.deepcopy(DRAFT_EXAMPLE_PACK), "english": english}
        result = AgentToolCore(home).call(actor, "draft", params)
        assert result["ok"], result
        assert result["result"]["state"] == "validated" and result["result"]["runnable"] is True
        assert "note" not in result["result"]


@pytest.mark.parametrize("params", [{"english": ""}, {"english": " \t "}, {"english": "", "pack": None}])
def test_an_empty_english_request_alone_is_refused_with_guidance(home, params):
    result = AgentToolCore(home).call(KRELL, "draft", params)
    assert result["ok"] is False and result["code"] == "mcp_invalid_request"
    assert result["message"] == GUIDANCE
    assert not (home / "drafts").exists()


def test_nulls_beside_an_english_request_count_as_not_sent(home):
    result = McpTools(home).call("draft", english=EXAMPLE, pack=None, prediction_pack=None, parent_revision_id=None)
    assert result["ok"] and result["result"]["state"] == "draft", result


@pytest.mark.parametrize(
    "params",
    [
        {"pack": None},
        {"prediction_pack": None},
        {"pack": copy.deepcopy(DRAFT_EXAMPLE_PACK), "prediction_pack": None},
        {"pack": None, "prediction_pack": copy.deepcopy(DRAFT_EXAMPLE_PACK)},
        {"pack": copy.deepcopy(DRAFT_EXAMPLE_PACK), "prediction_pack": {}},
    ],
)
def test_an_unset_english_field_keeps_every_pack_refusal(home, params):
    core = AgentToolCore(home)
    before = core.call(KRELL, "draft", params)
    assert before["ok"] is False
    after = core.call(KRELL, "draft", {**params, "english": None})
    assert (after["ok"], after["code"], after["message"]) == (False, before["code"], before["message"])
    assert core.call(KRELL, "draft", {**params, "english": ""})["ok"] is False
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
