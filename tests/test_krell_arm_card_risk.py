"""The paper-arm confirm card shows the strategy's own risk.

With a ``paper_arm`` confirm request, the engine sends a display-only
``strategy_risk`` beside the ``confirm`` ticket: the pack's
``risk.max_account_pct`` and stop, in the pack's own terms, and the daily
loss limit the arm will apply (``null`` when it applies none). They are read
from the very pack bytes the ticket binds (``pack_sha256``): the revision
that will arm, never a newer one. When they cannot be read, or fall outside
the pack schema's own ``risk`` bounds (whatever their size), ``strategy_risk``
is ``null`` and the card still offers Confirm and Not now; the arm path
decides on Confirm as before.

``strategy_risk`` is for the person's card only. The ticket hashes and runs
exactly the params the agent sent, and the model reads nothing new: not in
the tool result, not in history, not in the engine's notes. MCP clients get
no card, as before.

Fakes only: the fake keyring, a scripted fake model and synthetic packs.
Every arm is a simulated paper arm.
"""

from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot import config as kb_config
from krellbot.agent import krell_loop
from krellbot.agent.actors import KRELL, Actor
from krellbot.agent.confirm import (
    CODE_CONFIRM_REQUIRED,
    CODE_CONFIRM_UNKNOWN,
    ConfirmLedger,
    ConfirmTicket,
    params_digest,
)
from krellbot.application import user_policy
from krellbot.application.paper import CODE_INVALID_PACK
from krellbot.application.strategy import StrategyDraftService
from tests.test_krell_loop_api import Client, ScriptedModel, _connect, _of, reply_text, reply_tools

pytestmark = pytest.mark.usefixtures("fresh_keyring")

NOW = 1_800_000_000.0
CURSOR = Actor.mcp("cursor")
# The ``confirm`` object's keys, as before this card showed any risk.
CONFIRM_KEYS = {"ticket_id", "tool", "params", "estimate", "limits", "expires_at", "pack_sha256"}


class _RecordingLedger(ConfirmLedger):
    """The engine's ledger, keeping each ticket it issues so a test can read what it binds."""

    def __init__(self) -> None:
        super().__init__(clock=lambda: NOW)
        self.issued: list[ConfirmTicket] = []

    def issue(self, *args, **kwargs) -> ConfirmTicket:
        ticket = super().issue(*args, **kwargs)
        self.issued.append(ticket)
        return ticket


def _core(home: Path, ledger: ConfirmLedger | None = None):
    return krell_loop.build_krell_core(home, clock=lambda: NOW, ledger=ledger or _RecordingLedger())


def _pack(*, max_account_pct: object = 2, stop: object = None, label: str = "Risk card SUI") -> dict:
    return {
        "schema_version": 1,
        "id": "risk-card-sui",
        "version": "1.0.0",
        "label": label,
        "author": "krellbot arm card risk tests",
        "timeframe": "1h",
        "indicators": {"sma20": {"fn": "sma", "src": "close", "len": 20}},
        "entry": ["close", ">", "sma20"],
        "exit": ["close", "<", "sma20"],
        "risk": {"max_account_pct": max_account_pct, "stop": stop or {"type": "pct", "pct": 3}},
        "markets": [{"venue": "kraken", "pair": "SUIUSD"}],
    }


def _validated(home: Path, pack: dict, *, parent: str | None = None) -> str:
    """Store ``pack`` as a draft revision (an edit of ``parent`` when given) and validate it."""
    drafts = StrategyDraftService(home)
    saved = drafts.edit(parent, pack) if parent else drafts.create(pack)
    checked = drafts.validate(saved["revision_id"])
    assert checked["runnable"] is True, checked
    return checked["revision_id"]


def _arm(revision_id: str, **extra: object) -> dict:
    params = {"revision_id": revision_id, "venue": "kraken", "mode": "paper", "paper_balance": "1000"}
    params.update(extra)
    return params


def _write_policy(home: Path, **agents: object) -> None:
    section = user_policy.DEFAULT_AGENT_LIMITS.to_dict()
    section.update(agents)
    payload = {
        "schema_version": "2",
        "allow_paper_arm": True,
        "allow_live": False,
        "allow_key_export": False,
        "agents": section,
    }
    user_policy.policy_path(home).write_text(json.dumps(payload), encoding="utf-8")


def _asked(core, params: dict) -> dict:
    result = core.call(KRELL, "paper_arm", params)
    assert result["effect"] == "needs_confirm", result
    assert result["code"] == CODE_CONFIRM_REQUIRED
    return result


def _armed(home: Path) -> list[kb_config.ArmedPack]:
    return kb_config.load_config(home).armed


# ---- what the card shows --------------------------------------------------------


def test_the_card_shows_the_risk_of_the_revision_that_will_arm_even_after_a_newer_revision_is_saved(home: Path):
    older = _validated(home, _pack(max_account_pct=2, stop={"type": "pct", "pct": 3}))
    newer = _validated(home, _pack(max_account_pct=5, stop={"type": "pct", "pct": 4.5}), parent=older)
    assert newer != older
    ledger = _RecordingLedger()
    core = _core(home, ledger)

    asked = _asked(core, _arm(older, daily_loss_limit_pct="5"))

    assert asked["strategy_risk"] == {
        "max_account_pct": "2",
        "stop": {"kind": "pct", "value": "3"},
        "daily_loss_limit": "5",
    }
    # Read from the bytes the ticket binds: the older revision's file, not the newer one's.
    older_bytes = StrategyDraftService(home).revision_path(older).read_bytes()
    assert asked["confirm"]["pack_sha256"] == hashlib.sha256(older_bytes).hexdigest()
    assert ledger.issued[-1].pack_sha256 == asked["confirm"]["pack_sha256"]

    # The newer revision's card shows the newer revision's own risk, exactly as the pack writes it.
    assert _asked(core, _arm(newer, daily_loss_limit_pct="5"))["strategy_risk"] == {
        "max_account_pct": "5",
        "stop": {"kind": "pct", "value": "4.5"},
        "daily_loss_limit": "5",
    }


def test_an_atr_stop_is_shown_in_its_own_terms(home: Path):
    revision = _validated(home, _pack(max_account_pct=3, stop={"type": "atr", "len": 14, "mult": 2}))

    asked = _asked(_core(home), _arm(revision, daily_loss_limit_pct="10"))

    assert asked["strategy_risk"] == {
        "max_account_pct": "3",
        "stop": {"kind": "atr", "mult": "2", "len": "14"},
        "daily_loss_limit": "10",
    }


def test_the_daily_loss_limit_is_the_one_the_arm_applies(home: Path):
    revision = _validated(home, _pack())
    core = _core(home)
    params = _arm(revision, daily_loss_limit_pct=2.5)  # sent as a JSON number

    asked = _asked(core, params)
    shown = asked["strategy_risk"]["daily_loss_limit"]
    assert shown == "2.5"

    ran = core.call(KRELL, "paper_arm", params, confirm_token=asked["confirm"]["ticket_id"])
    assert ran["ok"] is True, ran
    [armed] = _armed(home)
    assert armed.daily_loss_limit_pct == Decimal(shown)


def test_the_daily_loss_limit_reads_off_when_the_arm_applies_none(home: Path):
    _write_policy(home, require_daily_loss_limit=False)
    revision = _validated(home, _pack())
    core = _core(home)
    params = _arm(revision)  # no daily loss limit

    asked = _asked(core, params)
    assert asked["strategy_risk"] == {
        "max_account_pct": "2",
        "stop": {"kind": "pct", "value": "3"},
        "daily_loss_limit": None,
    }

    ran = core.call(KRELL, "paper_arm", params, confirm_token=asked["confirm"]["ticket_id"])
    assert ran["ok"] is True, ran
    [armed] = _armed(home)
    assert armed.daily_loss_limit_pct is None


@pytest.mark.parametrize(
    "stop",
    [
        {"type": "trailing", "pct": 3},
        {"type": "pct", "pct": "three"},
        {"type": "atr", "len": 14},
        None,
    ],
    ids=["unknown-kind", "not-a-number", "atr-without-mult", "missing"],
)
def test_a_revision_whose_risk_cannot_be_read_sends_null_and_the_card_still_asks(home: Path, stop: object):
    revision = _validated(home, _pack())
    # The stored revision's bytes change after it was validated: the stop can no longer be read.
    path = StrategyDraftService(home).revision_path(revision)
    pack = json.loads(path.read_text(encoding="utf-8"))
    if stop is None:
        del pack["risk"]["stop"]
    else:
        pack["risk"]["stop"] = stop
    path.write_text(json.dumps(pack), encoding="utf-8")
    core = _core(home)
    params = _arm(revision, daily_loss_limit_pct="5")

    asked = _asked(core, params)

    assert asked["strategy_risk"] is None
    # The card itself is as it was: the same confirm object, ready for Confirm or Not now.
    assert set(asked["confirm"]) == CONFIRM_KEYS
    assert asked["confirm"]["params"] == params
    assert asked["confirm"]["pack_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    # Confirm reaches the arm path, which checks the pack as it always has and refuses it; nothing is armed.
    ticket = asked["confirm"]["ticket_id"]
    pressed = core.call(KRELL, "paper_arm", params, confirm_token=ticket)
    assert (pressed["ok"], pressed["code"]) == (False, CODE_INVALID_PACK), pressed
    assert "strategy_risk" not in pressed
    assert _armed(home) == []
    # The ticket was spent there, not refused as a mismatch.
    again = core.call(KRELL, "paper_arm", params, confirm_token=ticket)
    assert again["code"] == CODE_CONFIRM_UNKNOWN


def _pack_file(home: Path, risk: dict, name: str) -> str:
    """A pack file an agent names by ``pack_path``: not linted before the card, only by the arm on Confirm."""
    work = home / "agent-work"
    work.mkdir(parents=True, exist_ok=True)
    body = _pack()
    body["id"] = f"risk-card-{name}"
    body["risk"] = risk
    target = work / f"{name}.json"
    target.write_text(json.dumps(body), encoding="utf-8")
    return str(target)


# Risk values the pack schema refuses (``risk`` in ``krellbot/pack/schema.json``): the arm refuses
# such a pack on Confirm, so the card reads them as unreadable, whatever their size.
OUT_OF_SCHEMA_RISKS = {
    "stop-pct-tiny-exponent-text": {"max_account_pct": 2, "stop": {"type": "pct", "pct": "1e-9999999"}},
    "cap-tiny-exponent-text": {"max_account_pct": "1e-9999999", "stop": {"type": "pct", "pct": 3}},
    "cap-negative-huge-exponent-text": {"max_account_pct": "-1e9999999", "stop": {"type": "pct", "pct": 3}},
    "stop-pct-unformattable-text": {"max_account_pct": 2, "stop": {"type": "pct", "pct": "1e999999999999999999"}},
    "stop-pct-negative": {"max_account_pct": 2, "stop": {"type": "pct", "pct": -3}},
    "stop-pct-zero": {"max_account_pct": 2, "stop": {"type": "pct", "pct": 0}},
    "stop-pct-over-100": {"max_account_pct": 2, "stop": {"type": "pct", "pct": 150}},
    "stop-pct-as-text": {"max_account_pct": 2, "stop": {"type": "pct", "pct": "3"}},
    "atr-mult-zero": {"max_account_pct": 2, "stop": {"type": "atr", "len": 14, "mult": 0}},
    "atr-mult-over-20": {"max_account_pct": 2, "stop": {"type": "atr", "len": 14, "mult": 25}},
    "atr-len-fraction": {"max_account_pct": 2, "stop": {"type": "atr", "len": 1.5, "mult": 2}},
    "atr-len-over-600": {"max_account_pct": 2, "stop": {"type": "atr", "len": 601, "mult": 2}},
    "cap-zero": {"max_account_pct": 0, "stop": {"type": "pct", "pct": 3}},
    "cap-negative": {"max_account_pct": -2, "stop": {"type": "pct", "pct": 3}},
    "cap-fraction": {"max_account_pct": 2.5, "stop": {"type": "pct", "pct": 3}},
    "cap-as-text": {"max_account_pct": "2", "stop": {"type": "pct", "pct": 3}},
}


@pytest.mark.parametrize("risk", list(OUT_OF_SCHEMA_RISKS.values()), ids=list(OUT_OF_SCHEMA_RISKS))
def test_a_risk_outside_the_pack_schema_reads_null_on_a_small_normal_card(home: Path, risk: dict):
    core = _core(home)
    params = {
        "pack_path": _pack_file(home, risk, "outside"),
        "venue": "kraken",
        "mode": "paper",
        "paper_balance": "1000",
        "daily_loss_limit_pct": "5",
    }

    asked = _asked(core, params)

    assert asked["strategy_risk"] is None
    assert set(asked["confirm"]) == CONFIRM_KEYS
    assert asked["confirm"]["params"] == params
    assert len(json.dumps(asked)) < 4096
    # Confirm is decided by the arm path, exactly as before the card showed any risk.
    pressed = core.call(KRELL, "paper_arm", params, confirm_token=asked["confirm"]["ticket_id"])
    assert (pressed["ok"], pressed["code"]) == (False, CODE_INVALID_PACK), pressed
    assert _armed(home) == []


SCHEMA_EDGE_RISKS = {
    "smallest": (
        {"max_account_pct": 1, "stop": {"type": "atr", "len": 2, "mult": 0.1}},
        {"max_account_pct": "1", "stop": {"kind": "atr", "mult": "0.1", "len": "2"}},
    ),
    "largest": (
        {"max_account_pct": 100, "stop": {"type": "pct", "pct": 100}},
        {"max_account_pct": "100", "stop": {"kind": "pct", "value": "100"}},
    ),
    "atr-largest": (
        {"max_account_pct": 100, "stop": {"type": "atr", "len": 600, "mult": 20}},
        {"max_account_pct": "100", "stop": {"kind": "atr", "mult": "20", "len": "600"}},
    ),
}


@pytest.mark.parametrize("risk, shown", list(SCHEMA_EDGE_RISKS.values()), ids=list(SCHEMA_EDGE_RISKS))
def test_a_risk_at_the_pack_schemas_own_bounds_is_shown_exactly(home: Path, risk: dict, shown: dict):
    params = {
        "pack_path": _pack_file(home, risk, "edge"),
        "venue": "kraken",
        "mode": "paper",
        "paper_balance": "1000",
        "daily_loss_limit_pct": "5",
    }

    asked = _asked(_core(home), params)

    assert asked["strategy_risk"] == {**shown, "daily_loss_limit": "5"}


# ---- display only ------------------------------------------------------------------


def test_the_ticket_hashes_and_runs_exactly_the_params_the_agent_sent(home: Path):
    revision = _validated(home, _pack())
    ledger = _RecordingLedger()
    core = _core(home, ledger)
    params = _arm(revision, daily_loss_limit_pct="5")

    asked = _asked(core, params)

    assert asked["strategy_risk"] is not None
    [ticket] = ledger.issued
    # The hash covers the params alone, as the agent sent them: the risk shown is not among them.
    assert ticket.params == params
    assert ticket.digest == params_digest("paper_arm", params)
    assert "strategy_risk" not in ticket.params
    assert set(asked["confirm"]) == CONFIRM_KEYS
    assert asked["confirm"]["params"] == params
    # Confirm runs that same call once.
    ran = core.call(KRELL, "paper_arm", params, confirm_token=ticket.id)
    assert ran["ok"] is True, ran
    assert "strategy_risk" not in ran
    assert [(a.venue, a.pair, a.mode) for a in _armed(home)] == [("kraken", "SUIUSD", "paper")]


def test_only_a_paper_arm_card_carries_strategy_risk(home: Path):
    core = _core(home)
    asked = core.call(KRELL, "pause_entries", {"venue": "kraken", "pair": "SUIUSD"})
    assert asked["effect"] == "needs_confirm", asked
    assert "strategy_risk" not in asked


def test_the_model_reads_nothing_new_in_the_arm_card_result(home: Path):
    revision = _validated(home, _pack())
    asked = _asked(_core(home), _arm(revision, daily_loss_limit_pct="5"))
    before = {key: value for key, value in asked.items() if key != "strategy_risk"}

    assert krell_loop.model_view(asked) == krell_loop.model_view(before)
    assert krell_loop.wrap_tool_result("paper_arm", asked) == krell_loop.wrap_tool_result("paper_arm", before)
    assert "strategy_risk" not in krell_loop.wrap_tool_result("paper_arm", asked)
    # The person's result keeps it.
    assert asked["strategy_risk"]["max_account_pct"] == "2"


def test_the_card_gets_the_risk_and_the_model_never_does_across_a_whole_conversation(home: Path):
    _connect(home)
    revision = _validated(home, _pack())
    params = _arm(revision, daily_loss_limit_pct="5")
    model = ScriptedModel([reply_tools(("paper_arm", params))])
    client = Client(home, model)

    events = client.stream("/api/v1/krell/messages", {"text": "Arm the SUI strategy on paper."})

    expected = {"max_account_pct": "2", "stop": {"kind": "pct", "value": "3"}, "daily_loss_limit": "5"}
    [card] = _of(events, "confirm_request")
    assert card["strategy_risk"] == expected
    assert set(card["confirm"]) == CONFIRM_KEYS
    [shown] = _of(events, "tool_result")
    assert shown["result"]["strategy_risk"] == expected

    model.then(reply_text("Armed on paper, with simulated funds."))
    client.stream("/api/v1/krell/confirm", {"ticket_id": card["confirm"]["ticket_id"], "decision": "confirm"})
    model.then(reply_text("Still armed."))
    client.stream("/api/v1/krell/messages", {"text": "Is it running?"})
    assert model.calls == 3

    # Nothing of it reached the model: not on the card's turn, not after Confirm, not in later history.
    for body in model.bodies:
        assert "strategy_risk" not in json.dumps(body)
    # The arm card's answer in history is the card's result as the model read it before.
    without = {key: value for key, value in shown["result"].items() if key != "strategy_risk"}
    expected_answer = krell_loop.wrap_tool_result("paper_arm", {**without, "message": krell_loop.NOTE_AWAITING_HUMAN})
    for body in model.bodies[1:]:
        answers = [m["content"] for m in body["messages"] if m["role"] == "tool"]
        assert answers[0] == expected_answer

    # The stored conversation keeps it for the card after a reload.
    status, _headers, raw = client.call("GET", "/api/v1/krell/conversation")
    assert status == 200
    stored = [m for m in json.loads(raw)["messages"] if m["role"] == "tool"]
    assert stored[0]["payload"]["result"]["strategy_risk"] == expected


def test_mcp_clients_get_no_card_and_no_strategy_risk(home: Path):
    revision = _validated(home, _pack())

    ran = _core(home).call(CURSOR, "paper_arm", _arm(revision, daily_loss_limit_pct="5"))

    assert ran["ok"] is True, ran
    assert ran["effect"] != "needs_confirm"
    assert "strategy_risk" not in ran
    assert "confirm" not in ran
