"""The continuous worker has finite independent public read budgets and the same minute tick keys."""

import pytest

from krellbot.application.observation_scheduler import ObservationScheduler, RequestWindow
from krellbot.predictions.public_http import PredictionReadError
from krellbot.run.lock import TickLock

pytest_plugins = ["tests.test_prediction_run_recovery"]


def test_read_budget_is_independent_per_provider_and_persists_before_dispatch(tmp_path):
    now = 123_000

    calls = []

    class Read:
        def get_json(self, url):
            calls.append(url)
            if url == "down":
                raise TimeoutError
            return {"value": 1}

        def get_json_with_metadata(self, url):
            return self.get_json(url), None

    def limited(name):
        return RequestWindow(tmp_path, name, Read(), limit=2, clock_ms=lambda: now)

    assert limited("kalshi").get_json("first") == {"value": 1}
    with pytest.raises(TimeoutError):
        limited("kalshi").get_json_with_metadata("down")
    with pytest.raises(PredictionReadError, match="budget"):
        limited("kalshi").get_json("excess")
    assert limited("polymarket").get_json("other") == {"value": 1}
    now += 999
    assert limited("kalshi").remaining() == 0
    now += 1
    assert limited("kalshi").get_json("later") == {"value": 1}
    assert calls == ["first", "down", "other", "later"]


def test_busy_allocation_and_least_recently_checked_rotation_across_restarts(tmp_path, fixture):
    svc, clock, _, config = fixture
    for i in range(6):
        svc.command("arm", {**config, "run_id": f"run-{i}"})

    def run():
        return ObservationScheduler(tmp_path, providers=svc.providers, clock_ms=clock).step(
            check_budgets={"kalshi": 2}, capture_budgets={}
        )["runs"]

    with TickLock(tmp_path, "prediction-run-0") as locked:
        assert locked
        assert run() == ["run-1", "run-2"]
    assert run() == ["run-0", "run-3"]
    assert run() == ["run-4", "run-5"]
    assert run() == []
    assert len([r for r in svc.status()["runs"] if r["last_check_ms"] > 0]) == 6
    clock.ms += 61_000
    assert len(run()) == 2


def test_stopped_position_serviced_once_until_flat_even_frozen(tmp_path, fixture):
    from krellbot.application import live_gate

    svc, clock, client, config = fixture
    svc.command("arm", config)
    assert svc.command("tick", {"run_id": "forecast", "request_id": "first"})["last_decision"]["status"] == "filled"
    svc.command("stop", {"run_id": "forecast"})
    live_gate.engage_kill(tmp_path, reason="testing", now=1)
    client.final = True
    clock.ms += 61_000
    worker = ObservationScheduler(tmp_path, providers=svc.providers, clock_ms=clock)
    assert worker.step()["runs"] == ["forecast"]
    after = svc.status()["runs"][0]
    assert after["last_decision"]["status"] == "settled"
    clock.ms += 61_000
    assert worker.step()["runs"] == []
    assert after["account"]["cash"] == svc.status()["runs"][0]["account"]["cash"]


def test_loop_releases_lock_and_waits_between_passes(tmp_path, monkeypatch):
    monkeypatch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
    pauses = []
    worker = ObservationScheduler(tmp_path)

    def wait(seconds):
        pauses.append(seconds)
        return len(pauses) == 3

    worker.serve(wait=wait)
    assert pauses == [1, 1, 1]
    with TickLock(tmp_path, "observation-worker") as available:
        assert available
