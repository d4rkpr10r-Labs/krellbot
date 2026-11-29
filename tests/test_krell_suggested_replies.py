"""Krell's suggested replies: up to three short replies she may offer the person.

Krell offers them through ``suggest_replies``, a workstation-only tool the
loop answers itself. It is not in the agent tool core, so MCP clients never
see it. It changes nothing, is not journaled as an agent action and never
counts toward the turn's tool budget. A response whose only tool calls are
``suggest_replies`` ends the turn there; if it carried no text, one more
call, not counted, with the tools defined and ``tool_choice`` none, asks
Krell for her answer (once per turn). Alongside other calls the turn goes
on, and the latest call of the turn wins. The call is answered in history
with a minimal ok result, so the next request stays well formed.

The replies are model text: the engine cleans them (no control, zero-width
or blank filler characters, no newlines, known ticket ids scrubbed, trimmed,
at most 60 characters, no empty or duplicate ones, at most three). Only the
message that ends a turn carries them, never one that ends on a confirm
card. They are stored on it as ``quick_replies``, each ``{"text", "action"}``,
which is what a reload reads, and follow it live as a ``quick_replies``
event. Krell's replies always fill the composer (``fill``), whatever her
arguments say; only the engine's "Keep going" after the capped summary sends
(``send``), and its live event keeps M39.3's shape.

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
from krellbot.ai.connections import ConnectionStore
from krellbot.mcp.errors import CODE_UNKNOWN_TOOL
from tests.fakes.fake_ai_transport import sse
from tests.test_krell_loop_api import (
    KEY,
    Client,
    ScriptedModel,
    _agent_rows,
    _arm_params,
    _connect,
    _of,
    _system,
    _text,
    _types,
    _write_policy,
    reply_text,
    reply_tools,
)
from tests.test_krell_turn_budget import _answered_in_order, _send
from tests.test_mcp_stdio_server import _payload, _with_client

pytestmark = pytest.mark.usefixtures("fresh_keyring")

SUGGEST = "suggest_replies"
ZWJ = "\N{ZERO WIDTH JOINER}"
KEEP_GOING_EVENT = {"type": "quick_replies", "quick_replies": ["Keep going"]}
KEEP_GOING_STORED = [{"text": "Keep going", "action": "send"}]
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


def anthropic_reply(text: str = "", *calls: tuple[str, object]) -> list[str]:
    """One Anthropic Messages stream: an optional text block, then tool_use blocks ``(name, args)``."""
    events: list[dict] = [{"type": "message_start", "message": {"id": "m", "usage": {"input_tokens": 10}}}]
    blocks: list[tuple[dict, dict]] = []
    if text:
        blocks.append(({"type": "text", "text": ""}, {"type": "text_delta", "text": text}))
    for name, args in calls:
        block = {"type": "tool_use", "id": f"toolu_{next(_IDS)}", "name": name, "input": {}}
        blocks.append((block, {"type": "input_json_delta", "partial_json": json.dumps(args)}))
    for index, (block, delta) in enumerate(blocks):
        events += [
            {"type": "content_block_start", "index": index, "content_block": block},
            {"type": "content_block_delta", "index": index, "delta": delta},
            {"type": "content_block_stop", "index": index},
        ]
    stop = "tool_use" if calls else "end_turn"
    events += [
        {"type": "message_delta", "delta": {"stop_reason": stop}, "usage": {"output_tokens": 5}},
        {"type": "message_stop"},
    ]
    return sse(*events, named=True)


def _fills(*replies: str) -> list[dict]:
    return [{"text": reply, "action": "fill"} for reply in replies]


def _suggested(*replies: str) -> dict:
    return {"type": "quick_replies", "quick_replies": _fills(*replies)}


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
        "\x00\x1b[31mShow\tthe\r\nfees\N{RIGHT-TO-LEFT OVERRIDE} ",  # controls, an ANSI colour, a bidi override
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


def test_a_reply_with_nothing_visible_is_dropped_and_an_emoji_keeps_its_joiner():
    clean = krell_loop.clean_suggested_replies
    blank = [
        "\N{BRAILLE PATTERN BLANK}\N{BRAILLE PATTERN BLANK}",
        "\N{HANGUL FILLER}",
        "\N{HANGUL CHOSEONG FILLER}\N{HANGUL JUNGSEONG FILLER} \N{HALFWIDTH HANGUL FILLER}",
        "\N{ZERO WIDTH SPACE}\N{ZERO WIDTH NON-JOINER}\N{LEFT-TO-RIGHT MARK}\N{RIGHT-TO-LEFT MARK}",
        "\N{WORD JOINER}\N{FUNCTION APPLICATION}\N{INVISIBLE TIMES}\N{INVISIBLE SEPARATOR}\N{INVISIBLE PLUS}",
        f" {ZWJ} \N{VARIATION SELECTOR-16} ",  # a joiner and a variation selector alone draw nothing
    ]
    for reply in blank:
        assert clean({"replies": [reply, "Go"]}) == ["Go"], ascii(reply)

    # Fillers inside a reply read as spaces; zero-width characters go.
    assert clean({"replies": ["\N{BRAILLE PATTERN BLANK} Go\N{HANGUL FILLER}on "]}) == ["Go on"]
    assert clean({"replies": ["Show\N{ZERO WIDTH SPACE}me"]}) == ["Showme"]
    # A joiner between letters goes; inside an emoji sequence it stays, so the emoji draws whole.
    assert clean({"replies": [f"a{ZWJ}b"]}) == ["ab"]
    coder = f"\N{WOMAN}\N{EMOJI MODIFIER FITZPATRICK TYPE-4}{ZWJ}\N{PERSONAL COMPUTER}"
    flag = f"\N{WAVING WHITE FLAG}\N{VARIATION SELECTOR-16}{ZWJ}\N{RAINBOW}"
    assert clean({"replies": [f"Pair up {coder}", f"{flag} Pride"]}) == [f"Pair up {coder}", f"{flag} Pride"]
    # A cut that ends inside a sequence leaves no dangling joiner.
    [cut] = clean({"replies": ["a" * 58 + f" \N{WOMAN}{ZWJ}\N{PERSONAL COMPUTER}"]})
    assert not cut.endswith(ZWJ) and len(cut) <= 60


def test_known_ticket_ids_are_scrubbed_from_replies():
    clean = krell_loop.clean_suggested_replies
    ids = {"tkt_abc123"}

    assert clean({"replies": ["Use tkt_abc123", "x tkt_abc123 y"]}, ids) == ["Use [redacted]", "x [redacted] y"]
    # A ticket split by a zero-width character is joined by the cleaning, then scrubbed.
    assert clean({"replies": ["Use tkt_\N{ZERO WIDTH SPACE}abc123"]}, ids) == ["Use [redacted]"]
    # Scrubbed before the cut, so no part of it survives at the end.
    [cut] = clean({"replies": ["a" * 50 + " tkt_abc123"]}, ids)
    assert "tkt_" not in cut and "abc" not in cut


def test_a_confirm_ticket_in_krells_replies_is_scrubbed_from_what_is_stored_and_shown(home):
    _connect(home)
    model = ScriptedModel([reply_tools(("paper_arm", _arm_params(home)))])
    client = Client(home, model)
    [card] = _of(client.stream("/api/v1/krell/messages", {"text": "Arm it on paper."}), "confirm_request")
    ticket = card["confirm"]["ticket_id"]
    model.then(reply_with("Press Confirm on the card.", (SUGGEST, {"replies": [f"Confirm {ticket}", "Not now"]})))

    events = client.stream("/api/v1/krell/messages", {"text": "What do I do?"})

    assert _of(events, "quick_replies") == [_suggested("Confirm [redacted]", "Not now")]
    stored = client.json("GET", "/api/v1/krell/conversation")["messages"]
    shown = [m["payload"]["quick_replies"] for m in stored if "quick_replies" in m["payload"]]
    assert shown == [_fills("Confirm [redacted]", "Not now")]


def test_the_turn_shows_and_stores_only_the_cleaned_replies(home):
    _connect(home)
    model = ScriptedModel(
        [reply_with("Want to try it?", (SUGGEST, {"replies": ["  Try it\n", "Try it", "\x07Not yet", "", "  "]}))]
    )

    events = _send(home, model, "What is a paper run?", cap=24)

    assert _of(events, "quick_replies") == [_suggested("Try it", "Not yet")]
    assert _assistant_payloads(home)[-1]["quick_replies"] == _fills("Try it", "Not yet")


def test_krells_replies_always_fill_whatever_her_arguments_say(home):
    _connect(home)
    args = {"replies": ["Keep going", {"text": "Run it", "action": "send"}], "action": "send"}
    model = ScriptedModel([reply_with("Want more?", (SUGGEST, args))])

    events = _send(home, model, "Is that all?", cap=24)

    # Her "Keep going" is a fill like any of hers; an object reply is not text, so it is dropped.
    assert _of(events, "quick_replies") == [{"type": "quick_replies", "quick_replies": _fills("Keep going")}]
    assert _assistant_payloads(home)[-1]["quick_replies"] == [{"text": "Keep going", "action": "fill"}]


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
    assert message["quick_replies"] == _fills("Start a paper run", "What does it cost?")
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


def test_suggestions_with_no_text_ask_krell_once_more_for_her_answer_and_keep_the_replies(home):
    _connect(home)
    answer = "Paper runs use simulated funds."
    model = ScriptedModel(
        [reply_tools((SUGGEST, {"replies": ["Start one", "What does it cost?"]})), reply_text(answer, usage=(30, 9))]
    )

    events = _send(home, model, "What is a paper run?", cap=1)

    # One more call, with the tools still defined, forbidding tool calls, with its own note.
    assert model.calls == 2
    first, follow = model.bodies
    assert "tool_choice" not in first
    assert follow["tool_choice"] == "none"
    assert follow["tools"] == first["tools"]
    assert krell_loop.NOTE_ANSWER_AFTER_SUGGESTIONS in _system(follow)
    assert krell_loop.NOTE_ANSWER_AFTER_SUGGESTIONS not in _system(first)
    assert _answered_in_order(follow)
    # It does not count toward the budget of one, and its usage is recorded like any call's.
    assert _of(events, "error") == []
    assert ConversationStore(home).conversation_tokens() == 15 + 39
    # Her answer ends the turn and carries the replies, shown once, after it.
    assert _text(events) == answer
    assert _of(events, "quick_replies") == [_suggested("Start one", "What does it cost?")]
    assert _types(events)[-3:] == ["message_done", "quick_replies", "done"]
    first_message, last_message = _assistant_payloads(home)
    assert "quick_replies" not in first_message
    assert last_message == {
        "text": answer,
        "tool_calls": [],
        "quick_replies": _fills("Start one", "What does it cost?"),
    }
    # The note was for that call only.
    model.then(reply_text("Sure."))
    _send(home, model, "Thanks.", cap=1)
    assert krell_loop.NOTE_ANSWER_AFTER_SUGGESTIONS not in json.dumps(model.bodies[2])
    assert "tool_choice" not in model.bodies[2]


def test_an_answer_call_with_no_text_ends_the_turn_as_before_and_there_is_only_one(home):
    _connect(home)
    model = ScriptedModel(
        [
            reply_tools((SUGGEST, {"replies": ["First"]})),
            # Still only suggestions and no text: no third call.
            reply_tools((SUGGEST, {"replies": ["Second"]})),
            reply_text("never asked for"),
        ]
    )

    events = _send(home, model, "Hi.", cap=24)

    assert model.calls == 2
    assert _of(events, "error") == []
    assert _text(events) == ""
    # The turn ends with its latest replies, on its last message.
    assert _of(events, "quick_replies") == [_suggested("Second")]
    assert _assistant_payloads(home)[-1]["quick_replies"] == _fills("Second")
    assert all(_answered_in_order(body) for body in model.bodies)


def test_an_empty_answer_call_ends_the_turn_and_keeps_the_replies(home):
    _connect(home)
    model = ScriptedModel([reply_tools((SUGGEST, {"replies": ["Try again"]})), reply_text("")])

    events = _send(home, model, "Hi.", cap=24)

    assert model.calls == 2
    assert _of(events, "error") == []
    assert _of(events, "quick_replies") == [_suggested("Try again")]


def test_a_spent_token_budget_gates_the_answer_call(home):
    _connect(home)
    _write_policy(home, token_budget_per_conversation=100)
    model = ScriptedModel([reply_tools((SUGGEST, {"replies": ["Go"]}), usage=(80, 20)), reply_text("never asked for")])

    events = _send(home, model, "Hi.", cap=24)

    assert model.calls == 1
    assert [e["code"] for e in _of(events, "error")] == [krell_loop.CODE_BUDGET_EXHAUSTED]
    assert _of(events, "quick_replies") == []


def test_the_answer_call_on_anthropic_keeps_the_tools_and_sends_tool_choice_none(home):
    store = ConnectionStore(home, allow_injected_fake_backend=True)
    conn = store.add("anthropic", model="claude-test", credential=KEY)
    store.activate(conn.id)
    store.set_capability(conn.id, "tools")
    model = ScriptedModel(
        [anthropic_reply("", (SUGGEST, {"replies": ["Show me"]})), anthropic_reply("Here is the answer.")]
    )

    events = _send(home, model, "What is a paper run?", cap=24)

    assert model.calls == 2
    first, follow = model.bodies
    assert "tool_choice" not in first
    assert follow["tool_choice"] == {"type": "none"}
    assert follow["tools"] == first["tools"]
    assert SUGGEST in {tool["name"] for tool in follow["tools"]}
    assert krell_loop.NOTE_ANSWER_AFTER_SUGGESTIONS in follow["system"]
    # The suggestion call is answered right after it, so the request is well formed.
    called, answered = follow["messages"][-2:]
    assert called["role"] == "assistant" and answered["role"] == "user"
    [use] = [block for block in called["content"] if block["type"] == "tool_use"]
    [result] = [block for block in answered["content"] if block["type"] == "tool_result"]
    assert use["name"] == SUGGEST and result["tool_use_id"] == use["id"]
    assert _text(events) == "Here is the answer."
    assert _of(events, "quick_replies") == [_suggested("Show me")]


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
    # The replies are shown once, on the turn's last message, so they follow what Krell said last.
    assert _types(events)[-3:] == ["message_done", "quick_replies", "done"]
    assert _of(events, "quick_replies") == [_suggested("Show me Strategies")]
    first, last = _assistant_payloads(home)
    assert "quick_replies" not in first
    assert last == {
        "text": "The tour starts on the home screen.",
        "tool_calls": [],
        "quick_replies": _fills("Show me Strategies"),
    }


def test_replies_beside_a_confirm_card_are_not_stored_or_shown(home):
    _connect(home)
    params = _arm_params(home)
    model = ScriptedModel(
        [reply_with("Check the card.", ("paper_arm", params), (SUGGEST, {"replies": ["Confirm", "Not now"]}))]
    )

    events = _send(home, model, "Arm it on paper.", cap=24)

    # The card waits for the person; her "Confirm" and "Not now" could pass for its buttons, so they go.
    assert model.calls == 1
    [card] = _of(events, "confirm_request")
    assert card["confirm"]["tool"] == "paper_arm"
    assert _of(events, "quick_replies") == []
    assert all("quick_replies" not in payload for payload in _assistant_payloads(home))
    # Both calls are still answered in history, and only paper_arm is journaled.
    stored_tools = [payload["name"] for role, payload in _stored(home) if role == "tool"]
    assert stored_tools == ["paper_arm", SUGGEST]
    assert [r["tool"] for r in _agent_rows(home)] == ["paper_arm"]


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
    assert _of(events, "quick_replies") == [_suggested("Second idea", "Another")]
    assert _assistant_payloads(home)[-1]["quick_replies"] == _fills("Second idea", "Another")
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
    assert _of(events, "quick_replies") == [_suggested("Go on")]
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
    assert _of(events, "quick_replies") == [KEEP_GOING_EVENT]
    assert _assistant_payloads(home)[-1]["quick_replies"] == KEEP_GOING_STORED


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
        assert krell["payload"]["quick_replies"] == _fills("Standard", "Advanced settings")
        assert messages[-1]["role"] == "tool" and messages[-1]["payload"]["name"] == SUGGEST


def test_keep_going_is_stored_as_the_capped_summarys_suggestion_that_sends(home):
    _connect(home)
    summary = "I read the tour and stopped before the second step. Keep going?"
    model = ScriptedModel([reply_tools(("tour_step", {})), reply_tools(("tour_step", {})), reply_text(summary)])

    events = _send(home, model, "Tour me.", cap=1)

    # Live, M39.3's event follows the summary unchanged; stored, the reply is on the summary and sends.
    assert _types(events)[-3:] == ["message_done", "quick_replies", "done"]
    assert _of(events, "quick_replies") == [KEEP_GOING_EVENT]
    assert _assistant_payloads(home)[-1] == {"text": summary, "tool_calls": [], "quick_replies": KEEP_GOING_STORED}
    reloaded = Client(home).json("GET", "/api/v1/krell/conversation")["messages"]
    assert (reloaded[-1]["role"], reloaded[-1]["payload"]["quick_replies"]) == ("assistant", KEEP_GOING_STORED)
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
