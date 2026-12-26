"""Freeze command errors must not expose internal diagnostics."""

import json

import pytest

from krellbot.application import live_gate
from tests.test_m3_gui_operations_api import _bootstrap, _bootstrap_token, _build_app, _post_command


@pytest.mark.parametrize("command", ["operations.kill", "operations.release_kill"])
@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        ("freeze_lock_busy", "freeze_lock_busy"),
        ("freeze_lock_busy: private diagnostic", "freeze_generation_unavailable"),
        ("corrupt generation", "freeze_generation_unavailable"),
    ],
)
def test_freeze_command_refuses_without_echo(tmp_path, monkeypatch, command, failure, expected):
    token = _bootstrap_token(tmp_path)
    app = _build_app(tmp_path, bootstrap_token=token)
    csrf, session = _bootstrap(app, token)
    live_gate.engage_kill(tmp_path, reason="private reason", now=42)
    if failure == "corrupt generation":
        (tmp_path / "run" / "entry-freeze.json").write_bytes(b"private diagnostic")
    else:

        def fail(home):
            raise live_gate.EntryFrozen(failure)

        monkeypatch.setattr(live_gate, "_freeze_lock", fail)
    before = live_gate.freeze_state(tmp_path)
    body = {
        "schema_version": "1",
        "command": command,
        "payload": {"reason": "private reason"} if command == "operations.kill" else {},
    }
    status, _, payload, _ = _post_command(app, csrf, session, body)
    assert status == 200
    assert b"private" not in payload
    response = json.loads(payload)
    assert response["code"] == expected
    assert response["ok"] is False
    assert response["effect"] == "refused"
    assert live_gate.freeze_state(tmp_path) == before
    assert before.engaged
