"""Anthropic Messages streaming adapter.

Usage is what Anthropic reports, exactly (M39.8). The input is
``input_tokens`` plus ``cache_creation_input_tokens`` plus
``cache_read_input_tokens``, each counted only when present: together they are
the whole prompt. The output is the last ``output_tokens`` seen, since the
counts in ``message_delta`` are cumulative and are never summed. Any field a
later event repeats replaces the earlier value; a field sent as null counts as
not sent. A stream with no ``input_tokens`` or ``output_tokens``, or with a
count that is not a whole number of zero or more, yields no :class:`Usage`:
the call is not reported.

The output count is final only once a ``message_delta`` has given
``output_tokens``: ``message_start`` carries an opening count (often 1). Usage
seen before that, sent ahead of an error or a ``message_stop`` with no
``message_delta``, is marked ``final=False``, and Krell counts that call as
not reported.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import Any

from krellbot.ai.http import (
    BadStream,
    HttpTransport,
    StreamFailure,
    error_from_exception,
    iter_sse_data,
    parse_json_object,
    parse_tool_arguments,
)
from krellbot.ai.types import (
    ChatMessage,
    Done,
    ProviderError,
    StreamEvent,
    TextDelta,
    ToolCall,
    ToolCallDone,
    ToolChoice,
    ToolDef,
    Usage,
)

_TIMEOUT = 120.0
_VERSION = "2023-06-01"
# Usage fields that make up the input (the whole prompt) and the output.
_INPUT_FIELDS = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
_USAGE_FIELDS = (*_INPUT_FIELDS, "output_tokens")
_ERROR_CODES = {
    "authentication_error": "provider_auth_failed",
    "permission_error": "provider_auth_failed",
    "rate_limit_error": "provider_rate_limited",
    "overloaded_error": "provider_unavailable",
    "api_error": "provider_unavailable",
}


def _wire_messages(messages: Sequence[ChatMessage]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for m in messages:
        if m.role == "tool":
            block = {"type": "tool_result", "tool_use_id": m.tool_call_id or "", "content": m.content}
            last = out[-1] if out else None
            # Parallel tool results must share one user message.
            if last and last["role"] == "user" and isinstance(last["content"], list) and last.get("_results"):
                last["content"].append(block)
            else:
                out.append({"role": "user", "content": [block], "_results": True})
        elif m.role == "assistant" and m.tool_calls:
            blocks: list[dict[str, Any]] = []
            if m.content:
                blocks.append({"type": "text", "text": m.content})
            blocks += [{"type": "tool_use", "id": c.id, "name": c.name, "input": c.arguments} for c in m.tool_calls]
            out.append({"role": "assistant", "content": blocks})
        else:
            out.append({"role": m.role, "content": m.content})
    for msg in out:
        msg.pop("_results", None)
    return out


class AnthropicMessagesAdapter:
    """Messages API over SSE. ``base_url`` is the host (``https://api.anthropic.com``)."""

    def __init__(self, base_url: str, credential: str | None, transport: HttpTransport) -> None:
        root = base_url.rstrip("/").removesuffix("/v1")
        self._url = root + "/v1/messages"
        self._credential = credential
        self._transport = transport

    def stream(
        self,
        *,
        model: str,
        system: str,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolDef],
        max_tokens: int,
        tool_choice: ToolChoice = "auto",
    ) -> Iterator[StreamEvent]:
        usage_box: list[Usage | None] = [None]
        try:
            yield from self._stream(model, system, messages, tools, max_tokens, tool_choice, usage_box)
        except Exception as exc:  # noqa: BLE001 — adapters never raise; coerced to ProviderError
            # Tokens already spent still count toward budgets: Usage precedes the error.
            if usage_box[0] is not None:
                yield usage_box[0]
            yield error_from_exception(exc)

    def _stream(
        self,
        model: str,
        system: str,
        messages: Sequence[ChatMessage],
        tools: Sequence[ToolDef],
        max_tokens: int,
        tool_choice: ToolChoice,
        usage_box: list[Usage | None],
    ) -> Iterator[StreamEvent]:
        body: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "messages": _wire_messages(messages),
            "stream": True,
        }
        if system:
            body["system"] = system
        if tools:
            body["tools"] = [
                {"name": t.name, "description": t.description, "input_schema": t.input_schema} for t in tools
            ]
            if tool_choice == "none":
                # The tools stay defined (a history with tool_use blocks needs them); the model may not call one.
                body["tool_choice"] = {"type": "none"}
        headers = {"accept": "text/event-stream", "anthropic-version": _VERSION}
        if self._credential:
            headers["x-api-key"] = self._credential

        # The latest value of each usage field; None marks one that was sent but unreadable.
        counts: dict[str, int | None] = {}
        # Whether a message_delta has given the final output count.
        final = False
        stop_reason: str | None = None
        blocks: dict[int, dict[str, Any]] = {}
        finished = False
        completed: list[ToolCall] = []
        for payload in iter_sse_data(self._transport.post_stream(self._url, body, headers, _TIMEOUT)):
            event = parse_json_object(payload, "stream event")
            kind = event.get("type")
            if kind == "error":
                err = event.get("error")
                etype = err.get("type") if isinstance(err, dict) else None
                raise StreamFailure(
                    ProviderError(_ERROR_CODES.get(etype, "provider_bad_response"), "The provider reported an error.")  # type: ignore[arg-type]
                )
            if kind == "message_start":
                message = event.get("message")
                usage = message.get("usage") if isinstance(message, dict) else None
                usage_box[0] = _merge_usage(counts, usage, final=final)
            elif kind == "content_block_start":
                block = event.get("content_block")
                if not isinstance(block, dict) or not isinstance(event.get("index"), int):
                    raise BadStream("malformed content block")
                if block.get("type") == "tool_use":
                    initial = block.get("input")
                    if initial is not None and not isinstance(initial, dict):
                        raise BadStream("tool_use input is not an object")
                    blocks[event["index"]] = {
                        "id": block.get("id") if isinstance(block.get("id"), str) else "",
                        "name": block.get("name") if isinstance(block.get("name"), str) else "",
                        "json": "",
                        "initial": initial or {},
                    }
                elif block.get("type") == "text" and isinstance(block.get("text"), str) and block["text"]:
                    yield TextDelta(block["text"])
            elif kind == "content_block_delta":
                delta = event.get("delta")
                if not isinstance(delta, dict):
                    raise BadStream("malformed delta")
                if delta.get("type") == "text_delta" and isinstance(delta.get("text"), str):
                    if delta["text"]:
                        yield TextDelta(delta["text"])
                elif delta.get("type") == "input_json_delta":
                    slot = blocks.get(event.get("index"))  # type: ignore[arg-type]
                    if slot is None or not isinstance(delta.get("partial_json"), str):
                        raise BadStream("input_json_delta without a tool_use block")
                    slot["json"] += delta["partial_json"]
            elif kind == "content_block_stop":
                slot = blocks.pop(event.get("index"), None)  # type: ignore[arg-type]
                if slot is not None:
                    if not slot["id"] or not slot["name"]:
                        raise BadStream("tool_use missing id or name")
                    if slot["json"].strip():
                        arguments = parse_tool_arguments(slot["json"])
                    else:
                        arguments = slot["initial"]
                    completed.append(ToolCall(slot["id"], slot["name"], arguments))
            elif kind == "message_delta":
                delta = event.get("delta") or {}
                if isinstance(delta, dict) and delta.get("stop_reason"):
                    stop_reason = str(delta["stop_reason"])
                usage = event.get("usage")
                final = final or (isinstance(usage, dict) and _count(usage.get("output_tokens")) is not None)
                usage_box[0] = _merge_usage(counts, usage, final=final)
            elif kind == "message_stop":
                finished = True
                break
            # ping and unknown event types are ignored.

        if blocks:
            raise BadStream("stream ended inside a tool call")
        if not finished:
            raise BadStream("stream ended before message_stop")
        # Tool calls are released only once the whole message is known to be well formed.
        for call in completed:
            yield ToolCallDone(call)
        if usage_box[0] is not None:
            yield usage_box[0]
        yield Done(stop_reason or "end_turn")


def _merge_usage(counts: dict[str, int | None], usage: Any, *, final: bool) -> Usage | None:
    """Fold one event's usage into ``counts`` (a later value replaces an earlier one); the call's usage so far.

    A field sent as null is taken as not sent. None unless the input and
    output counts are both known and every count that was sent is readable.
    ``final`` says whether a ``message_delta`` has given the output count yet.
    """
    if isinstance(usage, dict):
        for field in _USAGE_FIELDS:
            if usage.get(field) is not None:
                counts[field] = _count(usage[field])
    known = {field: value for field, value in counts.items() if value is not None}
    if len(known) < len(counts) or "input_tokens" not in known or "output_tokens" not in known:
        return None
    return Usage(sum(known.get(field, 0) for field in _INPUT_FIELDS), known["output_tokens"], final=final)


def _count(value: Any) -> int | None:
    """A token count the provider reported: a whole number of zero or more, else None (unreadable)."""
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None
