"""Keep protected pack and English examples usable together within the provider budget."""

import json

import pytest

from krellbot.agent.actors import KRELL, Actor
from krellbot.agent.core import AgentToolCore
from tests.test_krell_draft_tool_format import DRAFT_TOOL_BUDGET_BYTES


@pytest.mark.parametrize("actor", [KRELL, Actor.mcp("cursor")])
def test_draft_listing_includes_bounded_protections_and_a_draft_only_english_example(home, actor):
    core = AgentToolCore(home)
    draft = next(spec for spec in core.specs(actor) if spec.name == "draft")
    fields = draft.input_schema["properties"]
    protections = fields["pack"]["properties"]["risk"]["properties"]["protections"]["description"]
    for requirement in (
        "version=1",
        "lock_bars 1..1000",
        "cooldown",
        "trades 1..100",
        "stoploss_guard stops 1..trades",
        "drawdown_lock max_drawdown_bps 1..10000",
        "low_profit_lock min_profit_bps -10000..10000",
    ):
        assert requirement in protections

    assert "Save English alone as a draft" in draft.description
    english = fields["english"]["description"]
    proposal = core.call(actor, "draft", {"english": english})
    assert proposal["ok"], proposal
    assert proposal["result"]["state"] == "draft" and not proposal["result"]["runnable"]
    example = json.loads(draft.description.partition("Example pack: ")[2])
    assert not core.call(actor, "draft", {"english": english, "pack": example})["ok"]
    example["risk"]["protections"] = {"version": 1, "cooldown": {"lock_bars": 1000}}
    checked = core.call(actor, "draft", {"pack": example})
    assert checked["ok"] and checked["result"]["runnable"]
    assert not (home / "config.json").exists()

    listing = json.dumps({"name": draft.name, "description": draft.description, "input_schema": draft.input_schema})
    assert len(listing.encode("utf-8")) <= DRAFT_TOOL_BUDGET_BYTES
