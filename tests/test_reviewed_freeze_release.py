"""Paper release requests are bound to the durable reviewed freeze generation."""

import json

import pytest
from test_m3_gui_operations_api import _bootstrap, _build_app, _post_command

from krellbot import release_policy
from krellbot.application import live_gate


@pytest.fixture
def release(tmp_path, monkeypatch):
    monkeypatch.delenv("KRELLBOT_ENABLE_LIVE", raising=False)
    token = "reviewed-freeze-test"
    app = _build_app(tmp_path, bootstrap_token=token)
    csrf, session = _bootstrap(app, token)

    def post(payload):
        status, _, body, _ = _post_command(
            app,
            csrf,
            session,
            {"schema_version": "1", "command": "operations.release_kill", "payload": payload},
        )
        assert status == 200
        return json.loads(body)

    return post


def test_delayed_paper_release_preserves_newer_freeze_with_same_reason(tmp_path, monkeypatch, release):
    monkeypatch.setattr(release_policy, "PAPER_ONLY_RELEASE", True)
    live_gate.engage_kill(tmp_path, reason="same reason", now=1)
    assert release({"reviewed_generation": 1})["ok"] is True
    live_gate.engage_kill(tmp_path, reason="same reason", now=2)
    assert live_gate.freeze_state(tmp_path).generation == 3
    files = [live_gate.kill_path(tmp_path), live_gate._generation_path(tmp_path)]
    before = [path.read_bytes() for path in files]
    for payload, code in (
        ({"reviewed_generation": 1}, "freeze_generation_changed"),
        ({}, "freeze_generation_required"),
        ({"reviewed_generation": True}, "freeze_generation_required"),
    ):
        result = release(payload)
        assert result["ok"] is False
        assert result["code"] == code
        assert [path.read_bytes() for path in files] == before
    assert release({"reviewed_generation": 3})["ok"] is True
    assert not live_gate.freeze_state(tmp_path).engaged
    assert not files[0].exists()


@pytest.mark.parametrize("payload", [{}, {"reviewed_generation": 99}, {"reviewed_generation": None}])
def test_live_enabled_build_ignores_paper_generation_field(tmp_path, monkeypatch, release, payload):
    monkeypatch.setattr(release_policy, "PAPER_ONLY_RELEASE", False)
    live_gate.engage_kill(tmp_path, reason="fixture", now=1)
    assert release(payload)["code"] == "kill_switch_released"
    assert not live_gate.freeze_state(tmp_path).engaged


def test_guarded_release_refuses_legacy_only_freeze_but_default_writer_can_release(tmp_path):
    path = live_gate.kill_path(tmp_path)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"engaged": True, "reason": "legacy", "engaged_at": 1}))
    before = path.read_bytes()
    with pytest.raises(live_gate.EntryFrozen, match="freeze_generation_changed"):
        live_gate.release_kill(tmp_path, reviewed_generation=0)
    assert path.read_bytes() == before
    assert not live_gate.release_kill(tmp_path).engaged
    assert not path.exists()
