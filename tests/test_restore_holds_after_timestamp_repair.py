"""A run recovered after restore must still require a venue comparison."""

import json

import pytest

from krellbot import config
from krellbot.application import live_gate
from krellbot.storage import home_backup


@pytest.mark.parametrize("timestamp", ["unknown", None, {}])
@pytest.mark.parametrize("interrupted", [False, True])
def test_a_repaired_live_timestamp_cannot_bypass_restore_confirmation(home, monkeypatch, timestamp, interrupted):
    arm = {"mode": "live", "venue": "kraken", "pair": "SUIUSD", "armed_at_ts": timestamp}
    path = config.config_path(home)
    path.write_text(json.dumps({"armed": [arm]}), encoding="utf-8")
    before = path.read_bytes()
    assert config.load_config(home).unread == [arm]
    if interrupted:

        def fail_write(*args):
            raise OSError("cannot persist venue hold")

        with monkeypatch.context() as m:
            m.setattr(live_gate, "write_restore_hold", fail_write)
            with pytest.raises(OSError, match="cannot persist venue hold"):
                home_backup._fence_restored_home(home, now=1_800_000_000)
        with pytest.raises(ValueError, match="config cannot show"):
            live_gate.release_kill(home)
        assert live_gate.restore_fence_path(home).exists()
    else:
        home_backup._fence_restored_home(home, now=1_800_000_000)
        assert live_gate.restore_hold(home, "kraken") is not None
    assert live_gate.kill_state(home).engaged
    assert path.read_bytes() == before
    arm["armed_at_ts"] = 1_700_000_000
    path.write_text(json.dumps({"armed": [arm]}), encoding="utf-8")
    assert not live_gate.release_kill(home).engaged
    assert not config.load_config(home).armed[0].entries_paused
    hold = live_gate.restore_hold(home, "kraken")
    assert hold is not None and not hold.agreed
    assert live_gate.restore_hold(home, "coinbase") is None


def test_unreadable_paper_timestamp_does_not_hold_live_venues(home):
    arm = {"mode": "paper", "venue": "kraken", "armed_at_ts": "unknown"}
    config.config_path(home).write_text(json.dumps({"armed": [arm]}), encoding="utf-8")
    home_backup._fence_restored_home(home, now=1_800_000_000)
    assert not live_gate.release_kill(home).engaged
    assert live_gate.restore_holds(home) == []


def test_an_unidentified_live_run_with_a_bad_timestamp_holds_all_supported_venues(home):
    arm = {"mode": "live", "armed_at_ts": "unknown"}
    config.config_path(home).write_text(json.dumps({"armed": [arm]}), encoding="utf-8")
    home_backup._fence_restored_home(home, now=1_800_000_000)
    assert {hold.venue for hold in live_gate.restore_holds(home)} == {"kraken", "coinbase"}
