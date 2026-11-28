"""Krell's suggested replies: up to three short replies she may offer the person.

Krell offers them through ``suggest_replies``, a workstation-only tool the
loop answers itself. It is not in the agent tool core, so MCP clients never
see it. It changes nothing, is not journaled as an agent action and never
counts toward the turn's tool budget. A response whose only tool calls are
``suggest_replies`` ends the turn there, without another provider call;
alongside other calls the turn goes on, and the latest call of the turn wins.
The call is answered in history with a minimal ok result, so the next request
stays well formed.

The replies are model text: the engine cleans them (no control characters or
newlines, trimmed, at most 60 characters, no empties or duplicates, at most
three) before they are stored on Krell's message, which is what a reload
reads, and sent live as a ``quick_replies`` event after that message. The
"Keep going" reply after Krell's summary at the tool budget is stored the
same way.

Fakes only: ``FakeKeyring`` and a scripted ``FakeAiTransport`` model (no
socket).
"""

from __future__ import annotations

import itertools
import json
from pathlib import Path

import pytest

from krellbot.agent import krell_loop
from krellbot.agent.actors import Actor
from krellbot.agent.assemble import build_agent_core
from krellbot.agent.conversation_store import ConversationStore
from krellbot.mcp.errors import CODE_UNKNOWN_TOOL
from tests.fakes.fake_ai_transport import sse
from tests.test_krell_loop_api import (
    Client,
    ScriptedModel,
    _agent_rows,
    _connect,
    _of,
    _text,
    _types,
    reply_text,
    reply_tools,
)
from tests.test_krell_turn_budget import _answered_in_order, _send
from tests.test_mcp_stdio_server import _payload, _with_client

pytestmark = pytest.mark.usefixtures("fresh_keyring")

SUGGEST = "suggest_replies"
_IDS = itertools.count(1)


def reply_with(text: str, *calls: tuple[str, object], usage: tuple[int, int] = (10, 5)) -> list[str]:
    """One OpenAI-compatible streamed answer carrying text and then tool calls ``(name, args)``."""
    fragments = [
        {
            "index": index,
            "id": f"sugg_{next(_IDS)}",
            "type": "function",
            "function": {"name": name, "arguments": json.dumps(args)},
        }
        for index, (name, args) in enumerate(calls)
    ]
    return sse(
        {"choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}]},
        {"choices": [{"index": 0, "delta": {"tool_calls": fragments}, "finish_reason": None}]},
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]},
        {"choices": [], "usage": {"prompt_tokens": usage[0], "completion_tokens": usage[1]}},
        "[DONE]",
    )


def _suggested(*replies: str) -> dict:
    return {"type": "quick_replies", "quick_replies": list(replies)}


def _stored(home: Path) -> list[tuple[str, dict]]:
    return [(m.role, m.payload) for m in ConversationStore(home).history()]


def _assistant_payloads(home: Path) -> list[dict]:
    return [payload for role, payload in _stored(home) if role == "assistant"]


def _tool_messages(body: dict) -> list[dict]:
    return [m for m in body["messages"] if m["role"] == "tool"]


# ---- cleaning ---------------------------------------------------------------------------


def test_suggested_replies_lose_control_characters_and_newlines_and_keep_three_short_distinct_ones():
    clean = krell_loop.clean_suggested_replies

    raw = [
        "  Run a backtest\n",
        "Run a backtest",  # a duplicate once trimmed
        "run a BACKTEST",  # and in another case
        "\x00\x1b[31mShow\tthe\r\nfees\u202e ",  # controls, an ANSI colour and a bidi override
        "",
        " \n\t ",
        42,
        None,
        ["nested"],
        "x" * 80,
        "A fourth reply",
    ]
    assert clean({"replies": raw}) == ["Run a backtest", "Show the fees", "x" * 60]
    # Cut to 60 characters, then trimmed again so no reply ends in a space.
    assert clean({"replies": ["a" * 59 + " tail"]}) == ["a" * 59]
    assert clean({"replies": ["Keep going", "Explain the stop"]}) == ["Keep going", "Explain the stop"]
    # Anything that is not a list of text gives no replies at all.
    for args in ({}, {"replies": "Keep going"}, {"replies": None}, {"replies": [1, 2]}, [], "Keep going", None):
        assert clean(args) == [], args
    assert krell_loop.MAX_SUGGESTED_REPLIES == 3
    assert krell_loop.MAX_SUGGESTED_REPLY_CHARS == 60


def test_the_turn_shows_and_stores_only_the_cleaned_replies(home):
    _connect(home)
    model = ScriptedModel(
        [reply_with("Want to try it?", (SUGGEST, {"replies": ["  Try it\n", "Try it", "\x07Not yet", "", "  "]}))]
    )

    events = _send(home, model, "What is a paper run?", cap=24)

    assert _of(events, "quick_replies") == [_suggested("Try it", "Not yet")]
    assert _assistant_payloads(home)[-1]["quick_replies"] == ["Try it", "Not yet"]


def test_a_suggest_replies_call_that_leaves_nothing_shows_no_replies_and_still_ends_the_turn(home):
    _connect(home)
    model = ScriptedModel([reply_with("Anything else?", (SUGGEST, {"replies": "Keep going"}))])

    events = _send(home, model, "Thanks.", cap=24)

    assert model.calls == 1
    assert _of(events, "quick_replies") == []
    assert "quick_replies" not in _assistant_payloads(home)[-1]
    assert _of(events, "error") == []


# ---- the turn -------------------------------------------------------------------------------


def test_a_response_whose_only_call_is_suggest_replies_ends_the_turn_without_another_provider_call(home):
    _connect(home)
    answer = "A paper run trades simulated funds against live prices."
    model = ScriptedModel([reply_with(answer, (SUGGEST, {"replies": ["Start a paper run", "What does it cost?"]}))])

    events = _send(home, model, "What is a paper run?", cap=24)

    # One provider call; the text it carried is Krell's answer, and the replies follow it.
    assert model.calls == 1
    assert _text(events) == answer
    assert _types(events)[-3:] == ["message_done", "quick_replies", "done"]
    assert _of(events, "message_done") == [{"type": "message_done", "text": answer}]
    assert _of(events, "quick_replies") == [_suggested("Start a paper run", "What does it cost?")]
    # No tool row: suggest_replies changes nothing, so the person sees no step for it.
    assert _of(events, "tool_start") == [] and _of(events, "tool_result") == []
    assert _of(events, "error") == []
    # Not journaled as an agent action.
    assert _agent_rows(home) == []
    # Stored on Krell's message, with the call answered by a minimal ok result.
    [*_, (role, message), (tool_role, tool)] = _stored(home)
    assert role == "assistant" and tool_role == "tool"
    assert message["text"] == answer
    assert message["quick_replies"] == ["Start a paper run", "What does it cost?"]
    [call] = message["tool_calls"]
    assert call["name"] == SUGGEST
    assert tool["tool_call_id"] == call["id"] and tool["name"] == SUGGEST
    assert (tool["result"]["ok"], tool["result"]["effect"], tool["result"]["tool"]) == (True, "unchanged", SUGGEST)

    # The next request is well formed: the call is answered, and the model hears it went fine.
    model.then(reply_text("Here is how to start one."))
    _send(home, model, "Start a paper run", cap=24)
    nxt = model.bodies[1]
    assert _answered_in_order(nxt)
    [answered] = _tool_messages(nxt)
    assert answered["tool_call_id"] == call["id"]
    assert answered["content"].startswith(f'<tool_result tool="{SUGGEST}">')
    assert '"ok":true' in answered["content"]


def test_suggest_replies_alongside_other_tools_lets_the_turn_go_on_and_the_replies_follow_its_last_message(home):
    _connect(home)
    model = ScriptedModel(
        [
            reply_tools(("tour_step", {}), (SUGGEST, {"replies": ["Show me Strategies"]})),
            reply_text("The tour starts on the home screen."),
        ]
    )

    events = _send(home, model, "Give me the tour.", cap=24)

    # The other call ran, so Krell was asked again with both calls answered in order.
    assert model.calls == 2
    assert _answered_in_order(model.bodies[1])
    assert [(e["name"], e["result"]["ok"]) for e in _of(events, "tool_result")] == [("tour_step", True)]
    assert [(r["tool"], r["outcome"]) for r in _agent_rows(home)] == [("tour_step", "ok")]
    assert _text(events) == "The tour starts on the home screen."
    # The turn's replies are on its last message too, so they follow what Krell said last.
    assert _types(events)[-3:] == ["message_done", "quick_replies", "done"]
    assert _of(events, "quick_replies")[-1] == _suggested("Show me Strategies")
    assert _assistant_payloads(home)[-1] == {
        "text": "The tour starts on the home screen.",
        "tool_calls": [],
        "quick_replies": ["Show me Strategies"],
    }


def test_a_second_suggest_replies_call_in_a_turn_replaces_the_first(home):
    _connect(home)
    model = ScriptedModel(
        [
            reply_tools(("tour_step", {}), (SUGGEST, {"replies": ["First idea"]})),
            reply_with("Done with the tour.", (SUGGEST, {"replies": ["Second idea", "Another"]})),
        ]
    )

    events = _send(home, model, "Give me the tour.", cap=24)

    assert model.calls == 2
    assert _of(events, "quick_replies") == [_suggested("First idea"), _suggested("Second idea", "Another")]
    assert _assistant_payloads(home)[-1]["quick_replies"] == ["Second idea", "Another"]
    # A new turn starts with no replies: the last one's are not carried into it.
    model.then(reply_text("Hello again."))
    events = _send(home, model, "Hi.", cap=24)
    assert _of(events, "quick_replies") == []
    assert "quick_replies" not in _assistant_payloads(home)[-1]


def test_suggest_replies_never_counts_toward_the_turn_budget(home):
    _connect(home)
    model = ScriptedModel(
        [
            # The budget of one is spent by tour_step; the suggestions beside it do not count.
            reply_tools(("tour_step", {}), (SUGGEST, {"replies": ["Next"]})),
            # At the budget, a response with only suggestions is not refused: it ends the turn.
            reply_with("That is step one.", (SUGGEST, {"replies": ["Step two"]}), (SUGGEST, {"replies": ["Go on"]})),
        ]
    )

    events = _send(home, model, "One step, please.", cap=1)

    assert model.calls == 2
    assert _of(events, "error") == []
    assert [e["result"].get("code") for e in _of(events, "tool_result")] == [None]
    assert [(r["tool"], r["outcome"]) for r in _agent_rows(home)] == [("tour_step", "ok")]
    # The latest call in the response wins too.
    assert _of(events, "quick_replies")[-1] == _suggested("Go on")
    assert all(_answered_in_order(body) for body in model.bodies)


def test_suggestions_beside_a_call_over_the_budget_give_way_to_keep_going(home):
    _connect(home)
    summary = "I read the first step and stopped there. Keep going?"
    model = ScriptedModel(
        [
            reply_tools(("tour_step", {})),
            reply_tools(("tour_step", {"step_id": "welcome"}), (SUGGEST, {"replies": ["Show me"]})),
            reply_text(summary),
        ]
    )

    events = _send(home, model, "Tour me.", cap=1)

    # Only the real call over the budget is refused; the suggestions are answered, not refused or journaled.
    assert model.calls == 3
    assert [e["result"].get("code") for e in _of(events, "tool_result")] == [None, krell_loop.CODE_TOOL_CAP]
    assert [(r["tool"], r["outcome"]) for r in _agent_rows(home)] == [("tour_step", "ok"), ("tour_step", "refused")]
    assert _answered_in_order(model.bodies[2])
    assert _of(events, "quick_replies")[-1] == _suggested(krell_loop.KEEP_GOING)
    assert _assistant_payloads(home)[-1]["quick_replies"] == ["Keep going"]


# ---- storage --------------------------------------------------------------------------------


def test_suggestions_are_stored_on_krells_message_and_replayed_on_reload(home):
    _connect(home)
    model = ScriptedModel([reply_with("Pick one.", (SUGGEST, {"replies": ["Standard", "Advanced settings"]}))])
    client = Client(home, model)

    client.stream("/api/v1/krell/messages", {"text": "Which mode suits me?"})

    # A reload reads the stored conversation: the replies are on Krell's message.
    for reader in (client, Client(home)):
        messages = reader.json("GET", "/api/v1/krell/conversation")["messages"]
        [krell] = [m for m in messages if m["role"] == "assistant"]
        assert krell["payload"]["text"] == "Pick one."
        assert krell["payload"]["quick_replies"] == ["Standard", "Advanced settings"]
        assert messages[-1]["role"] == "tool" and messages[-1]["payload"]["name"] == SUGGEST


def test_keep_going_is_stored_as_the_capped_summarys_suggestion(home):
    _connect(home)
    summary = "I read the tour and stopped before the second step. Keep going?"
    model = ScriptedModel([reply_tools(("tour_step", {})), reply_tools(("tour_step", {})), reply_text(summary)])

    events = _send(home, model, "Tour me.", cap=1)

    # Live, the summary is followed by its one reply; stored, the reply is on the summary itself.
    assert _types(events)[-3:] == ["message_done", "quick_replies", "done"]
    assert _of(events, "quick_replies") == [_suggested("Keep going")]
    assert _assistant_payloads(home)[-1] == {"text": summary, "tool_calls": [], "quick_replies": ["Keep going"]}
    reloaded = Client(home).json("GET", "/api/v1/krell/conversation")["messages"]
    assert (reloaded[-1]["role"], reloaded[-1]["payload"]["quick_replies"]) == ("assistant", ["Keep going"])
    # Only the summary carries it: none of the turn's earlier messages do.
    assert all("quick_replies" not in payload for payload in _assistant_payloads(home)[:-1])


def test_a_turn_that_ends_on_the_cap_error_stores_no_keep_going(home):
    _connect(home)
    model = ScriptedModel([reply_tools(("tour_step", {})), reply_tools(("tour_step", {})), reply_text("")])

    events = _send(home, model, "Tour me.", cap=1)

    assert [e["code"] for e in _of(events, "error")] == [krell_loop.CODE_TOOL_CAP]
    assert _of(events, "quick_replies") == []
    assert all("quick_replies" not in payload for payload in _assistant_payloads(home))


# ---- who sees the tool ----------------------------------------------------------------------


def test_suggest_replies_is_offered_to_krell_and_absent_from_the_core_and_the_mcp_listing(home):
    _connect(home)
    model = ScriptedModel([reply_text("Hello.")])

    _send(home, model, "Hi.", cap=24)

    [offered] = [t["function"] for t in model.bodies[0]["tools"] if t["function"]["name"] == SUGGEST]
    assert offered["description"] == (
        "Offer up to three short replies the person might send next. Call it at most once, at the end of your turn."
    )
    replies = offered["parameters"]["properties"]["replies"]
    assert (replies["type"], replies["minItems"], replies["maxItems"]) == ("array", 1, 3)
    assert replies["items"] == {"type": "string", "minLength": 1, "maxLength": 60}
    assert offered["parameters"]["required"] == ["replies"]
    assert offered["parameters"]["additionalProperties"] is False
    assert SUGGEST in krell_loop.LOCAL_TOOLS

    # Not a core tool, so no MCP client lists it or can call it.
    core = build_agent_core(home)
    assert not core.has(SUGGEST)
    assert SUGGEST not in {spec.name for spec in core.specs(Actor.mcp("Cursor"))}

    async def body(client):
        listing = await client.list_tools()
        called = await client.call_tool(SUGGEST, {"replies": ["Hi"]})
        return listing, called

    listing, called = _with_client(home, body)
    assert SUGGEST not in {tool.name for tool in listing.tools}
    assert _payload(called)["code"] == CODE_UNKNOWN_TOOL


def test_a_chat_only_model_is_not_offered_suggest_replies(home):
    _connect(home, capability="chat_only")
    model = ScriptedModel([reply_with("I can only chat.", (SUGGEST, {"replies": ["Ok"]})), reply_text("Just chat.")])

    events = _send(home, model, "Hi.", cap=24)

    assert SUGGEST not in json.dumps(model.bodies[0].get("tools", []))
    # A call it makes anyway is refused like any tool call from a chat-only model, and offers nothing.
    assert [e["result"]["code"] for e in _of(events, "tool_result")] == [krell_loop.CODE_TOOLS_UNAVAILABLE]
    assert [(r["tool"], r["code"]) for r in _agent_rows(home)] == [(SUGGEST, krell_loop.CODE_TOOLS_UNAVAILABLE)]
    assert _of(events, "quick_replies") == []
