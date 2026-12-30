"""A deny-only environment setting cannot grant access to an exchange."""

import pytest

from krellbot import cli, config, run, secrets
from krellbot.application import live_gate
from tests.test_live_tick_wiring import _arm, _write_pack


@pytest.mark.parametrize("setting", ["0", "invalid"])
def test_terminal_refusals_report_the_gate_without_suggesting_an_override(
    home, live_capable_release, monkeypatch, capsys, setting
):
    monkeypatch.setenv("KRELLBOT_ENABLE_LIVE", setting)

    def unexpected(*args, **kwargs):
        pytest.fail("refusal must precede key access and market reads")

    monkeypatch.setattr(secrets, "get", unexpected)
    gate = live_gate.check_live_send(home, venue="kraken", pair="SUIUSD")
    assert not gate.ok and gate.code == live_gate.CODE_LIVE_DISABLED
    assert "KRELLBOT_ENABLE_LIVE=1" not in gate.message
    path = _write_pack(home)
    assert run.arm_pack(path, venue="kraken", mode="live", home=home, key_check=unexpected) == 1
    assert not config.load_config(home).armed
    output = capsys.readouterr().out
    assert gate.message in output
    assert "KRELLBOT_ENABLE_LIVE=1" not in output

    _arm(home, path, mode="live")
    arms = config.load_config(home).armed
    for refusal in (
        cli.venue_for_tick(home, arms, transport=unexpected, fetch=unexpected),
        cli._build_live_venue_for_offline(home, arms, transport=unexpected),
    ):
        assert gate.message in refusal
        assert "KRELLBOT_ENABLE_LIVE=1" not in refusal
