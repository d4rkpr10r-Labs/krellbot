"""A freeze blocks both event providers while allowing held positions to settle."""

import json
from decimal import Decimal

import pytest

from krellbot.application import live_gate as gate
from krellbot.storage.outbox import Outbox
from tests.test_markets_read_api import PAPER, call, session
from tests.test_ns06_api import _build_app
from tests.test_prediction_market_workflow import NOW, command, config

pytest_plugins = ["tests.test_prediction_market_workflow"]
providers = pytest.mark.parametrize("provider", ["kalshi", "polymarket"])


def freeze(home):
    gate.engage_kill(home, reason="paper test", now=NOW // 1000)


def denied(app, headers, action, body):
    code, _, data = call(app, PAPER + action, headers, method="POST", body=json.dumps(body).encode())
    assert code == 409
    assert data["error"]["code"] == "kill_switch_engaged"


@providers
def test_freeze_blocks_arm_resume_and_ticks_after_restart(workstation, tmp_path, provider):
    app, headers, venues = workstation
    pack = config(provider)
    rid = pack["run_id"]
    freeze(tmp_path)
    denied(app, headers, "arm", pack)
    assert call(app, PAPER + "runs", headers)[2] == {"runs": []}
    gate.release_kill(tmp_path)
    command(app, headers, "arm", **pack)
    freeze(tmp_path)
    restarted = _build_app(tmp_path)
    restarted.state.krellbot.prediction_transport = venues
    headers = session(restarted)
    held = command(restarted, headers, "tick", run_id=rid, request_id="blocked")
    assert held["last_decision"]["reason"] == "kill_switch_engaged"
    assert held["account"]["orders"] == []
    command(restarted, headers, "pause", run_id=rid)
    denied(restarted, headers, "resume", {"run_id": rid})
    command(restarted, headers, "stop", run_id=rid)


@providers
def test_freeze_in_observation_or_after_reservation_cannot_commit(workstation, tmp_path, monkeypatch, provider):
    app, headers, venues = workstation
    run = config(provider)
    rid = run["run_id"]
    command(app, headers, "arm", **run)
    real = venues.get_json

    def freeze_during_market_read(url):
        freeze(tmp_path)
        gate.release_kill(tmp_path)
        return real(url)

    with monkeypatch.context() as patch:
        patch.setattr(venues, "get_json", freeze_during_market_read)
        blocked = command(app, headers, "tick", run_id=rid, request_id="read-race")
        assert blocked["last_decision"]["reason"] == "kill_switch_engaged"
        assert blocked["account"]["orders"] == []

    original = Outbox.dispatch

    def pause_after_reservation(self, *args, **kwargs):
        freeze(tmp_path)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(Outbox, "dispatch", pause_after_reservation)
    cancelled = command(app, headers, "tick", run_id=rid, request_id="reservation-race")
    assert cancelled["last_decision"]["reason"] == "kill_switch_engaged"
    (order,) = cancelled["account"]["orders"]
    assert order["status"] == "cancelled" and order["fills"] == []
    assert Decimal(cancelled["account"]["available"]) == 10
    assert cancelled["account"]["positions"] == []


@providers
def test_freeze_preserves_prior_fills_and_settlement_once(workstation, tmp_path, provider):
    app, headers, venues = workstation
    run = config(provider)
    rid = run["run_id"]
    command(app, headers, "arm", **run)
    filled = command(app, headers, "tick", run_id=rid, request_id="first")
    assert filled["last_decision"]["status"] == "filled"
    freeze(tmp_path)
    assert command(app, headers, "tick", run_id=rid, request_id="first") == filled
    if provider == "kalshi":
        venues.kalshi.update(status="finalized", result="yes", settlement_value_dollars="1.0000")
    else:
        venues.poly.row.update(closed=True, outcomePrices='["1","0"]', umaResolutionStatus="resolved")
    for request in ("final", "again"):
        result = command(app, headers, "tick", run_id=rid, request_id=request)
        assert result["last_decision"]["status"] == "settled"
        assert Decimal(result["account"]["cash"]) == Decimal(filled["account"]["cash"]) + 5
        assert len(result["account"]["orders"]) == 1


def test_retained_signal_invalidated_even_if_released_before_next_check(workstation, tmp_path):
    app, headers, venues = workstation
    run = config("polymarket")
    command(app, headers, "arm", **run)
    venues.pinned_token_times[venues.poly.yes["asset_id"]] = NOW - 500
    waiting = command(app, headers, "tick", run_id=run["run_id"], request_id="intent")
    assert waiting["last_decision"]["status"] == "waiting"
    freeze(tmp_path)
    gate.release_kill(tmp_path)
    venues.pinned_token_times.clear()
    restarted = _build_app(tmp_path)
    restarted.state.krellbot.prediction_transport = venues
    result = command(restarted, session(restarted), "tick", run_id=run["run_id"], request_id="later")
    assert result["last_decision"]["reason"] == "kill_switch_engaged"
    assert "signal" not in result and result["account"]["orders"] == []


@providers
def test_busy_gate_after_reservation_cancels_and_releases_cash(workstation, tmp_path, monkeypatch, provider):
    from contextlib import contextmanager

    app, headers, _ = workstation
    run = config(provider)
    command(app, headers, "arm", **run)
    original = gate.home_file_lock
    attempts = 0

    @contextmanager
    def busy_after_reservation(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 2:
            yield False
        else:
            with original(*args, **kwargs) as acquired:
                yield acquired

    monkeypatch.setattr(gate, "home_file_lock", busy_after_reservation)
    command(app, headers, "tick", run_id=run["run_id"], request_id="busy")
    restarted = _build_app(tmp_path)
    (saved,) = call(restarted, PAPER + "runs", session(restarted))[2]["runs"]
    assert saved["last_decision"]["reason"] == "kill_switch_engaged"
    (order,) = saved["account"]["orders"]
    assert order["status"] == "cancelled" and order["fills"] == []
    assert Decimal(saved["account"]["available"]) == 10
