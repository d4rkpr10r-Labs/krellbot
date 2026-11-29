"""Agents may arm up to 100% risk on paper by default (owner decision 10).

Only the default moved: a saved cap keeps its value, every other agent limit
keeps its default, and agents still cannot arm live under any setting.
"""

from __future__ import annotations

import json
import time
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot import config as kb_config
from krellbot.agent.actors import KRELL, Actor
from krellbot.agent.confirm import ConfirmLedger
from krellbot.agent.core import AgentToolCore
from krellbot.application import user_policy
from krellbot.mcp.errors import CODE_LIVE_ARM_REFUSED

pytestmark = pytest.mark.usefixtures("fresh_keyring")

MCP = Actor.mcp("Cursor")


def _pack(home: Path, pair: str, cap: int = 100) -> Path:
    work = home / "agent-work"
    work.mkdir(parents=True, exist_ok=True)
    pack_id = f"all-in-{pair.lower()}"
    body = {
        "schema_version": 1,
        "id": pack_id,
        "version": "1.0.0",
        "label": "All in",
        "author": "krellbot default risk cap tests",
        "timeframe": "1h",
        "indicators": {"sma20": {"fn": "sma", "src": "close", "len": 20}},
        "entry": ["close", ">", "sma20"],
        "exit": ["close", "<", "sma20"],
        "risk": {"max_account_pct": cap, "stop": {"type": "pct", "pct": 5}},
        "markets": [{"venue": "kraken", "pair": pair}],
    }
    target = work / f"{pack_id}.json"
    target.write_text(json.dumps(body), encoding="utf-8")
    return target


def _params(pack: Path, *, mode: str = "paper") -> dict:
    return {
        "pack_path": str(pack),
        "venue": "kraken",
        "mode": mode,
        "paper_balance": "1000",
        "daily_loss_limit_pct": "50",
    }


def _krell_arm(core: AgentToolCore, params: dict) -> dict:
    asked = core.call(KRELL, "paper_arm", params)
    assert asked["effect"] == "needs_confirm", asked
    return core.call(KRELL, "paper_arm", params, confirm_token=asked["confirm"]["ticket_id"])


def _armed(home: Path) -> list[kb_config.ArmedPack]:
    return kb_config.load_config(home).armed


def _write_policy(home: Path, payload: object) -> None:
    user_policy.policy_path(home).write_text(json.dumps(payload), encoding="utf-8")


def _v2(**agents: object) -> dict:
    section = user_policy.DEFAULT_AGENT_LIMITS.to_dict()
    section.update(agents)
    return {
        "schema_version": "2",
        "allow_paper_arm": True,
        "allow_live": True,
        "allow_key_export": False,
        "agents": section,
    }


def test_default_agent_risk_cap_is_100_and_other_limits_are_unchanged(home: Path):
    defaults = user_policy.DEFAULT_AGENT_LIMITS
    assert defaults.max_risk_cap_pct == Decimal(100)
    assert defaults.require_daily_loss_limit is True
    assert defaults.max_agent_arms == 3
    assert defaults.max_paper_balance == Decimal(10000)
    assert user_policy.load_policy(home).agents.max_risk_cap_pct == Decimal(100)


def test_a_v1_policy_file_gets_the_100_percent_default(home: Path):
    _write_policy(
        home, {"schema_version": "1", "allow_paper_arm": True, "allow_live": False, "allow_key_export": False}
    )
    assert user_policy.load_policy(home).agents == user_policy.DEFAULT_AGENT_LIMITS


def test_a_saved_risk_cap_keeps_its_value_and_stays_bounded_at_100(home: Path):
    _write_policy(home, _v2(max_risk_cap_pct="5"))
    assert user_policy.load_policy(home).agents.max_risk_cap_pct == Decimal(5)
    _write_policy(home, _v2(max_risk_cap_pct="101"))
    assert user_policy.load_policy(home).agents == user_policy.LOCKED_AGENT_LIMITS


def test_krell_arms_one_paper_strategy_at_100_percent_through_the_confirm_ticket(home: Path):
    core = AgentToolCore(home, confirm=ConfirmLedger(clock=time.time))
    result = _krell_arm(core, _params(_pack(home, "SUIUSD")))
    assert result["ok"] is True, result
    [armed] = _armed(home)
    assert (armed.mode, armed.cap, armed.starting_cash) == ("paper", Decimal(100), Decimal(1000))


def test_an_mcp_agent_gets_the_same_100_percent_paper_default(home: Path):
    result = AgentToolCore(home).call(MCP, "paper_arm", _params(_pack(home, "SUIUSD")))
    assert result["ok"] is True, result
    assert _armed(home)[0].cap == Decimal(100)


def test_a_second_agent_arm_at_100_percent_is_refused_plainly_because_the_paper_cash_is_reserved(home: Path):
    # One arm at 100% reserves the whole $1,000. The next one is refused, by name, with nothing armed.
    core = AgentToolCore(home)
    first = core.call(MCP, "paper_arm", _params(_pack(home, "SUIUSD")))
    assert first["ok"] is True, first
    for pair in ("ETHUSD", "XBTUSD"):
        refused = core.call(MCP, "paper_arm", _params(_pack(home, pair)))
        assert refused["ok"] is False
        assert refused["code"] == "over_reserved"
        assert refused["message"] == "combined paper reservation would exceed account cash"
    assert [a.pair for a in _armed(home)] == ["SUIUSD"]


@pytest.mark.parametrize("cap", [None, "100"])
def test_no_agent_can_arm_live_with_the_default_policy_or_a_100_percent_cap(home: Path, cap: str | None):
    if cap is not None:
        _write_policy(home, _v2(max_risk_cap_pct=cap))
    pack = _pack(home, "SUIUSD")
    for core, actor in (
        (AgentToolCore(home), MCP),
        (AgentToolCore(home, confirm=ConfirmLedger(clock=time.time)), KRELL),
    ):
        result = core.call(actor, "paper_arm", _params(pack, mode="live"))
        assert result["ok"] is False
        assert result["code"] == CODE_LIVE_ARM_REFUSED
        assert result["effect"] == "refused"
    assert _armed(home) == []
