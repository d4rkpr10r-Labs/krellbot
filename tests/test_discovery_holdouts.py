"""A Discovery pin cannot release a result after the local holdout changes."""

import pytest

from krellbot.application import discovery
from krellbot.application.forecast_split import FrozenSplit
from tests.test_markets_read_api import call
from tests.test_prediction_discovery import BASE, post, read_pair
from tests.test_prediction_run_recovery import fixture as recovery_fixture
from tests.test_replay_refuses_a_withheld_market import ledgers, seal

fixture = recovery_fixture


@pytest.mark.parametrize("lock_at", ["before_replay", "before_response"])
def test_a_seal_set_while_a_discovery_trial_runs_withholds_the_result(tmp_path, fixture, monkeypatch, lock_at):
    _, clock, client, _ = fixture
    app, headers = read_pair(tmp_path)
    (offered,) = call(app, BASE, headers)[2]["items"]
    pin = offered["trial"]
    expected_status, _, expected = post(app, headers, pin)
    assert expected_status == 200
    replay = discovery.replay.replay
    made = ledgers(monkeypatch)
    locked = []

    def during_trial(*args, **kwargs):
        if lock_at == "before_replay":
            locked.append(seal(tmp_path, client, clock))
        report = replay(*args, **kwargs)
        if lock_at == "before_response":
            locked.append(seal(tmp_path, client, clock))
        return report

    with monkeypatch.context() as patch:
        patch.setattr(discovery.replay, "replay", during_trial)
        status, response_headers, denied = post(app, headers, pin)
    assert status == 409 and response_headers["cache-control"] == "no-store"
    assert denied == {"code": "evidence_changed"}
    assert len(made) == (0 if lock_at == "before_replay" else 1)

    FrozenSplit(tmp_path).reveal(locked[0])
    assert post(app, headers, pin)[::2] == (200, expected)
