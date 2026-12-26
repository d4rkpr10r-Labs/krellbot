"""Krell's paper arm differentiates exchange-wide blocks from a busy pair."""

import time

import pytest
from test_agent_default_paper_risk_cap import _krell_arm, _pack, _params
from test_paper_and_live_never_share_an_exchange import _seed, _unread

from krellbot import config, run
from krellbot.agent.confirm import ConfirmLedger
from krellbot.agent.core import AgentToolCore


def _arm(home):
    core = AgentToolCore(home, confirm=ConfirmLedger(clock=time.time))
    return _krell_arm(core, _params(_pack(home, "SUIUSD", cap=10)))


@pytest.mark.parametrize("unread", [False, True])
def test_krell_reports_a_live_run_on_another_pair_as_an_exchange_block(home, fresh_keyring, unread):
    before = _unread(home, mode="live") if unread else _seed(home, "live")
    result = _arm(home)
    assert not result["ok"] and result["code"] == "venue_mode_conflict"
    assert "kraken" in result["message"]
    assert config.config_path(home).read_bytes() == before


def test_krell_reports_a_conflict_arriving_during_arm(home, fresh_keyring, monkeypatch):
    def arriving_run(*args):
        _seed(home, "live")

    monkeypatch.setattr(run, "paper_cash_refusal", arriving_run)
    result = _arm(home)
    assert not result["ok"] and result["code"] == "venue_mode_conflict"
    assert "existing on kraken ETHUSD" in result["message"]
    assert [arm.mode for arm in config.load_config(home).armed] == ["live"]


def test_krell_keeps_the_pair_refusal_for_an_existing_paper_run(home, fresh_keyring):
    before = _seed(home, "paper", pair="SUIUSD")
    result = _arm(home)
    assert not result["ok"] and result["code"] == "already_armed"
    assert config.config_path(home).read_bytes() == before
