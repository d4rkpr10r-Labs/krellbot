"""The web restore must distinguish staging from a failed write to the real home."""

import json

import pytest

from krellbot.application import live_gate
from krellbot.storage import home_backup
from tests.test_home_restore_fence_honesty import _bootstrap, _build_app, _headers, _make_archive, _post_restore


def _restore(home, target, payload):
    token = f"boot-restore-failure-{home.name}"
    app = _build_app(home, bootstrap_token=token)
    headers = _headers(*_bootstrap(app, token))
    app.state.krellbot.home = target
    status, _, raw = _post_restore(app, body=payload, headers=headers)
    body = json.loads(raw)
    assert not body["ok"] and not body["live_ready"] and not body["applied"]
    assert body["paper_only_release"] is True
    assert str(target) not in body["message"]
    return status, body


def test_bad_freeze_record_is_refused_during_preview(home, tmp_path):
    source = tmp_path / "source"
    (source / "run").mkdir(parents=True)
    (source / "run" / "entry-freeze.json").write_bytes(b"{")
    archive = tmp_path / "bad-freeze.tar.gz"
    home_backup.create(source, archive, now=1700000400)
    target = tmp_path / "target"
    target.mkdir()
    status, body = _restore(home, target, archive.read_bytes())
    assert status == 400
    assert body["code"] == "restore_freeze_unavailable"
    assert "untouched" in body["message"]
    assert not body["fence_engaged"]
    assert not list(target.iterdir())


@pytest.mark.parametrize("stage", ["before", "after", "frozen"])
def test_restore_failure_after_copy_reports_the_actual_hold(home, tmp_path, monkeypatch, stage):
    archive = _make_archive(tmp_path)
    target = tmp_path / "target"
    target.mkdir()
    fence = home_backup._fence_restored_home

    def interrupt(path, *, now):
        if path != target:
            return fence(path, now=now)
        if stage == "after":
            fence(path, now=now)
        if stage == "frozen":
            raise live_gate.EntryFrozen("freeze_lock_busy")
        raise OSError(str(target))

    monkeypatch.setattr(home_backup, "_fence_restored_home", interrupt)
    status, body = _restore(home, target, archive)
    assert status == 500
    assert body["code"] == "restore_failed"
    assert "untouched" not in body["message"]
    assert "empty" in body["message"]
    assert (target / "packs/note.txt").read_text() == "restore-me\n"
    assert body["entries_paused"] is body["fence_engaged"] is (stage == "after")
    assert live_gate.kill_state(target).engaged is body["fence_engaged"]
