"""Krell's token usage is what the provider reported, exactly, or it is marked as not reported.

Owner decision 6 (M39): token counts use provider-reported usage only, and a
call the provider did not report shows as "not reported", never as zero.

What counts, per each provider's documented semantics:

* Anthropic Messages: input is ``input_tokens`` plus ``cache_creation_input_tokens``
  plus ``cache_read_input_tokens`` (each only when present); output is the last
  ``output_tokens`` (cumulative in ``message_delta``, so never summed).
* OpenAI Chat Completions: ``prompt_tokens`` and ``completion_tokens`` from the
  final usage chunk.
* OpenAI Responses: ``usage.input_tokens`` and ``usage.output_tokens`` from
  ``response.completed``.

A call that completes without usage (or with a field missing) is stored as an
unreported row with no tokens. A call that failed before any response is not
stored. Usage rows carry the connection and model, survive a cleared
conversation, and the token budget counts reported tokens only.

Fakes only: scripted ``FakeAiTransport`` streams with exact numbers, the fake
keyring and an isolated home.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

import pytest

from krellbot.agent import budget as token_budget
from krellbot.agent import krell_loop
from krellbot.agent.confirm import ConfirmLedger
from krellbot.agent.conversation_store import ConversationStore
from krellbot.ai import models as ai_models
from krellbot.ai.anthropic_messages import AnthropicMessagesAdapter
from krellbot.ai.connections import ConnectionStore
from krellbot.ai.http import TransportError
from krellbot.ai.openai_compat import OpenAICompatAdapter
from krellbot.ai.types import ChatMessage, Done, Usage
from krellbot.application import user_policy
from tests.fakes.fake_ai_transport import FakeAiTransport, sse
from tests.test_krell_loop_api import (
    KEY,
    TEST_PORT,
    Client,
    ScriptedModel,
    _connect,
    _of,
    reply_text,
)

pytestmark = pytest.mark.usefixtures("fresh_keyring")

NOW = 1_764_400_000  # 2025-11-29 07:06:40 UTC
DAY = 86_400


@pytest.fixture(autouse=True)
def _fresh_context_cache():
    ai_models.clear_context_cache()
    yield
    ai_models.clear_context_cache()


_HELLO = (ChatMessage("user", "hi"),)


def _run(adapter) -> list:
    return list(adapter.stream(model="m", system="s", messages=list(_HELLO), tools=(), max_tokens=64))


def _usages(events: list) -> list[Usage]:
    return [e for e in events if isinstance(e, Usage)]


# ---- Anthropic Messages -------------------------------------------------------------------------


def _anthropic_stream(*, start_usage: dict | None, deltas: list[dict], text: str = "Hello") -> list[str]:
    message: dict = {"id": "msg_1"}
    if start_usage is not None:
        message["usage"] = start_usage
    events: list[dict] = [
        {"type": "message_start", "message": message},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}},
        {"type": "content_block_stop", "index": 0},
    ]
    for usage in deltas:
        events.append({"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": usage})
    events.append({"type": "message_stop"})
    return sse(*events, named=True)


def _anthropic(stream: list[str]) -> AnthropicMessagesAdapter:
    return AnthropicMessagesAdapter("https://api.anthropic.com", KEY, FakeAiTransport(responses=[stream]))


def test_anthropic_input_is_uncached_plus_cache_writes_plus_cache_reads():
    start = {
        "input_tokens": 1_240,
        "cache_creation_input_tokens": 3_000,
        "cache_read_input_tokens": 14_000,
        "output_tokens": 1,
    }
    events = _run(_anthropic(_anthropic_stream(start_usage=start, deltas=[{"output_tokens": 312}])))
    assert _usages(events) == [Usage(1_240 + 3_000 + 14_000, 312)]

    # Each cache field counts only when present.
    only_reads = {"input_tokens": 9, "cache_read_input_tokens": 18_231, "output_tokens": 1}
    events = _run(_anthropic(_anthropic_stream(start_usage=only_reads, deltas=[{"output_tokens": 7}])))
    assert _usages(events) == [Usage(18_240, 7)]

    plain = {"input_tokens": 18_240, "output_tokens": 1}
    events = _run(_anthropic(_anthropic_stream(start_usage=plain, deltas=[{"output_tokens": 7}])))
    assert _usages(events) == [Usage(18_240, 7)]

    # A count sent as null is not sent: it adds nothing and erases nothing.
    nulls = {
        "input_tokens": 18_000,
        "cache_creation_input_tokens": None,
        "cache_read_input_tokens": 240,
        "output_tokens": 1,
    }
    later = {"input_tokens": None, "cache_read_input_tokens": None, "output_tokens": 7}
    events = _run(_anthropic(_anthropic_stream(start_usage=nulls, deltas=[later])))
    assert _usages(events) == [Usage(18_240, 7)]


def test_anthropic_output_is_the_last_cumulative_message_delta_never_a_sum():
    start = {"input_tokens": 500, "output_tokens": 1}
    deltas = [{"output_tokens": 40}, {"output_tokens": 95}, {"output_tokens": 312}]
    events = _run(_anthropic(_anthropic_stream(start_usage=start, deltas=deltas)))
    assert _usages(events) == [Usage(500, 312)]
    assert isinstance(events[-1], Done)


def test_anthropic_input_counts_in_a_later_message_delta_replace_the_start_ones():
    """``message_delta`` usage is cumulative: when it repeats the input fields, its values win."""
    start = {"input_tokens": 100, "cache_read_input_tokens": 0, "output_tokens": 1}
    deltas = [
        {"output_tokens": 20},
        {"input_tokens": 120, "cache_read_input_tokens": 10, "cache_creation_input_tokens": 5, "output_tokens": 50},
    ]
    events = _run(_anthropic(_anthropic_stream(start_usage=start, deltas=deltas)))
    assert _usages(events) == [Usage(135, 50)]


@pytest.mark.parametrize(
    ("start", "deltas"),
    [
        # No input count at all: the output alone is not a report.
        (None, [{"output_tokens": 5}]),
        ({"output_tokens": 1}, [{"output_tokens": 5}]),
        # A count that is not a whole number of tokens is not a report.
        ({"input_tokens": "18240", "output_tokens": 1}, [{"output_tokens": 5}]),
        ({"input_tokens": -1, "output_tokens": 1}, [{"output_tokens": 5}]),
        ({"input_tokens": True, "output_tokens": 1}, [{"output_tokens": 5}]),
        # A cache field that is present but unreadable leaves the input unknown.
        ({"input_tokens": 10, "cache_read_input_tokens": 1.5, "output_tokens": 1}, [{"output_tokens": 5}]),
        # Input but never an output count.
        ({"input_tokens": 10}, []),
        ({"input_tokens": 10}, [{"output_tokens": None}]),
    ],
)
def test_anthropic_usage_missing_or_unreadable_is_not_reported(start, deltas):
    events = _run(_anthropic(_anthropic_stream(start_usage=start, deltas=deltas)))
    assert _usages(events) == []
    assert isinstance(events[-1], Done)


# ---- OpenAI Chat Completions --------------------------------------------------------------------


def _chat_stream(*usages: dict | None, text: str = "Hello") -> list[str]:
    chunks: list[dict | str] = [
        {"choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}]},
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
    ]
    chunks += [{"choices": [], "usage": usage} for usage in usages]
    chunks.append("[DONE]")
    return sse(*chunks)


def _chat(stream: list[str]) -> OpenAICompatAdapter:
    return OpenAICompatAdapter("https://api.openai.com/v1", KEY, FakeAiTransport(responses=[stream]))


def test_openai_chat_usage_is_prompt_and_completion_tokens_from_the_final_usage_chunk():
    final = {
        "prompt_tokens": 18_240,
        "completion_tokens": 312,
        "total_tokens": 18_552,
        # Cached prompt tokens are already inside prompt_tokens: never added again.
        "prompt_tokens_details": {"cached_tokens": 16_000},
        "completion_tokens_details": {"reasoning_tokens": 200},
    }
    events = _run(_chat(_chat_stream(final)))
    assert _usages(events) == [Usage(18_240, 312)]

    # Usage spread over several chunks: the last one wins, nothing is summed.
    spread = _chat_stream(
        {"prompt_tokens": 18_240, "completion_tokens": 1},
        {"prompt_tokens": 18_240, "completion_tokens": 150},
        {"prompt_tokens": 18_240, "completion_tokens": 312},
    )
    assert _usages(_run(_chat(spread))) == [Usage(18_240, 312)]


@pytest.mark.parametrize(
    "usages",
    [
        (),
        (None,),
        ({"prompt_tokens": 18_240},),
        ({"completion_tokens": 312},),
        ({"prompt_tokens": "18240", "completion_tokens": 312},),
        ({"prompt_tokens": 18_240, "completion_tokens": -3},),
        ({"total_tokens": 18_552},),
        # The final usage chunk is the report: a complete earlier one does not fill its gaps.
        ({"prompt_tokens": 18_240, "completion_tokens": 312}, {"prompt_tokens": 18_240}),
    ],
)
def test_openai_chat_usage_missing_a_field_is_not_reported(usages):
    events = _run(_chat(_chat_stream(*usages)))
    assert _usages(events) == []
    assert isinstance(events[-1], Done)


# ---- OpenAI Responses (ChatGPT sign-in) ---------------------------------------------------------


def _responses_stream(usage: dict | None, *, text: str = "Hello") -> list[str]:
    response: dict = {"id": "resp_1", "status": "completed", "output": []}
    if usage is not None:
        response["usage"] = usage
    return sse(
        {"type": "response.created", "response": {"id": "resp_1", "status": "in_progress"}},
        {"type": "response.output_text.delta", "item_id": "m", "output_index": 0, "content_index": 0, "delta": text},
        {"type": "response.completed", "response": response},
        named=True,
    )


def _responses(transport: FakeAiTransport) -> OpenAICompatAdapter:
    return OpenAICompatAdapter("https://api.openai.com/v1", KEY, transport, api="responses")


def test_responses_usage_is_input_and_output_tokens_from_response_completed():
    usage = {
        "input_tokens": 18_240,
        "input_tokens_details": {"cached_tokens": 12_000},
        "output_tokens": 312,
        "output_tokens_details": {"reasoning_tokens": 64},
        "total_tokens": 18_552,
    }
    events = _run(_responses(FakeAiTransport(responses=[_responses_stream(usage)])))
    assert _usages(events) == [Usage(18_240, 312)]


@pytest.mark.parametrize(
    "usage",
    [
        None,
        {},
        {"input_tokens": 18_240},
        {"output_tokens": 312},
        {"input_tokens": 18_240.0, "output_tokens": 312},
        {"input_tokens": 18_240, "output_tokens": None},
    ],
)
def test_responses_usage_missing_a_field_is_not_reported(usage):
    events = _run(_responses(FakeAiTransport(responses=[_responses_stream(usage)])))
    assert _usages(events) == []
    assert isinstance(events[-1], Done)


# ---- the store ----------------------------------------------------------------------------------

# The three CREATE statements the engine ran before M39.8, verbatim.
_OLD_SCHEMA = (
    (
        "CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY AUTOINCREMENT, role TEXT NOT NULL, "
        "payload TEXT NOT NULL, ts INTEGER NOT NULL)"
    ),
    "CREATE TABLE IF NOT EXISTS profile (id INTEGER PRIMARY KEY CHECK (id = 1), mode TEXT, answers TEXT NOT NULL)",
    (
        "CREATE TABLE IF NOT EXISTS usage (id INTEGER PRIMARY KEY AUTOINCREMENT, input_tokens INTEGER NOT NULL, "
        "output_tokens INTEGER NOT NULL, ts INTEGER NOT NULL, cleared INTEGER NOT NULL DEFAULT 0)"
    ),
)


def _old_store(home: Path) -> Path:
    """A ``krell.sqlite`` written by the engine before usage rows had a connection, model and flag."""
    path = home / "krell.sqlite"
    conn = sqlite3.connect(path)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        for statement in _OLD_SCHEMA:
            conn.execute(statement)
        conn.execute("INSERT INTO messages (role, payload, ts) VALUES ('user', '{\"text\": \"hi\"}', ?)", (NOW,))
        conn.executemany(
            "INSERT INTO usage (input_tokens, output_tokens, ts, cleared) VALUES (?, ?, ?, ?)",
            [(1_000, 200, NOW - 3 * DAY, 1), (18_240, 312, NOW - 60, 0), (40, 2, NOW, 0)],
        )
        conn.commit()
    finally:
        conn.close()
    return path


def _usage_columns(path: Path) -> list[str]:
    conn = sqlite3.connect(path)
    try:
        return [row[1] for row in conn.execute("PRAGMA table_info(usage)")]
    finally:
        conn.close()


def _rows(path: Path) -> list[tuple]:
    conn = sqlite3.connect(path)
    try:
        return conn.execute(
            "SELECT id, input_tokens, output_tokens, ts, cleared, connection_id, model_id, reported "
            "FROM usage ORDER BY id"
        ).fetchall()
    finally:
        conn.close()


def test_an_old_store_migrates_once_and_its_rows_read_as_reported_with_model_unknown(home):
    path = _old_store(home)
    limits = user_policy.DEFAULT_AGENT_LIMITS

    store = ConversationStore(home, clock=lambda: NOW)
    assert _usage_columns(path) == [
        "id",
        "input_tokens",
        "output_tokens",
        "ts",
        "cleared",
        "connection_id",
        "model_id",
        "reported",
    ]
    assert _rows(path) == [
        (1, 1_000, 200, NOW - 3 * DAY, 1, None, None, 1),
        (2, 18_240, 312, NOW - 60, 0, None, None, 1),
        (3, 40, 2, NOW, 0, None, None, 1),
    ]
    # The conversation survives the migration, and the budget's numbers are what they were.
    assert [m.payload for m in store.history()] == [{"text": "hi"}]
    assert store.conversation_tokens() == 18_240 + 312 + 40 + 2
    assert store.month_tokens(now=NOW) == 1_000 + 200 + 18_240 + 312 + 40 + 2
    before = token_budget.check(store, limits, now=NOW)

    # Opening it again changes nothing.
    migrated = _rows(path)
    again = ConversationStore(home, clock=lambda: NOW)
    assert _rows(path) == migrated
    assert len(_usage_columns(path)) == 8
    assert token_budget.check(again, limits, now=NOW) == before
    assert again.usage_summary(since=0) == [
        {
            "connection_id": None,
            "model_id": None,
            "input_tokens": 1_000 + 18_240 + 40,
            "output_tokens": 200 + 312 + 2,
            "reported_calls": 3,
            "unreported_calls": 0,
        }
    ]
    # New rows continue after the old ids.
    again.record_usage(5, 5, ts=NOW, connection_id="c_aaaaaaaaaaaa", model_id="gpt-test")
    assert _rows(path)[-1] == (4, 5, 5, NOW, 0, "c_aaaaaaaaaaaa", "gpt-test", 1)


def test_an_old_store_opened_by_several_threads_at_once_migrates_once_and_keeps_every_row(home):
    path = _old_store(home)
    start = threading.Barrier(4)
    opened: list[ConversationStore] = []
    failures: list[BaseException] = []

    def open_store() -> None:
        start.wait()
        try:
            opened.append(ConversationStore(home, clock=lambda: NOW))
        except BaseException as exc:  # noqa: BLE001 — reported below
            failures.append(exc)

    threads = [threading.Thread(target=open_store) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert failures == [] and len(opened) == 4
    assert [row[:3] for row in _rows(path)] == [(1, 1_000, 200), (2, 18_240, 312), (3, 40, 2)]
    assert len(_usage_columns(path)) == 8
    assert all(store.conversation_tokens() == 18_240 + 312 + 40 + 2 for store in opened)


def test_an_unreported_row_holds_no_tokens_and_never_counts_toward_the_budget(home):
    store = ConversationStore(home, clock=lambda: NOW)
    store.record_usage(100, 20, ts=NOW, connection_id="c_aaaaaaaaaaaa", model_id="gpt-test")
    store.record_unreported_usage(ts=NOW, connection_id="c_aaaaaaaaaaaa", model_id="gpt-test")
    store.record_unreported_usage(ts=NOW, connection_id="c_bbbbbbbbbbbb", model_id="other")

    rows = _rows(store.path)
    assert [(r[1], r[2], r[7]) for r in rows] == [(100, 20, 1), (None, None, 0), (None, None, 0)]
    assert store.conversation_tokens() == 120
    assert store.month_tokens(now=NOW) == 120
    assert store.usage_summary(since=NOW) == [
        {
            "connection_id": "c_aaaaaaaaaaaa",
            "model_id": "gpt-test",
            "input_tokens": 100,
            "output_tokens": 20,
            "reported_calls": 1,
            "unreported_calls": 1,
        },
        {
            # Only unreported calls: the tokens are not known, never zero.
            "connection_id": "c_bbbbbbbbbbbb",
            "model_id": "other",
            "input_tokens": None,
            "output_tokens": None,
            "reported_calls": 0,
            "unreported_calls": 1,
        },
    ]

    # The table itself refuses a row that mixes the two.
    conn = sqlite3.connect(store.path)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO usage (input_tokens, output_tokens, ts, reported) VALUES (0, 0, 1, 0)")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO usage (input_tokens, output_tokens, ts, reported) VALUES (NULL, 3, 1, 1)")
    finally:
        conn.close()


def test_usage_rows_survive_a_cleared_conversation(home):
    store = ConversationStore(home, clock=lambda: NOW)
    store.record_usage(18_240, 312, ts=NOW, connection_id="c_aaaaaaaaaaaa", model_id="gpt-test")
    store.record_unreported_usage(ts=NOW, connection_id="c_aaaaaaaaaaaa", model_id="gpt-test")
    store.clear()
    assert store.conversation_tokens() == 0
    assert store.month_tokens(now=NOW) == 18_552
    [row] = store.usage_summary(since=NOW - DAY)
    assert (row["input_tokens"], row["output_tokens"], row["unreported_calls"]) == (18_240, 312, 1)


# ---- the loop records what the provider reported ------------------------------------------------


def _summary(home: Path) -> list[dict]:
    return ConversationStore(home).usage_summary(since=0)


def test_a_reported_call_records_its_exact_numbers_with_its_connection_and_model(home):
    conn_id = _connect(home)
    model = ScriptedModel([reply_text("Hi.", usage=(18_240, 312))])
    events = Client(home, model).stream("/api/v1/krell/messages", {"text": "Hello"})

    [usage] = _of(events, "usage")
    assert usage == {
        "type": "usage",
        "reported": True,
        "input_tokens": 18_240,
        "output_tokens": 312,
        "context_window": None,
    }
    assert _summary(home) == [
        {
            "connection_id": conn_id,
            "model_id": "gpt-test",
            "input_tokens": 18_240,
            "output_tokens": 312,
            "reported_calls": 1,
            "unreported_calls": 0,
        }
    ]
    budget = _of(events, "budget")[-1]
    assert budget["conversation_used"] == 18_552


def test_a_call_the_provider_did_not_report_is_an_unreported_row_never_zero(home):
    conn_id = _connect(home)
    model = ScriptedModel([reply_text("Hi.", usage=(10, 5)), reply_text("Again.", usage=None)])
    client = Client(home, model)
    client.stream("/api/v1/krell/messages", {"text": "Hello"})
    events = client.stream("/api/v1/krell/messages", {"text": "Once more"})

    [usage] = _of(events, "usage")
    assert usage == {
        "type": "usage",
        "reported": False,
        "input_tokens": None,
        "output_tokens": None,
        "context_window": None,
    }
    assert _summary(home) == [
        {
            "connection_id": conn_id,
            "model_id": "gpt-test",
            "input_tokens": 10,
            "output_tokens": 5,
            "reported_calls": 1,
            "unreported_calls": 1,
        }
    ]
    # The budget counts reported tokens only, so the unreported call changes nothing there.
    assert _of(events, "budget")[-1]["conversation_used"] == 15
    assert ConversationStore(home).conversation_tokens() == 15


def test_a_call_that_failed_before_any_response_is_not_counted(home):
    _connect(home)
    model = ScriptedModel([TransportError(503, "upstream unavailable")])
    events = Client(home, model).stream("/api/v1/krell/messages", {"text": "Hello"})
    assert _of(events, "error")
    assert _of(events, "usage") == []
    assert _summary(home) == []


def test_a_call_that_streamed_text_and_then_failed_without_usage_is_an_unreported_row(home):
    conn_id = _connect(home)
    cut = sse({"choices": [{"index": 0, "delta": {"content": "Half an ans"}, "finish_reason": None}]})
    model = ScriptedModel([[*cut, TransportError(None, "connection reset")]])
    events = Client(home, model).stream("/api/v1/krell/messages", {"text": "Hello"})
    assert _of(events, "error")
    assert [u["reported"] for u in _of(events, "usage")] == [False]
    assert _summary(home) == [
        {
            "connection_id": conn_id,
            "model_id": "gpt-test",
            "input_tokens": None,
            "output_tokens": None,
            "reported_calls": 0,
            "unreported_calls": 1,
        }
    ]


def test_a_call_that_sent_its_final_usage_and_then_failed_keeps_the_reported_numbers(home):
    _connect(home)
    lines = sse(
        {"choices": [{"index": 0, "delta": {"content": "Half"}, "finish_reason": None}]},
        {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
        {"choices": [], "usage": {"prompt_tokens": 900, "completion_tokens": 4}},
    )
    # The connection drops after the final usage chunk, before [DONE].
    model = ScriptedModel([[*lines, TransportError(None, "connection reset")]])
    events = Client(home, model).stream("/api/v1/krell/messages", {"text": "Hello"})
    assert [(u["reported"], u["input_tokens"], u["output_tokens"]) for u in _of(events, "usage")] == [(True, 900, 4)]
    [row] = _summary(home)
    assert (row["input_tokens"], row["output_tokens"], row["reported_calls"], row["unreported_calls"]) == (
        900,
        4,
        1,
        0,
    )


def _unreported_once(conn_id: str, model_id: str) -> list[dict]:
    return [
        {
            "connection_id": conn_id,
            "model_id": model_id,
            "input_tokens": None,
            "output_tokens": None,
            "reported_calls": 0,
            "unreported_calls": 1,
        }
    ]


def test_a_running_chat_count_before_the_finish_reason_is_never_stored_as_reported(home):
    """Some servers send usage on every chunk. Before the finish_reason chunk that is a running count."""
    conn_id = _connect(home)
    lines = sse(
        {
            "choices": [{"index": 0, "delta": {"content": "Hel"}, "finish_reason": None}],
            "usage": {"prompt_tokens": 18_240, "completion_tokens": 1},
        },
        {
            "choices": [{"index": 0, "delta": {"content": "lo"}, "finish_reason": None}],
            "usage": {"prompt_tokens": 18_240, "completion_tokens": 2},
        },
    )
    model = ScriptedModel([[*lines, TransportError(None, "connection reset")]])
    events = Client(home, model).stream("/api/v1/krell/messages", {"text": "Hello"})
    assert _of(events, "error")
    assert [(u["reported"], u["input_tokens"]) for u in _of(events, "usage")] == [(False, None)]
    assert _summary(home) == _unreported_once(conn_id, "gpt-test")

    # The adapter still passes the running count on, marked as not final.
    adapter = _chat([*lines, "data: {not json\n", "\n"])
    out = _run(adapter)
    assert [(u, u.final) for u in _usages(out)] == [(Usage(18_240, 2), False)]

    # On and after the finish_reason chunk, the count is final.
    finished = _chat(
        sse(
            {
                "choices": [{"index": 0, "delta": {"content": "Hi"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 18_240, "completion_tokens": 3},
            },
            "[DONE]",
        )
    )
    assert [(u, u.final) for u in _usages(_run(finished))] == [(Usage(18_240, 3), True)]


def _anthropic_connection(home: Path) -> str:
    store = ConnectionStore(home, allow_injected_fake_backend=True)
    conn = store.add("anthropic", model="claude-test", credential=KEY)
    store.activate(conn.id)
    store.set_capability(conn.id, "tools")
    return conn.id


_OPENING = {"type": "message_start", "message": {"id": "m", "usage": {"input_tokens": 18_240, "output_tokens": 1}}}
_TEXT = [
    {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Half an ans"}},
]
_OVERLOADED = {"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}


def test_anthropic_text_then_a_dropped_connection_is_unreported_never_the_opening_count(home):
    conn_id = _anthropic_connection(home)
    stream = [*sse(_OPENING, *_TEXT, named=True), TransportError(None, "connection reset")]
    events = Client(home, ScriptedModel([stream])).stream("/api/v1/krell/messages", {"text": "Hello"})
    assert _of(events, "error")
    assert [u["reported"] for u in _of(events, "usage")] == [False]
    assert _summary(home) == _unreported_once(conn_id, "claude-test")
    assert ConversationStore(home).conversation_tokens() == 0


def test_anthropic_text_then_an_overloaded_error_is_unreported_never_the_opening_count(home):
    conn_id = _anthropic_connection(home)
    stream = sse(_OPENING, *_TEXT, _OVERLOADED, named=True)
    events = Client(home, ScriptedModel([stream])).stream("/api/v1/krell/messages", {"text": "Hello"})
    assert _of(events, "error")[0]["code"] == "provider_unavailable"
    assert [u["reported"] for u in _of(events, "usage")] == [False]
    assert _summary(home) == _unreported_once(conn_id, "claude-test")
    assert ConversationStore(home).conversation_tokens() == 0


def test_anthropic_opening_count_then_an_error_with_no_answer_is_not_counted(home):
    _anthropic_connection(home)
    stream = sse(_OPENING, _OVERLOADED, named=True)
    events = Client(home, ScriptedModel([stream])).stream("/api/v1/krell/messages", {"text": "Hello"})
    assert _of(events, "error")
    assert _of(events, "usage") == []
    assert _summary(home) == []


def test_anthropic_message_stop_with_no_message_delta_is_unreported(home):
    conn_id = _anthropic_connection(home)
    stream = sse(_OPENING, *_TEXT, {"type": "content_block_stop", "index": 0}, {"type": "message_stop"}, named=True)
    events = Client(home, ScriptedModel([stream])).stream("/api/v1/krell/messages", {"text": "Hello"})
    assert not _of(events, "error")
    assert [u["reported"] for u in _of(events, "usage")] == [False]
    assert _summary(home) == _unreported_once(conn_id, "claude-test")


def test_anthropic_usage_is_final_only_once_a_message_delta_gives_the_output_count():
    no_delta = sse(_OPENING, *_TEXT, {"type": "content_block_stop", "index": 0}, {"type": "message_stop"}, named=True)
    assert [(u, u.final) for u in _usages(_run(_anthropic(no_delta)))] == [(Usage(18_240, 1), False)]

    errored = sse(_OPENING, *_TEXT, _OVERLOADED, named=True)
    assert [(u, u.final) for u in _usages(_run(_anthropic(errored)))] == [(Usage(18_240, 1), False)]

    # A message_delta with no output count does not make the opening count final either.
    stop_only = _anthropic_stream(start_usage=_OPENING["message"]["usage"], deltas=[{}])
    assert [(u, u.final) for u in _usages(_run(_anthropic(stop_only)))] == [(Usage(18_240, 1), False)]

    complete = _anthropic_stream(start_usage=_OPENING["message"]["usage"], deltas=[{"output_tokens": 312}])
    assert [(u, u.final) for u in _usages(_run(_anthropic(complete)))] == [(Usage(18_240, 312), True)]

    # Once given, the final count stands even if the stream then breaks.
    delta_then_error = sse(
        _OPENING,
        *_TEXT,
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 312}},
        _OVERLOADED,
        named=True,
    )
    assert [(u, u.final) for u in _usages(_run(_anthropic(delta_then_error)))] == [(Usage(18_240, 312), True)]


def test_anthropic_cache_tokens_reach_the_store_exactly(home):
    store = ConnectionStore(home, allow_injected_fake_backend=True)
    conn = store.add("anthropic", model="claude-test", credential=KEY)
    store.activate(conn.id)
    store.set_capability(conn.id, "tools")
    start = {
        "input_tokens": 1_240,
        "cache_creation_input_tokens": 3_000,
        "cache_read_input_tokens": 14_000,
        "output_tokens": 1,
    }
    stream = _anthropic_stream(start_usage=start, deltas=[{"output_tokens": 40}, {"output_tokens": 312}])
    events = Client(home, ScriptedModel([stream])).stream("/api/v1/krell/messages", {"text": "Hello"})

    [usage] = _of(events, "usage")
    assert (usage["reported"], usage["input_tokens"], usage["output_tokens"]) == (True, 18_240, 312)
    assert _summary(home) == [
        {
            "connection_id": conn.id,
            "model_id": "claude-test",
            "input_tokens": 18_240,
            "output_tokens": 312,
            "reported_calls": 1,
            "unreported_calls": 0,
        }
    ]


def test_responses_api_usage_reaches_the_store_exactly(home, monkeypatch):
    conn_id = _connect(home)
    transport = ScriptedModel(
        [
            _responses_stream(
                {"input_tokens": 18_240, "input_tokens_details": {"cached_tokens": 9_000}, "output_tokens": 312}
            )
        ]
    )

    def responses_adapter(self, conn, transport=None):
        return OpenAICompatAdapter(conn.base_url, KEY, transport, api="responses")

    monkeypatch.setattr(ConnectionStore, "adapter", responses_adapter)
    events = Client(home, transport).stream("/api/v1/krell/messages", {"text": "Hello"})

    [usage] = _of(events, "usage")
    assert (usage["reported"], usage["input_tokens"], usage["output_tokens"]) == (True, 18_240, 312)
    [row] = _summary(home)
    assert (row["connection_id"], row["model_id"], row["input_tokens"], row["output_tokens"]) == (
        conn_id,
        "gpt-test",
        18_240,
        312,
    )


class GatedModelList(ScriptedModel):
    """A scripted model whose model list answers only once the test releases it."""

    def __init__(self, replies: list, models: dict) -> None:
        super().__init__(replies, json_responses=[models])
        self.asked = threading.Event()
        self.release = threading.Event()

    def get_json(self, url: str, headers: dict[str, str], timeout: float) -> dict:
        self.asked.set()
        assert self.release.wait(10), "the test never released the model list"
        return super().get_json(url, headers, timeout)


_LISTED = {"data": [{"id": "gpt-test", "context_window": 128_000}, {"id": "gpt-other"}]}


def _warmed(home: Path, conn_id: str) -> None:
    warm = krell_loop.context_warm(home, conn_id)
    assert warm is not None
    warm.join(10)
    assert not warm.is_alive()


def test_a_turn_never_waits_on_the_context_window_and_shows_it_once_the_cache_holds_it(home):
    conn_id = _connect(home)
    model = GatedModelList([reply_text("Hi.", usage=(18_240, 312)), reply_text("Again.", usage=(19_000, 20))], _LISTED)
    client = Client(home, model)
    # The model list is held back for the whole first turn: the turn ends anyway, with no window yet.
    first = client.stream("/api/v1/krell/messages", {"text": "Hello"})
    assert model.asked.wait(10)
    assert [(u["input_tokens"], u["context_window"]) for u in _of(first, "usage")] == [(18_240, None)]

    model.release.set()
    _warmed(home, conn_id)
    assert ai_models.cached_context_window(home, conn_id, "gpt-test") == 128_000
    second = client.stream("/api/v1/krell/messages", {"text": "Again"})
    assert [(u["input_tokens"], u["context_window"]) for u in _of(second, "usage")] == [(19_000, 128_000)]

    # One model list per connection per process, from the provider itself; nothing goes anywhere else.
    assert [r["url"] for r in model.get_requests] == ["https://api.openai.com/v1/models"]
    assert all(r["url"].startswith("https://api.openai.com/") for r in model.requests)


def test_the_context_window_is_null_when_the_provider_does_not_say(home):
    conn_id = _connect(home)
    model = ScriptedModel(
        [reply_text("Hi.", usage=(18_240, 312)), reply_text("Again.", usage=(18_300, 12))],
        json_responses=[{"data": [{"id": "gpt-test"}]}],
    )
    client = Client(home, model)
    client.stream("/api/v1/krell/messages", {"text": "Hello"})
    _warmed(home, conn_id)
    events = client.stream("/api/v1/krell/messages", {"text": "Again"})
    [usage] = _of(events, "usage")
    assert (usage["reported"], usage["context_window"]) == (True, None)


def test_an_unreported_call_sends_no_context_window(home):
    conn_id = _connect(home)
    model = ScriptedModel(
        [reply_text("Hi.", usage=(10, 5)), reply_text("Again.", usage=None)],
        json_responses=[_LISTED],
    )
    client = Client(home, model)
    client.stream("/api/v1/krell/messages", {"text": "Hello"})
    _warmed(home, conn_id)
    events = client.stream("/api/v1/krell/messages", {"text": "Again"})
    [usage] = _of(events, "usage")
    assert (usage["reported"], usage["context_window"]) == (False, None)


def test_the_cached_window_read_does_no_io(home, monkeypatch):
    conn_id = _connect(home)

    def no_io(*args, **kwargs):
        raise AssertionError("cached_context_window must not list models")

    monkeypatch.setattr(ai_models, "list_for_connection", no_io)
    monkeypatch.setattr(ConnectionStore, "credential", no_io)
    assert ai_models.cached_context_window(home, conn_id, "gpt-test") is None
    ai_models._remember(home, conn_id, [ai_models.ModelInfo("gpt-test", None, 128_000)])
    assert ai_models.cached_context_window(home, conn_id, "gpt-test") == 128_000
    assert ai_models.cached_context_window(home, conn_id, "gpt-other") is None
    assert ai_models.cached_context_window(home, "c_bbbbbbbbbbbb", "gpt-test") is None


class FlakyModelList(ScriptedModel):
    """The model list answers 503 first; any later ask waits until the test releases it."""

    def __init__(self, replies: list) -> None:
        super().__init__(replies, json_responses=[TransportError(503, "upstream unavailable"), _LISTED])
        self.release = threading.Event()

    def get_json(self, url: str, headers: dict[str, str], timeout: float) -> dict:
        if self.get_requests:
            assert self.release.wait(10), "the test never released the model list"
        return super().get_json(url, headers, timeout)


def _windows(events: list[dict]) -> list[object]:
    return [u["context_window"] for u in _of(events, "usage")]


def test_a_failed_warm_is_tried_again_after_the_backoff_and_then_shows_the_window(home, monkeypatch):
    conn_id = _connect(home)
    now = [1_000.0]
    monkeypatch.setattr(ai_models, "_monotonic", lambda: now[0])
    model = FlakyModelList([reply_text(f"Answer {n}.", usage=(18_240 + n, 10)) for n in range(4)])
    client = Client(home, model)

    # 1. The model list answers 503: the window is unknown, so the ring stays hidden.
    assert _windows(client.stream("/api/v1/krell/messages", {"text": "One"})) == [None]
    _warmed(home, conn_id)
    assert len(model.get_requests) == 1 and not ai_models.context_known(home, conn_id)

    # 2. Within the backoff, the next turn's warm asks nothing.
    assert _windows(client.stream("/api/v1/krell/messages", {"text": "Two"})) == [None]
    _warmed(home, conn_id)
    assert len(model.get_requests) == 1

    # 3. Once the backoff has passed, the next turn's warm asks again (held back here, so the turn shows none)...
    now[0] += 301
    assert _windows(client.stream("/api/v1/krell/messages", {"text": "Three"})) == [None]
    model.release.set()
    _warmed(home, conn_id)
    assert len(model.get_requests) == 2
    assert ai_models.cached_context_window(home, conn_id, "gpt-test") == 128_000

    # ...and the next usage event carries the window. With the answer cached, no warm starts again.
    warm = krell_loop.context_warm(home, conn_id)
    assert _windows(client.stream("/api/v1/krell/messages", {"text": "Four"})) == [128_000]
    assert krell_loop.context_warm(home, conn_id) is warm
    assert len(model.get_requests) == 2


def test_no_warm_starts_again_for_a_connection_whose_preset_has_no_model_list(home):
    store = ConnectionStore(home, allow_injected_fake_backend=True)
    conn = store.add("custom_anthropic", model="local", credential=KEY, base_url="https://gateway.example.com")
    store.activate(conn.id)
    store.set_capability(conn.id, "tools")
    model = ScriptedModel(
        [_anthropic_stream(start_usage={"input_tokens": 9, "output_tokens": 1}, deltas=[{"output_tokens": 3}])] * 2
    )
    client = Client(home, model)
    client.stream("/api/v1/krell/messages", {"text": "One"})
    _warmed(home, conn.id)
    first = krell_loop.context_warm(home, conn.id)
    # Remembered as unknown, with no request: the next turn starts no thread.
    assert ai_models.context_known(home, conn.id) and model.get_requests == []
    events = client.stream("/api/v1/krell/messages", {"text": "Two"})
    assert _windows(events) == [None]
    assert krell_loop.context_warm(home, conn.id) is first


def test_a_warm_still_running_is_not_started_twice(home):
    conn_id = _connect(home)
    model = GatedModelList([reply_text("One.", usage=(10, 5)), reply_text("Two.", usage=(10, 5))], _LISTED)
    client = Client(home, model)
    client.stream("/api/v1/krell/messages", {"text": "One"})
    assert model.asked.wait(10)
    first = krell_loop.context_warm(home, conn_id)
    client.stream("/api/v1/krell/messages", {"text": "Two"})
    assert krell_loop.context_warm(home, conn_id) is first
    model.release.set()
    _warmed(home, conn_id)
    assert len(model.get_requests) == 1


# ---- the ring after a reload --------------------------------------------------------------------


def _reloaded_context(client: Client) -> object:
    return client.json("GET", "/api/v1/krell/conversation")["context"]


def test_a_reload_carries_the_last_reported_requests_input_and_the_cached_window(home):
    conn_id = _connect(home)
    model = ScriptedModel(
        [reply_text("Hi.", usage=(18_240, 312)), reply_text("Again.", usage=None)],
        json_responses=[_LISTED],
    )
    client = Client(home, model)
    assert _reloaded_context(client) is None  # nothing has been asked yet
    client.stream("/api/v1/krell/messages", {"text": "Hello"})
    _warmed(home, conn_id)
    assert _reloaded_context(client) == {"input_tokens": 18_240, "context_window": 128_000}

    # The conversation read itself never reads the keychain or lists models.
    asked = len(model.get_requests)
    assert _reloaded_context(client) == {"input_tokens": 18_240, "context_window": 128_000}
    assert len(model.get_requests) == asked

    # The last request was not reported: the ring hides, never showing the older number.
    client.stream("/api/v1/krell/messages", {"text": "Again"})
    assert _reloaded_context(client) is None


def test_a_reload_shows_no_ring_after_a_clear_a_model_change_or_an_engine_restart(home):
    conn_id = _connect(home)
    model = ScriptedModel([reply_text("Hi.", usage=(18_240, 312))], json_responses=[_LISTED])
    client = Client(home, model)
    client.stream("/api/v1/krell/messages", {"text": "Hello"})
    _warmed(home, conn_id)
    assert _reloaded_context(client) == {"input_tokens": 18_240, "context_window": 128_000}

    # An engine restart empties the cache: the window is unknown, so no ring.
    ai_models.clear_context_cache()
    assert _reloaded_context(client) is None
    ai_models._remember(home, conn_id, [ai_models.ModelInfo("gpt-test", None, 128_000)])
    assert _reloaded_context(client) is not None

    # Another active connection: the last request was not on it.
    store = ConnectionStore(home, allow_injected_fake_backend=True)
    other = store.add("openai", model="gpt-other", credential=KEY)
    store.activate(other.id)
    store.set_capability(other.id, "tools")
    assert _reloaded_context(client) is None
    store.activate(conn_id)
    assert _reloaded_context(client) is not None

    # A cleared conversation has no last request.
    client.call("DELETE", "/api/v1/krell/conversation")
    assert _reloaded_context(client) is None


def _direct_loop(home: Path, transport: FakeAiTransport) -> krell_loop.KrellLoop:
    def clock() -> float:
        return NOW

    ledger = ConfirmLedger(clock=clock)
    return krell_loop.KrellLoop(
        home,
        core=krell_loop.build_krell_core(home, clock=clock, ledger=ledger),
        store=ConversationStore(home, clock=clock),
        connections=ConnectionStore(home, allow_injected_fake_backend=True),
        clock=clock,
        ledger=ledger,
        transport=transport,
    )


def test_an_answer_the_person_left_mid_stream_is_an_unreported_row(home):
    conn_id = _connect(home)
    lines = sse(
        {"choices": [{"index": 0, "delta": {"content": "Hel"}, "finish_reason": None}]},
        {"choices": [{"index": 0, "delta": {"content": "lo"}, "finish_reason": "stop"}]},
        {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 5}},
        "[DONE]",
    )
    events = _direct_loop(home, ScriptedModel([lines])).send("Hello")
    for event in events:
        if event["type"] == "text_delta":
            break
    events.close()  # the workstation went away before the provider reported anything
    assert _summary(home) == [
        {
            "connection_id": conn_id,
            "model_id": "gpt-test",
            "input_tokens": None,
            "output_tokens": None,
            "reported_calls": 0,
            "unreported_calls": 1,
        }
    ]


# ---- Settings → Usage ---------------------------------------------------------------------------


def _usage_path(today: object, month: object) -> str:
    return f"/api/v1/krell/usage?today_start={today}&month_start={month}"


def test_the_usage_route_groups_today_and_this_month_by_connection_and_model(home):
    conn_id = _connect(home)
    month_start = NOW - 10 * DAY
    today_start = NOW - 3_600
    store = ConversationStore(home)
    store.record_usage(7, 7, ts=month_start - 1)  # last month: in neither window
    store.record_usage(1_000, 200, ts=month_start)  # an old row: model not recorded
    store.record_usage(5_000, 400, ts=month_start + DAY, connection_id=conn_id, model_id="gpt-test")
    store.record_usage(18_240, 312, ts=today_start, connection_id=conn_id, model_id="gpt-test")
    store.record_usage(760, 88, ts=NOW, connection_id=conn_id, model_id="gpt-test")
    store.record_unreported_usage(ts=NOW, connection_id=conn_id, model_id="gpt-test")
    store.record_unreported_usage(ts=NOW, connection_id="c_gonegonegone", model_id="removed-model")
    store.record_unreported_usage(ts=month_start + 2 * DAY, connection_id=conn_id, model_id="gpt-test")

    client = Client(home, ScriptedModel())
    body = client.json("GET", _usage_path(today_start, month_start))

    assert body["ok"] is True
    assert body["today"] == {
        "start": today_start,
        "unreported_calls": 2,
        "models": [
            {
                "connection_id": conn_id,
                "connection_label": "OpenAI",
                "model_id": "gpt-test",
                "input_tokens": 18_240 + 760,
                "output_tokens": 312 + 88,
                "reported_calls": 2,
                "unreported_calls": 1,
            },
            {
                "connection_id": "c_gonegonegone",
                "connection_label": None,
                "model_id": "removed-model",
                "input_tokens": None,
                "output_tokens": None,
                "reported_calls": 0,
                "unreported_calls": 1,
            },
        ],
    }
    assert body["month"] == {
        "start": month_start,
        "unreported_calls": 3,
        "models": [
            {
                "connection_id": conn_id,
                "connection_label": "OpenAI",
                "model_id": "gpt-test",
                "input_tokens": 5_000 + 18_240 + 760,
                "output_tokens": 400 + 312 + 88,
                "reported_calls": 3,
                "unreported_calls": 2,
            },
            {
                "connection_id": "c_gonegonegone",
                "connection_label": None,
                "model_id": "removed-model",
                "input_tokens": None,
                "output_tokens": None,
                "reported_calls": 0,
                "unreported_calls": 1,
            },
            {
                "connection_id": None,
                "connection_label": None,
                "model_id": None,
                "input_tokens": 1_000,
                "output_tokens": 200,
                "reported_calls": 1,
                "unreported_calls": 0,
            },
        ],
    }
    # The limits, as the engine counts them: reported tokens only.
    assert set(body["budget"]) >= {"conversation_used", "conversation_limit", "month_used", "month_limit", "exhausted"}


@pytest.mark.parametrize(
    "query",
    [
        "",
        "?today_start=1764396400",
        "?month_start=1764396400",
        "?today_start=&month_start=1",
        "?today_start=abc&month_start=1",
        "?today_start=1.5&month_start=1",
        "?today_start=-1&month_start=1",
        "?today_start=1e9&month_start=1",
        "?today_start=0x10&month_start=1",
        "?today_start=%201&month_start=1",
        "?today_start=99999999999999999999&month_start=1",
        "?today_start=1&month_start=1&today_start=2",
    ],
)
def test_the_usage_route_refuses_a_bad_window_start_with_400(home, query):
    client = Client(home, ScriptedModel())
    status, _headers, raw = client.call("GET", f"/api/v1/krell/usage{query}")
    assert status == 400, raw
    body = json.loads(raw)
    assert body["ok"] is False
    assert body["code"] == "krell_usage_window_invalid"
    assert isinstance(body["detail"], str) and body["detail"]


def test_the_usage_route_needs_the_session_and_a_loopback_origin(home):
    client = Client(home, ScriptedModel())
    path = _usage_path(NOW - 60, NOW - DAY)
    assert client.call("GET", path, cookie=False)[0] == 403
    assert client.call("GET", path, origin="https://krellbot.dev")[0] == 403
    assert client.call("GET", path, origin=f"http://127.0.0.1:{TEST_PORT}")[0] == 200
    assert client.call("GET", path, origin=None)[0] == 200


def test_the_usage_route_never_returns_a_key_a_token_or_a_cost(home):
    conn_id = _connect(home)
    ConversationStore(home).record_usage(18_240, 312, ts=NOW, connection_id=conn_id, model_id="gpt-test")
    client = Client(home, ScriptedModel())
    status, headers, raw = client.call("GET", _usage_path(NOW - 60, NOW - DAY))
    assert status == 200
    assert headers["cache-control"] == "no-store"
    text = raw.decode("utf-8")
    assert KEY not in text
    for word in ("cost", "price", "usd", "dollar", "$", "credential", "api_key"):
        assert word not in text.lower()


def test_reading_usage_makes_no_provider_call(home):
    _connect(home)
    model = ScriptedModel()
    Client(home, model).json("GET", _usage_path(NOW - 60, NOW - DAY))
    assert model.calls == 0 and model.get_requests == []


def test_a_conversation_read_still_reports_the_budget_from_reported_tokens_only(home):
    conn_id = _connect(home)
    store = ConversationStore(home)
    now = int(time.time())
    store.record_usage(60, 40, ts=now, connection_id=conn_id, model_id="gpt-test")
    store.record_unreported_usage(ts=now, connection_id=conn_id, model_id="gpt-test")
    body = Client(home, ScriptedModel()).json("GET", "/api/v1/krell/conversation")
    assert body["budget"]["conversation_used"] == 100
    assert body["budget"]["month_used"] == 100


def test_provider_errors_after_text_still_end_the_turn_with_their_typed_code(home):
    """The unreported row is bookkeeping only: the turn still ends exactly as before."""
    _connect(home)
    cut = sse({"choices": [{"index": 0, "delta": {"content": "Half"}, "finish_reason": None}]})
    model = ScriptedModel([[*cut, TransportError(None, "connection reset")]])
    events = Client(home, model).stream("/api/v1/krell/messages", {"text": "Hello"})
    [error] = _of(events, "error")
    assert error["code"] == "provider_unavailable"
    assert events[-1] == {"type": "done"}
