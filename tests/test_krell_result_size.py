"""What a model reads of a tool result is bounded; what the person sees is not (M39.22).

A backtest result carries one decision-trace row per bar, about 600 bytes
each, so in J9 three 300-bar backtests made every later request outgrow a
128,000-token window. The model now reads a bounded view of every result:

- ``backtest`` and ``compare`` (each row) keep their metrics, trade counts,
  labels, ids and cost assumptions, and leave out the per-bar trace;
  ``trace_omitted`` says how many bars it had;
- a ``draft`` or ``validate`` result over 32 KiB leaves out the pack the
  model wrote (``pack_omitted``), keeping its revision id and verdict;
- any other result over 32 KiB keeps its shape, with ``truncated`` set: its
  lists are shortened, then what fits is kept down to one level and each
  path left out is named in ``omitted``; ids, labels and a draft's verdict
  are never left out;
- a result that already fits, such as every read tool's, is sent byte for
  byte as before.

Krell's first send, every later re-send of her history and every MCP client
read the same view. The stored conversation and the ``tool_result`` event
keep the whole result for the person's cards.

Fakes only: a scripted ``FakeAiTransport`` model, the fake keyring and an
isolated home. Every candle is synthetic and every number is a backtest
fixture, never market performance.
"""

from __future__ import annotations

import json
import math
import re
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot.agent import estimate as agent_estimate
from krellbot.agent import krell_loop, tools_read
from krellbot.agent.actors import KRELL, Actor
from krellbot.agent.core import LABEL_NOT_ADVICE, LABEL_PAPER, LABEL_SIMULATED, AgentToolCore
from krellbot.agent.tools_read import MAX_RESULT_BYTES, register_read_tools
from krellbot.agent.tools_research import register_research_tools
from krellbot.application.strategy import StrategyDraftService
from krellbot.mcp import McpTools
from tests.test_agent_read_tools import NOW, _journal, _row
from tests.test_krell_loop_api import Client, ScriptedModel, _connect, _of, reply_text, reply_tools
from tests.test_mcp_stdio_server import _payload, _with_client

pytestmark = pytest.mark.usefixtures("fresh_keyring")

BARS = 1500
HOUR_MS = 3_600_000
START_MS = 1_767_571_200_000
DATASET = "cache/kraken__XXBTZUSD__1h.csv"
CURSOR = Actor.mcp("cursor")
_WRAPPED = re.compile(r'<tool_result tool="([a-z0-9_]+)">(.*?)</tool_result>', re.DOTALL)


# ---- synthetic inputs ---------------------------------------------------------


def _dataset(home: Path, bars: int = BARS) -> str:
    """``bars`` synthetic hourly candles priced by two fixed sine waves, so the strategy trades."""
    lines = ["ts_ms,open,high,low,close,volume"]
    previous = 50_000.0
    for index in range(bars):
        close = 50_000 + 1_500 * math.sin(index / 9) + 700 * math.sin(index / 3.7)
        high, low = max(previous, close) + 50, min(previous, close) - 50
        lines.append(f"{START_MS + index * HOUR_MS},{previous:.1f},{high:.1f},{low:.1f},{close:.1f},10")
        previous = close
    path = home / DATASET
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return DATASET


def _revision(home: Path, *, fast: int = 9, slow: int = 21) -> str:
    pack = {
        "schema_version": 1,
        "id": f"synthetic-cross-{fast}-{slow}",
        "version": "1.0.0",
        "label": f"Synthetic cross {fast}/{slow}",
        "author": "krellbot result size tests",
        "timeframe": "1h",
        "indicators": {
            "fast": {"fn": "ema", "src": "close", "len": fast},
            "slow": {"fn": "sma", "src": "close", "len": slow},
        },
        "entry": ["fast", "crosses_above", "slow"],
        "exit": ["fast", "crosses_below", "slow"],
        "risk": {"max_account_pct": 2, "stop": {"type": "pct", "pct": 4}},
        "markets": [{"venue": "kraken", "pair": "BTCUSD"}],
    }
    return StrategyDraftService(home).create(pack)["revision_id"]


def _backtest_params(home: Path) -> dict:
    return {"revision_id": _revision(home), "venue": "kraken", "dataset_csv": _dataset(home)}


# ---- reading what was sent ------------------------------------------------------


def _size(value: object) -> int:
    return len(json.dumps(value, separators=(",", ":")).encode("utf-8"))


def _keys(value: object) -> set[str]:
    """Every key, at any depth."""
    if isinstance(value, dict):
        return set(value) | {key for item in value.values() for key in _keys(item)}
    if isinstance(value, list):
        return {key for item in value for key in _keys(item)}
    return set()


def _wrapped(body: dict, tool: str) -> list[str]:
    """Every ``<tool_result tool="tool">`` the request carried, in tool answers and engine notes alike."""
    return [
        match.group(0)
        for message in body["messages"]
        if isinstance(message.get("content"), str)
        for match in _WRAPPED.finditer(message["content"])
        if match.group(1) == tool
    ]


def _data(wrapped: str) -> dict:
    match = _WRAPPED.fullmatch(wrapped)
    assert match is not None
    return json.loads(match.group(2))


def _without_trace(result: dict) -> dict:
    """The person's result as the model should read it: the same, less the trace, plus its marker."""
    expected = json.loads(json.dumps(result))
    trace = expected["detail"].pop("trace")
    expected["detail"]["trace_omitted"] = {"bars": len(trace)}
    return expected


def _backtest_turn(home: Path) -> tuple[Client, ScriptedModel, list[dict]]:
    """One turn: Krell backtests 1,500 bars (light, so it runs without a card), then answers."""
    _connect(home)
    params = _backtest_params(home)
    model = ScriptedModel([reply_tools(("backtest", params)), reply_text("Simulated, not market performance.")])
    client = Client(home, model)
    events = client.stream("/api/v1/krell/messages", {"text": "Backtest the cross on the cached hours."})
    assert model.calls == 2
    return client, model, events


# ---- backtest and compare ---------------------------------------------------------


def test_a_1500_bar_backtest_reaches_the_model_within_32_kib_with_its_metrics_labels_and_ids_and_no_trace(home):
    _client, model, events = _backtest_turn(home)
    [shown] = _of(events, "tool_result")
    full = shown["result"]
    assert full["ok"] is True, full
    # The bound matters: the person's result is many times the cap.
    assert _size(full) > 8 * MAX_RESULT_BYTES

    [sent] = _wrapped(model.bodies[1], "backtest")
    view = _data(sent)
    assert len(sent.encode("utf-8")) <= MAX_RESULT_BYTES
    assert view == krell_loop.model_view(full)
    assert "trace" not in _keys(view)
    assert view["detail"]["trace_omitted"] == {"bars": BARS}
    # Everything else is the person's result, key for key: metrics, trade counts, labels exactly as given,
    # the run ids (run_id, receipt digest, pack and dataset sha256) and the cost assumptions.
    assert view == _without_trace(full)
    receipt = view["legacy_receipt"]
    assert receipt["metrics"]["trade_count"] == view["detail"]["trade_count"] > 0
    assert view["labels"] == [LABEL_SIMULATED]
    assert set(view["run"]) == {"run_id", "receipt_canonical_sha256", "pack_sha256", "data_manifest_sha256"}
    assert {"fee_bps", "slippage_bps", "slippage_mult"} <= set(receipt)


def test_the_stored_conversation_and_the_tool_result_event_keep_the_whole_trace(home):
    client, _model, events = _backtest_turn(home)
    [shown] = _of(events, "tool_result")
    assert len(shown["result"]["detail"]["trace"]) == BARS

    stored = [m for m in client.json("GET", "/api/v1/krell/conversation")["messages"] if m["role"] == "tool"]
    assert [m["payload"]["name"] for m in stored] == ["backtest"]
    assert stored[0]["payload"]["result"] == shown["result"]


def test_every_later_request_resends_the_bounded_view_never_the_trace(home):
    client, model, events = _backtest_turn(home)
    [shown] = _of(events, "tool_result")
    model.then(reply_text("Anything else to test?"))
    client.stream("/api/v1/krell/messages", {"text": "Thanks."})
    assert model.calls == 3

    first, again = _wrapped(model.bodies[1], "backtest"), _wrapped(model.bodies[2], "backtest")
    assert again == first == [krell_loop.wrap_tool_result("backtest", shown["result"])]
    for body in model.bodies:
        for message in body["messages"]:
            assert '"trace":' not in str(message.get("content")), message["role"]
    # The whole second request, history included, is a small fraction of one unbounded result.
    assert _size(model.bodies[2]["messages"]) < 2 * MAX_RESULT_BYTES


def test_a_confirmed_backtest_reaches_the_model_bounded_in_the_engines_note(home, monkeypatch):
    # A lower heavy threshold makes this backtest wait for the person's Confirm.
    monkeypatch.setattr(agent_estimate, "HEAVY_BAR_PACKS", 100)
    _connect(home)
    params = _backtest_params(home)
    model = ScriptedModel([reply_tools(("backtest", params))])
    client = Client(home, model)
    [card] = _of(client.stream("/api/v1/krell/messages", {"text": "Backtest it."}), "confirm_request")

    model.then(reply_text("It ran once, exactly as shown."), reply_text("Anything else?"))
    events = client.stream("/api/v1/krell/confirm", {"ticket_id": card["confirm"]["ticket_id"], "decision": "confirm"})
    [shown] = _of(events, "tool_result")
    assert shown["result"]["ok"] is True and len(shown["result"]["detail"]["trace"]) == BARS
    client.stream("/api/v1/krell/messages", {"text": "Thanks."})

    assert model.calls == 3
    for body in model.bodies[1:]:
        notes = [m["content"] for m in body["messages"] if m["role"] == "user" and "pressed Confirm" in m["content"]]
        assert len(notes) == 1
        [sent] = _WRAPPED.findall(notes[0])
        assert sent[0] == "backtest"
        assert json.loads(sent[1]) == _without_trace(shown["result"])


def test_compare_bounds_each_row_by_the_same_rule(home):
    dataset = _dataset(home, bars=300)
    ids = [_revision(home), _revision(home, fast=5, slow=30)]
    core = AgentToolCore(home, clock=lambda: NOW)
    register_research_tools(core)
    full = core.call(CURSOR, "compare", {"revision_ids": ids, "venue": "kraken", "dataset_csv": dataset})
    assert full["ok"] is True, full

    # Compare rows carry metrics and run ids, never a trace, so they reach the model whole.
    view = tools_read.bounded_result(full)
    assert view == full
    assert [row["revision_id"] for row in view["rows"]] == ids
    assert all(row["metrics"]["trade_count"] > 0 and row["run"]["run_id"] for row in view["rows"])
    # A row that carried a per-bar trace would lose it the way a backtest does, and keep the rest.
    trace = [{"bar_ts": START_MS + n * HOUR_MS} for n in range(3)]
    traced = {**full, "rows": [{**row, "detail": {"bar_count": 3, "trace": trace}} for row in full["rows"]]}
    rows = tools_read.bounded_result(traced)["rows"]
    assert [row["detail"] for row in rows] == [{"bar_count": 3, "trace_omitted": {"bars": 3}}] * 2
    assert [row["metrics"] for row in rows] == [row["metrics"] for row in full["rows"]]
    assert traced["rows"][0]["detail"]["trace"] == trace  # the person's copy is untouched


# ---- MCP clients ----------------------------------------------------------------


def test_mcp_clients_get_the_same_bounded_view(home):
    params = _backtest_params(home)
    full = AgentToolCore(home, clock=lambda: NOW).call(CURSOR, "backtest", params)
    assert len(full["detail"]["trace"]) == BARS

    direct = McpTools(home, clock=lambda: NOW, actor=CURSOR).call("backtest", **params)
    assert direct == _without_trace(full) == tools_read.bounded_result(full)
    assert _size(direct) <= MAX_RESULT_BYTES

    async def body(client):
        return await client.call_tool("backtest", params)

    served = _payload(_with_client(home, body, client_name="cursor"))
    assert served == direct


# ---- every other result -------------------------------------------------------------


def _result(tool: str, **body: object) -> dict:
    """A result in the core's shape, with the ``actor`` and ``labels`` the core adds."""
    return {"schema_version": "1", "ok": True, "effect": "unchanged", "tool": tool, **body, "actor": KRELL.label}


def test_any_other_result_over_32_kib_keeps_its_shape_and_says_it_was_truncated():
    rows = [{"n": n, "pad": "y" * 200} for n in range(400)]
    result = _result("read", drafts=rows, count=400, labels=[LABEL_NOT_ADVICE])
    assert _size(result) > 2 * MAX_RESULT_BYTES

    view = krell_loop.model_view(result)
    assert _size(view) <= MAX_RESULT_BYTES
    assert view["truncated"] is True
    kept = view["drafts"]
    assert 0 < len(kept) < len(rows) and kept == rows[: len(kept)]
    # Every other key is as given, the labels included; only the list is shorter.
    assert {k: v for k, v in view.items() if k not in ("drafts", "truncated")} == {
        k: v for k, v in result.items() if k != "drafts"
    }
    assert result["drafts"] == rows and "truncated" not in result  # the person's copy is untouched
    assert tools_read.bounded_result(result) == view


def _big_pack(indicators: int = 1000) -> dict:
    """A valid pack of about 65 KB: an EMA/SMA cross whose entry also needs 1,000 other EMAs above zero."""
    named = {f"i{n}": {"fn": "ema", "src": "close", "len": 5 + n % 100} for n in range(indicators)}
    return {
        "schema_version": 1,
        "id": "big-pack",
        "version": "1.0.0",
        "label": "Big pack",
        "author": "krellbot result size tests",
        "timeframe": "1h",
        "indicators": {
            **named,
            "fast": {"fn": "ema", "src": "close", "len": 9},
            "slow": {"fn": "sma", "src": "close", "len": 21},
        },
        "entry": {"all": [["fast", "crosses_above", "slow"], *[[name, ">", 0] for name in named]]},
        "exit": ["fast", "crosses_below", "slow"],
        "risk": {"max_account_pct": 2, "stop": {"type": "pct", "pct": 4}},
        "markets": [{"venue": "kraken", "pair": "BTCUSD"}],
    }


def _invalid_big_pack() -> dict:
    """The review's probe: 1,000 unused EMAs, many of them too long, so validation lists thousands of errors."""
    named = {f"i{n}": {"fn": "ema", "src": "close", "len": 5 + n} for n in range(1000)}
    return {
        **_big_pack(indicators=0),
        "label": "L" * 40,
        "indicators": {
            **named,
            "fast": {"fn": "ema", "src": "close", "len": 9},
            "slow": {"fn": "sma", "src": "close", "len": 21},
        },
        "entry": ["fast", "crosses_above", "slow"],
    }


def _krell_draft(home: Path, pack: dict) -> tuple[dict, dict]:
    full = AgentToolCore(home, clock=lambda: NOW).call(KRELL, "draft", {"pack": pack})
    return full, krell_loop.model_view(full)


def _mcp_draft(home: Path, pack: dict) -> tuple[dict, dict]:
    """The core's result in one home, and what an MCP client gets for the same first call in a twin home."""
    full = AgentToolCore(home / "core", clock=lambda: NOW).call(CURSOR, "draft", {"pack": pack})
    return full, McpTools(home / "mcp", clock=lambda: NOW, actor=CURSOR).call("draft", pack=pack)


@pytest.mark.parametrize("front_door", [_krell_draft, _mcp_draft], ids=["krell", "mcp"])
def test_a_draft_over_32_kib_reaches_the_model_with_its_revision_id_state_runnable_and_errors(home, front_door):
    full, view = front_door(home, _big_pack())
    assert full["ok"] is True, full
    summary = full["result"]
    assert (summary["state"], summary["runnable"], summary["errors"]) == ("validated", True, [])
    assert _size(full) > MAX_RESULT_BYTES

    assert _size(view) <= MAX_RESULT_BYTES
    told = view["result"]
    for key in ("revision_id", "state", "runnable", "errors", "strategy_id"):
        assert told[key] == summary[key], key
    for key in ("ok", "effect", "labels"):
        assert view[key] == full[key], key
    # Only the pack the model wrote is not echoed back; the rest is the person's result, key for key.
    assert "pack" not in told and told["pack_omitted"] == {"bytes": _size(summary["pack"])}
    rest = {key: value for key, value in summary.items() if key != "pack"}
    assert view == {**full, "result": {**rest, "pack_omitted": {"bytes": _size(summary["pack"])}}}
    assert full["result"]["pack"]["indicators"]["i999"]  # the person's copy keeps the pack


@pytest.mark.parametrize("front_door", [_krell_draft, _mcp_draft], ids=["krell", "mcp"])
def test_a_draft_with_thousands_of_errors_keeps_its_ids_and_verdict_and_shortens_the_errors(home, front_door):
    full, view = front_door(home, _invalid_big_pack())
    assert full["ok"] is True, full
    summary = full["result"]
    assert summary["runnable"] is False and _size(summary["errors"]) > MAX_RESULT_BYTES
    assert _size(full) > 8 * MAX_RESULT_BYTES

    assert _size(view) <= MAX_RESULT_BYTES
    told = view["result"]
    for key in ("revision_id", "state", "runnable", "strategy_id"):
        assert told[key] == summary[key], key
    assert "pack" not in told and told["pack_omitted"] == {"bytes": _size(summary["pack"])}
    kept = told["errors"]
    assert 0 < len(kept) < len(summary["errors"]) and kept == summary["errors"][: len(kept)]
    assert view["truncated"] is True and f"result.errors[{len(kept)}:]" in view["omitted"]


def test_a_draft_that_fits_reaches_the_model_with_its_pack(home):
    full, view = _krell_draft(home, _big_pack(indicators=2))
    assert full["ok"] is True, full
    assert view == full and view["result"]["pack"]["label"] == "Big pack"


def test_an_over_cap_result_keeps_what_fits_one_level_down_and_names_each_path_it_left_out():
    result = _result(
        "probe",
        effect="changed",
        result={"text": "z" * 40_000, "note": "short", "revision_id": "rev-1", "state": "validated", "runnable": True},
        extra="q" * 40_000,
        labels=[LABEL_NOT_ADVICE],
    )
    view = krell_loop.model_view(result)
    assert view == {
        "schema_version": "1",
        "ok": True,
        "effect": "changed",
        "tool": "probe",
        "result": {"note": "short", "revision_id": "rev-1", "state": "validated", "runnable": True},
        "actor": KRELL.label,
        "labels": [LABEL_NOT_ADVICE],
        "truncated": True,
        "omitted": ["extra", "result.text"],
    }
    assert len(krell_loop.wrap_tool_result("probe", result).encode("utf-8")) <= MAX_RESULT_BYTES


def test_ids_and_errors_are_never_left_out_and_a_long_errors_list_is_shortened_not_dropped():
    errors = [f"error {n}: " + "e" * 100 for n in range(1000)]
    run = {"run_id": "r" * 64, "pack_sha256": "p" * 64}
    result = _result(
        "probe",
        ok=False,
        effect="refused",
        code="probe_refused",
        result={"revision_id": "rev-2", "state": "draft", "runnable": False, "errors": errors, "text": "z" * 20_000},
        run=run,
        labels=[LABEL_NOT_ADVICE],
    )
    view = krell_loop.model_view(result)
    assert _size(view) <= MAX_RESULT_BYTES
    assert (view["ok"], view["effect"], view["code"], view["run"], view["labels"]) == (
        False,
        "refused",
        "probe_refused",
        run,
        [LABEL_NOT_ADVICE],
    )
    told = view["result"]
    assert (told["revision_id"], told["state"], told["runnable"]) == ("rev-2", "draft", False)
    kept = told["errors"]
    assert 0 < len(kept) < len(errors) and kept == errors[: len(kept)]
    assert view["truncated"] is True
    assert view["omitted"] == [f"result.errors[{len(kept)}:]", "result.text"]


def test_a_result_with_decimals_is_bounded_for_krell_and_left_for_the_mcp_server_to_refuse():
    rows = [{"n": n, "qty": Decimal("0.125")} for n in range(2000)]
    result = _result("positions", positions=rows, labels=[LABEL_PAPER])
    assert len(json.dumps(result, default=str)) > MAX_RESULT_BYTES

    view = krell_loop.model_view(result)
    assert _size(view) <= MAX_RESULT_BYTES and view["truncated"] is True
    kept = view["positions"]
    assert 0 < len(kept) < len(rows) and kept == [{"n": n, "qty": "0.125"} for n in range(len(kept))]
    # Not plain JSON: an MCP front door passes it on whole, and the stdio server refuses it loudly.
    assert tools_read.bounded_result(result)["positions"] == rows


def test_a_read_tool_result_that_already_fits_reaches_the_model_byte_for_byte(home):
    _journal(home, [_row(NOW - 1000 + i, n=i, blob="x" * 4000) for i in range(50)])
    core = AgentToolCore(home, clock=lambda: NOW)
    register_read_tools(core)
    result = core.call(KRELL, "journal_recent", {"tail": 50})
    assert result["ok"] is True and result["truncated"] is True  # the read tool's own cap trimmed it
    assert 3 * MAX_RESULT_BYTES // 4 < _size(result) <= MAX_RESULT_BYTES

    assert tools_read.bounded_result(result) == result
    data = json.dumps(result, sort_keys=True, separators=(",", ":"))
    data = data.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
    assert (
        krell_loop.wrap_tool_result("journal_recent", result)
        == f'<tool_result tool="journal_recent">{data}</tool_result>'
    )
