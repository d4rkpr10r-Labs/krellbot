"""One explicit watch-only browser capture per home, independently of paper checks."""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from krellbot.application import live_gate, observation_measurements, observation_scheduler
from krellbot.application.observation_store import ObservationStore
from krellbot.application.spot_capture import SpotCaptureService
from krellbot.application.watchlist import change_watchlist
from krellbot.data import spot_books
from krellbot.run.lock import TickLock
from tests import test_prediction_market_workflow as events
from tests.test_markets_read_api import call, session
from tests.test_ns06_api import _build_app
from tests.test_public_spot_books import COINBASE, KRAKEN

URL = "/api/v1/observation-session"
START = {"action": "start", "mode": "rest", "spot": False}


def post(app, auth, body, url=URL):
    return call(app, url, auth, "POST", json.dumps(body).encode())


def ticket(app, auth, **options):
    status, headers, body = post(app, auth, {**START, **options})
    assert status == 200 and headers["cache-control"] == "no-store", body
    return body["ticket"]


@pytest.fixture
def station(tmp_path, monkeypatch):
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    events_data = events.VenueFixtures()
    monkeypatch.setattr("time.time_ns", lambda: events_data.ms * 1_000_000)
    monkeypatch.setattr(observation_scheduler, "PublicPredictionTransport", lambda _: events_data)
    monkeypatch.setattr(
        spot_books, "_fetch", lambda host, path: json.dumps(COINBASE if "coinbase" in host else KRAKEN).encode()
    )
    monkeypatch.setattr("krellbot.data.stream_worker.connect", lambda *a, **kw: pytest.fail("Unexpected socket"))
    monkeypatch.setattr(observation_scheduler.PredictionRuns, "status", lambda *_: pytest.fail("Paper read"))
    monkeypatch.setattr(observation_scheduler.PredictionRuns, "command", lambda *a: pytest.fail("Paper command"))
    app = _build_app(tmp_path)
    return app, session(app), events_data


def test_only_authenticated_explicit_offline_safe_controls(station, monkeypatch):
    app, auth, data = station
    assert post(app, auth[:-1], START)[0] == 403
    assert post(app, auth, START, URL + "?mode=stream")[0] == 400
    for invalid in ({"mode": "typo"}, {"spot": 1}, {"spot": None}, {"paper": True}, {"mode": []}, {"reads": 100}):
        assert post(app, auth, {**START, **invalid})[0] == 400
    assert call(app, URL, auth, "POST", b'{"action":"start","spot":false,"mode":"auto","mode":"rest"}')[0] == 400
    monkeypatch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
    assert post(app, auth, START)[0] == 403
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE")
    app.state.krellbot.prediction_transport = data
    assert post(app, auth, START)[0] == 403
    assert not data.calls


def test_competing_tabs_expiry_and_stop_never_change_the_active_budget(station, tmp_path, monkeypatch):
    app, auth, data = station
    other = _build_app(tmp_path)
    other_auth = session(other)
    key = ticket(app, auth)
    step = {"action": "step", "ticket": key}
    assert post(other, other_auth, START)[0] == 409
    assert post(app, auth, {**step, "mode": "stream"})[0] == 400
    assert post(app, auth[:-1], step)[0] == 403
    assert post(app, auth, step)[0] == 200
    assert post(app, auth, step)[0] == 409
    data.ms += 1000
    with TickLock(tmp_path, "observation-worker") as held:
        assert held and post(app, auth, step)[0] == 409
    assert post(app, auth, step)[0] == 200
    data.ms += 30_000
    assert post(app, auth, step)[0] == 409
    new = ticket(other, other_auth)
    assert post(app, auth, {"action": "stop", "ticket": key})[0] == 409
    assert post(other, other_auth, {"action": "step", "ticket": new})[0] == 200
    monkeypatch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
    assert post(other, other_auth, {"action": "step", "ticket": new})[0] == 403
    assert post(other, other_auth, {"action": "stop", "ticket": new})[2] == {"stopped": True}
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE")
    assert post(other, other_auth, {"action": "step", "ticket": new})[0] == 409
    assert not data.calls


def test_all_four_watches_use_existing_budgets_and_recordings_during_freeze(station, tmp_path, monkeypatch):
    app, auth, data = station
    from krellbot.application import watch_session

    factory = watch_session.ObservationScheduler

    def scheduler(*args, **kwargs):
        # A test clock selects fixture provenance, even with real provider adapters.
        return factory(*args, clock_ms=lambda: data.ms, **kwargs)

    monkeypatch.setattr(watch_session, "ObservationScheduler", scheduler)
    live_gate.engage_kill(tmp_path, reason="private", now=100)
    for p, m in (("kalshi", events.KALSHI_ID), ("polymarket", "123")):
        change_watchlist(tmp_path, {"action": "save", "provider": p, "market_id": m, "title": "test"})
    for venue, pair in (("coinbase", "BTC-USD"), ("kraken", "XBTUSD")):
        SpotCaptureService(tmp_path).watch(venue, pair, True)
    key = ticket(app, auth)
    assert not data.calls
    step = {"action": "step", "ticket": key}
    first = post(app, auth, step)
    assert first[0] == 200 and first[2]["events"] == 2 and first[2]["spot"] == 0, first
    assert post(app, auth, {"action": "stop", "ticket": key})[0] == 200
    key = ticket(app, auth, spot=True)
    result = post(app, auth, {"action": "step", "ticket": key})
    assert result[0] == 200 and result[2]["spot"] == 2 and result[2]["events"] == 0
    assert all(x not in json.dumps(result[2]) for x in (str(tmp_path), "private", key))
    assert {r["provider"] for r in observation_measurements.report(tmp_path, fixture=True)["items"]} == {
        "kalshi",
        "polymarket",
        "coinbase",
        "kraken",
    }
    assert observation_measurements.report(tmp_path)["items"] == []
    assert live_gate.freeze_state(tmp_path).engaged
    assert not (tmp_path / "ops.sqlite").exists()
    assert (
        ObservationStore(tmp_path).history("kalshi", events.KALSHI_ID)[0]["sample"]["observations"][0]["fees"][
            "model_version"
        ]
        == "kalshi-fees-2026-12-13"
    )


def test_stop_during_a_pass_revokes_followup_reads(station, monkeypatch):
    app, auth, _ = station
    key = ticket(app, auth, mode="compare")
    waiting, finish = Event(), Event()

    def blocked(self, **options):
        assert options["check_budgets"] == {}
        waiting.set()
        assert finish.wait(10)
        return {"capture": {"captured": 0, "gaps": 0}}

    monkeypatch.setattr(observation_scheduler.ObservationScheduler, "step", blocked)
    step = {"action": "step", "ticket": key}
    with ThreadPoolExecutor(max_workers=1) as thread:
        future = thread.submit(post, app, auth, step)
        try:
            assert waiting.wait(10)
            assert post(app, auth, step)[0] == 409
            assert post(app, auth, {"action": "stop", "ticket": key})[0] == 200
            assert post(app, auth, START)[0] == 409
        finally:
            finish.set()
        assert future.result()[0] == 409
    assert post(app, auth, step)[0] == 409
    assert ticket(app, auth) != key


def test_a_fixture_clock_cannot_enable_the_real_measurement_channel(station):
    app, auth, data = station
    app.state.krellbot.clock = lambda: data.ms // 1000
    assert post(app, auth, START)[0] == 403 and not data.calls


def test_only_the_starting_session_can_step_or_revoke_a_ticket(station, tmp_path):
    app, auth, _ = station
    other = _build_app(tmp_path)
    other_auth = session(other)
    key = ticket(app, auth)
    assert key not in (tmp_path / "run" / "watch-session-v1.json").read_text()
    for action in ("step", "stop"):
        assert post(other, other_auth, {"action": action, "ticket": key})[0] == 409
    assert post(app, auth, {"action": "stop", "ticket": key})[0] == 200
