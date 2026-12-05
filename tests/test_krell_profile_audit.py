"""Krell's ``set_profile`` calls are journaled like every other tool call, without the person's answers.

Operations → Agent activity lists every tool call by Krell or an MCP client.
Krell's own ``set_profile`` is answered by the loop, not the core, so the loop
writes its ``agent_action`` record through the same ``append_agent_record``
path, with the same actor, outcome and code shape: ``ok``, ``refused`` (an
invalid call) or ``error`` (the store could not save it). The record keeps
the names of the answers the call set and its mode, never the answers: they
are the person's own words about their money and goals. The names go
through ``audit_params`` like any list param.

``highlight`` and ``suggest_replies`` only change the screen, so a call
that runs, or has bad arguments, leaves no record. A call the loop's guards
refuse (a repeat here) is still listed, as before.

Fakes only: ``FakeKeyring`` and a scripted ``FakeAiTransport`` model (no
socket).
"""

from __future__ import annotations

import io
import json
import tarfile
import time
from pathlib import Path

import pytest

from krellbot.agent import krell_loop
from krellbot.agent.audit import audit_params
from krellbot.agent.confirm import ConfirmLedger
from krellbot.agent.conversation_store import ConversationStore
from krellbot.ai.connections import ConnectionStore
from krellbot.storage.database import StoreError
from tests.test_krell_loop_api import (
    Client,
    ScriptedModel,
    _agent_rows,
    _connect,
    _journal_text,
    _of,
    reply_text,
    reply_tools,
)
from tests.test_krell_suggested_replies import reply_with

pytestmark = pytest.mark.usefixtures("fresh_keyring")

# Distinctive answers: if either string shows up anywhere, an answer leaked.
# Each holds letters that are not hex digits, so none can turn up by chance
# inside a sha256 in the home export's manifest.
BUDGET = "7777-usd-zq"
GOALS = "retire-on-a-yacht-zq"
RISK = "all-in-zq-tolerance"
ANSWERS = (BUDGET, GOALS, RISK)

PROFILE = "set_profile"
CODE_INVALID = krell_loop.CODE_PROFILE_INVALID
CODE_REPEAT = krell_loop.CODE_REPEAT_REFUSED


def _rows(home: Path) -> list[tuple[str, str, str, str]]:
    return [(r["actor"], r["tool"], r["outcome"], r["code"]) for r in _agent_rows(home)]


def _recorded(fields: list[str], mode: str | None = None) -> dict:
    """The params a set_profile record keeps: the names, stored as audit_params stores any list, and the mode."""
    params: dict = {"fields": fields}
    if mode is not None:
        params["mode"] = mode
    return audit_params(params)


# ---- one record per call ----------------------------------------------------------------


def test_each_set_profile_call_writes_one_agent_action_record_with_the_field_names_and_mode(home):
    _connect(home)
    model = ScriptedModel(
        [
            reply_tools((PROFILE, {"mode": "standard", "budget": BUDGET})),
            reply_tools((PROFILE, {"risk_tolerance": RISK, "goals": GOALS})),
            reply_text("Noted. Not financial advice."),
        ]
    )
    client = Client(home, model)

    events = client.stream("/api/v1/krell/messages", {"text": "I have about 7777 to play with."})

    assert [e["result"]["ok"] for e in _of(events, "tool_result")] == [True, True]
    profile = client.json("GET", "/api/v1/krell/conversation")["profile"]
    assert profile == {"mode": "standard", "answers": {"budget": BUDGET, "goals": GOALS, "risk_tolerance": RISK}}
    # One record per call, in the core's shape: actor krell, outcome ok, code ok.
    assert _rows(home) == [("krell", PROFILE, "ok", "ok"), ("krell", PROFILE, "ok", "ok")]
    first, second = _agent_rows(home)
    # The names the call set (in the tool's own order, whatever order Krell sent them) and the mode.
    assert first["params"] == _recorded(["budget"], "standard")
    assert second["params"] == _recorded(["goals", "risk_tolerance"])
    assert json.loads(second["params"]["fields"]) == ["goals", "risk_tolerance"]
    assert first["confirm_ticket"] is None and first["tokens"] is None


def test_a_refused_set_profile_is_journaled_as_a_refusal_without_its_values(home):
    _connect(home)
    model = ScriptedModel(
        [
            # An unknown name, an unknown mode and an answer too long: each is refused and journaled.
            reply_tools(
                (PROFILE, {"budget": BUDGET, "loss_limit": GOALS}),
                (PROFILE, {"mode": "yacht-mode-zq", "goals": GOALS}),
                (PROFILE, {"risk_tolerance": RISK * 20}),
            ),
            # The same refused call again: the loop's repeat guard refuses it, with no params, as before.
            reply_tools((PROFILE, {"budget": BUDGET, "loss_limit": GOALS})),
            reply_text("Let me ask that again."),
        ]
    )
    client = Client(home, model)

    events = client.stream("/api/v1/krell/messages", {"text": "Remember all of it."})

    codes = [e["result"]["code"] for e in _of(events, "tool_result")]
    assert codes == [CODE_INVALID, CODE_INVALID, CODE_INVALID, CODE_REPEAT]
    assert client.json("GET", "/api/v1/krell/conversation")["profile"] == {"mode": None, "answers": {}}
    assert _rows(home) == [
        ("krell", PROFILE, "refused", CODE_INVALID),
        ("krell", PROFILE, "refused", CODE_INVALID),
        ("krell", PROFILE, "refused", CODE_INVALID),
        ("krell", PROFILE, "refused", CODE_REPEAT),
    ]
    # Only known names are kept, and a mode only when it is one: a made-up name or mode carries no text.
    assert [r["params"] for r in _agent_rows(home)] == [
        _recorded(["budget"]),
        _recorded(["goals"]),
        _recorded(["risk_tolerance"]),
        {},
    ]
    journal = _journal_text(home)
    for text in (*ANSWERS, "loss_limit", "yacht-mode-zq"):
        assert text not in journal


def test_a_set_profile_the_store_cannot_save_is_journaled_as_an_error(home):
    class ProfileStoreDown(ConversationStore):
        def set_profile(self, **_kwargs: object) -> None:
            raise StoreError("profile write failed")

    _connect(home)
    model = ScriptedModel([reply_tools((PROFILE, {"budget": BUDGET}))])
    ledger = ConfirmLedger(clock=time.time)
    loop = krell_loop.KrellLoop(
        home,
        core=krell_loop.build_krell_core(home, clock=time.time, ledger=ledger),
        store=ProfileStoreDown(home),
        connections=ConnectionStore(home, allow_injected_fake_backend=True),
        clock=time.time,
        ledger=ledger,
        transport=model,
    )

    events = list(loop.send("Remember my budget."))

    # The stream still ends with the store error, as before; the call is journaled first.
    assert [e["code"] for e in _of(events, "error")] == [krell_loop.CODE_STORE_UNAVAILABLE]
    assert _rows(home) == [("krell", PROFILE, "error", krell_loop.CODE_STORE_UNAVAILABLE)]
    assert _agent_rows(home)[0]["params"] == _recorded(["budget"])
    assert BUDGET not in _journal_text(home)


# ---- the answers stay out of the journal, Agent activity and the export ---------------------


def test_no_profile_answer_reaches_the_journal_the_agent_activity_api_or_the_home_export(home):
    _connect(home)
    model = ScriptedModel(
        [
            reply_tools((PROFILE, {"budget": BUDGET, "goals": GOALS, "risk_tolerance": RISK})),
            reply_tools((PROFILE, {"budget": BUDGET, "notes": GOALS})),
            reply_text("Got it."),
        ]
    )
    client = Client(home, model)

    client.stream("/api/v1/krell/messages", {"text": "Budget 7777, and I want to retire on a yacht."})

    # The answers were saved, so the checks below are not vacuous.
    answers = client.json("GET", "/api/v1/krell/conversation")["profile"]["answers"]
    assert answers == {"budget": BUDGET, "goals": GOALS, "risk_tolerance": RISK}

    # The journal file.
    journal = _journal_text(home)
    assert journal.count('"tool":"set_profile"') == 2
    for text in ANSWERS:
        assert text not in journal

    # The Agent activity API response.
    status, _headers, raw = client.call("GET", "/api/v1/agents/activity")
    assert status == 200
    rows = json.loads(raw)["rows"]
    assert [(r["tool"], r["outcome"], r["code"]) for r in rows] == [
        (PROFILE, "refused", CODE_INVALID),
        (PROFILE, "ok", "ok"),
    ]
    for text in ANSWERS:
        assert text.encode() not in raw

    # The home export: every member but krell.sqlite, the journal and the manifest included.
    status, _headers, archive = client.call("POST", "/api/v1/home/export", {})
    assert status == 200
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tar:
        members = {m.name: tar.extractfile(m).read() for m in tar.getmembers() if m.isfile()}
    assert "manifest.json" in members and "files/krell.sqlite" in members
    [journal_member] = [name for name in members if name.startswith("files/journal/")]
    assert b'"tool":"set_profile"' in members[journal_member]
    # krell.sqlite is the person's own backup of their conversation with Krell, profile included, so it
    # holds their words by design. Nothing else in the export may.
    for name, data in members.items():
        if name == "files/krell.sqlite":
            continue
        for text in ANSWERS:
            assert text.encode() not in data, name


# ---- screen-only tools ------------------------------------------------------------------------


def test_a_highlight_or_suggest_replies_that_runs_or_has_bad_arguments_leaves_no_record(home):
    _connect(home)
    model = ScriptedModel(
        [
            reply_tools(("highlight", {"test_id": "nav-strategies"}), ("highlight", {"test_id": "Nav Bar<script>"})),
            # Replies that are not a list are cleaned away; the call is still answered, and runs nothing.
            reply_with("", ("suggest_replies", {"replies": "not a list"}), ("highlight", {"test_id": "nav-run"})),
            reply_with("Here it is.", ("suggest_replies", {"replies": ["Show me Run"]})),
        ]
    )
    client = Client(home, model)

    events = client.stream("/api/v1/krell/messages", {"text": "Where are my strategies?"})

    assert [e["test_id"] for e in _of(events, "highlight")] == ["nav-strategies", "nav-run"]
    assert [e["result"].get("code") for e in _of(events, "tool_result")] == [
        None,
        krell_loop.CODE_HIGHLIGHT_INVALID,
        None,
    ]
    assert _of(events, "quick_replies") != []
    assert _agent_rows(home) == []


def test_a_highlight_the_loop_guards_refuse_is_still_listed(home):
    _connect(home)
    bad = {"test_id": "Nav Bar<script>"}
    model = ScriptedModel(
        [
            reply_tools(("highlight", bad)),
            reply_tools(("highlight", dict(bad))),
            reply_text("That one is not on screen."),
        ]
    )
    client = Client(home, model)

    events = client.stream("/api/v1/krell/messages", {"text": "Point at the nav bar."})

    codes = [e["result"]["code"] for e in _of(events, "tool_result")]
    assert codes == [krell_loop.CODE_HIGHLIGHT_INVALID, CODE_REPEAT]
    # The bad arguments leave no record; the repeat the guard refused is listed, with no params.
    assert _rows(home) == [("krell", "highlight", "refused", CODE_REPEAT)]
    assert _agent_rows(home)[0]["params"] == {}
