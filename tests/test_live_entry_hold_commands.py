"""The workstation's live entry controls are explicit, local and run-bound."""

import json
from hashlib import sha256
from pathlib import Path

import pytest

from krellbot import config
from krellbot.application import live_gate
from krellbot.run.lock import TickLock
from tests import test_live_run_stops_from_the_workstation as stop_cases
from tests.test_live_run_stops_from_the_workstation import (
    HOST,
    PAIR,
    VENUE,
    _arm,
    _session,
    _workstation,
)
from tests.test_ns06_api import _post_json, asgi_call

managing = stop_cases.managing
no_network = stop_cases.no_network


def _record(home, **fields):
    record = stop_cases._record(home, **fields)
    record.pack_sha256 = sha256(Path(record.pack_path).read_bytes()).hexdigest()
    return record


def _status(app, session):
    status, headers, body, _ = asgi_call(
        app, method="GET", path="/api/v1/paper/status", headers=[("Host", HOST), *session.items()]
    )
    return status, {name.lower(): value for name, value in headers}, json.loads(body)


def _send(app, session, command, ref):
    status, _, body, _ = _post_json(
        app,
        "/api/v1/commands",
        {
            "schema_version": "1",
            "command": command,
            "payload": {"venue": VENUE, "pair": PAIR, "live_run_ref": ref},
        },
        headers=list(session.items()),
    )
    return status, json.loads(body)


@pytest.mark.usefixtures("managing")
def test_live_commands_require_the_session_and_leave_restore_and_kill_separate(tmp_path, monkeypatch, no_network):
    _arm(tmp_path, monkeypatch, _record(tmp_path, closed_by_operator_at=42))
    app, transport, opened = _workstation(tmp_path, monkeypatch)
    session = _session(app)
    status, headers, body = _status(app, session)
    assert status == 200
    assert headers["x-krellbot-live-operator-held"] == "1"
    ref = headers["x-krellbot-live-run"]
    arm = headers["x-krellbot-live-arm"]
    assert body["entries_paused"] is True
    assert "live_run_ref" not in body

    for unauthorized in ({}, {**session, "X-Krellbot-CSRF": "wrong"}, {**session, "Origin": "https://wrong.test"}):
        assert _send(app, unauthorized, "live.resume_entries", ref)[0] == 403
    assert _send(app, session, "live.resume_entries", "missing")[0] == 400
    assert config.load_config(tmp_path).armed[0].closed_by_operator_at == 42

    assert _send(app, session, "live.pause_entries", ref)[1]["code"] == "entries_paused"
    changed_headers = _status(app, session)[1]
    assert changed_headers["x-krellbot-live-arm"] == arm
    assert changed_headers["x-krellbot-live-run"] != ref
    ref = changed_headers["x-krellbot-live-run"]
    assert config.load_config(tmp_path).armed[0].entries_paused is False
    live_gate.engage_kill(tmp_path, reason="operator", now=43)
    assert _send(app, session, "live.resume_entries", ref)[1]["code"] == "kill_switch_engaged"
    assert config.load_config(tmp_path).armed[0].closed_by_operator_at == 42
    assert _status(app, session)[2]["entries_paused"] is True

    live_gate.release_kill(tmp_path)
    assert _send(app, session, "live.resume_entries", ref)[1]["code"] == "entries_resumed"
    assert config.load_config(tmp_path).armed[0].closed_by_operator_at is None
    status, headers, body = _status(app, session)
    assert status == 200
    assert headers["x-krellbot-live-operator-held"] == "0"
    assert headers["x-krellbot-live-arm"] == arm
    assert headers["x-krellbot-live-run"] != ref
    assert body["entries_paused"] is False
    assert not opened and not transport.calls and not no_network


@pytest.mark.usefixtures("managing")
def test_live_commands_refuse_a_running_tick_and_a_replaced_arm(tmp_path, monkeypatch, no_network):
    _arm(tmp_path, monkeypatch, _record(tmp_path, arm_id="1"))
    app, transport, opened = _workstation(tmp_path, monkeypatch)
    session = _session(app)
    ref = _status(app, session)[1]["x-krellbot-live-run"]
    with TickLock(tmp_path, VENUE) as locked:
        assert locked
        assert _send(app, session, "live.pause_entries", ref)[1]["code"] == "tick_running"
    assert _send(app, session, "live.pause_entries", ref)[1]["code"] == "entries_paused"

    _arm(tmp_path, monkeypatch, _record(tmp_path, arm_id="2", closed_by_operator_at=42))
    assert _send(app, session, "live.resume_entries", ref)[1]["code"] == "armed_again"
    assert config.load_config(tmp_path).armed[0].closed_by_operator_at == 42
    fresh_ref = _status(app, session)[1]["x-krellbot-live-run"]
    assert fresh_ref != ref
    assert _send(app, session, "live.resume_entries", fresh_ref)[1]["code"] == "entries_resumed"
    assert not opened and not transport.calls and not no_network
