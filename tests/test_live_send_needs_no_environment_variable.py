"""Environment settings can refuse live actions but cannot authorize one."""

import pytest

from krellbot.application import live_gate
from tests.fakes.live_grant import write_grant

VENUE = "kraken"
PAIR = "SUIUSD"
NOW = 1_800_000_000
ENV_KEY = "KRELLBOT_ENABLE_LIVE"


def _gate_results(home, env):
    inputs = {"venue": VENUE, "pair": PAIR, "now": NOW, "env": env}
    return (
        live_gate.check_live_send(home, **inputs),
        live_gate.check_live_tick(home, entries_paused=False, **inputs),
        live_gate.check_web_live_arm(home, **inputs),
    )


@pytest.mark.parametrize(
    "value,env_allows",
    [
        (None, True),
        ("1", True),
        ("0", False),
        ("", False),
        ("true", False),
        (" 1", False),
    ],
)
def test_environment_can_deny_but_cannot_grant(home, live_capable_release, value, env_allows):
    env = {} if value is None else {ENV_KEY: value}
    statuses = live_gate.live_status(home, env=env, now=NOW)
    assert statuses["live_enabled"] is env_allows
    assert statuses["authorized"] == []
    expected = live_gate.CODE_LIVE_NOT_AUTHORIZED if env_allows else live_gate.CODE_LIVE_DISABLED
    assert {(result.ok, result.code) for result in _gate_results(home, env)} == {(False, expected)}

    write_grant(home, venue=VENUE, pair=PAIR, expires_at=NOW + 1)
    expected = live_gate.CODE_OK if env_allows else live_gate.CODE_LIVE_DISABLED
    assert {(result.ok, result.code) for result in _gate_results(home, env)} == {(env_allows, expected)}


def test_missing_process_setting_keeps_the_other_gates(home, live_capable_release, monkeypatch):
    monkeypatch.delenv(ENV_KEY, raising=False)
    write_grant(home, venue=VENUE, pair=PAIR, expires_at=NOW + 1)
    assert all(result.ok for result in _gate_results(home, None))

    live_gate.engage_kill(home, reason="operator stop", now=NOW)
    send, tick, arm = _gate_results(home, None)
    assert (send.ok, send.code) == (False, live_gate.CODE_KILL_SWITCH)
    assert (arm.ok, arm.code) == (False, live_gate.CODE_KILL_SWITCH)
    assert (tick.ok, tick.code) == (True, live_gate.CODE_KILL_SWITCH)


@pytest.mark.parametrize("value", [None, "1", "0"])
def test_shipped_paper_only_release_still_refuses_a_matching_grant(home, value):
    env = {} if value is None else {ENV_KEY: value}
    write_grant(home, venue=VENUE, pair=PAIR, expires_at=NOW + 1)
    assert live_gate.live_status(home, env=env, now=NOW)["live_enabled"] is False
    assert {(result.ok, result.code) for result in _gate_results(home, env)} == {
        (False, live_gate.CODE_PAPER_ONLY_RELEASE)
    }
