"""A backup cannot transfer the saved account's permission to manage positions."""

import hashlib
import json

import pytest
import test_restored_home_never_counts_the_saved_homes_release as prior

from krellbot.application import live_gate
from krellbot.storage import home_backup

pytestmark = pytest.mark.usefixtures("live_capable_release", "home")


def test_old_installer_cannot_inherit_an_agreement_after_release(tmp_path_factory, monkeypatch):
    saved = prior._agreed_and_released(tmp_path_factory, monkeypatch)
    before = prior._home_files(saved)
    assert live_gate.restore_hold(saved, prior.KRAKEN).agreed
    archive, restored = prior.restore._archive(saved, tmp_path_factory)
    assert prior._home_files(saved) == before
    prior._restored_by_an_older_build(archive, restored)
    monkeypatch.setenv("KRELLBOT_HOME", str(restored))
    assert not live_gate.release_kill(restored).engaged
    prior.restore._live(restored, monkeypatch, venue=prior.KRAKEN)
    exchange = prior.restore._Exchange(pair=prior.KRAKEN_PAIR, base=prior.OWNED)
    assert prior.restore._tick(restored, prior.KRAKEN, exchange, prior.restore.EXIT) == 0
    assert exchange.sent() == []
    assert not live_gate.restore_hold(restored, prior.KRAKEN).agreed


def test_hold_manifest_covers_only_the_sanitized_copy(tmp_path_factory, monkeypatch):
    saved = prior._agreed_and_released(tmp_path_factory, monkeypatch)
    path = live_gate.restore_hold_path(saved, prior.KRAKEN)
    record = json.loads(path.read_bytes())
    assert record["agreed"]
    alias = saved / "RUN" / "RESTORE-HOLD-OTHER.JSON"
    alias.parent.mkdir(exist_ok=True)
    alias.write_bytes(path.read_bytes())
    before = prior._home_files(saved)
    manifest, files = prior._backed_up(saved, tmp_path_factory)
    assert prior._home_files(saved) == before
    for file in (path, alias):
        rel = file.relative_to(saved).as_posix().casefold()
        (entry,) = [row for row in manifest["files"] if row["path"].casefold() == rel]
        raw = files[entry["path"]]
        assert json.loads(raw) == {**record, "agreed": [], "journal": None}
        assert entry["size"] == len(raw)
        assert entry["sha256"] == hashlib.sha256(raw).hexdigest()


@pytest.mark.parametrize("stage", ["before_pause", "before_kill", "freeze_record"])
def test_interrupted_restore_of_a_legacy_archive_clears_the_agreement(tmp_path_factory, monkeypatch, stage):
    saved = prior._agreed_and_released(tmp_path_factory, monkeypatch)
    archive, restored = prior._legacy_archive_with_agreement(saved, tmp_path_factory)
    with monkeypatch.context() as failing:
        if stage == "before_pause":

            def interrupted(home, *, now):
                raise OSError("pause interrupted")

            failing.setattr(home_backup, "_fence_restored_home", interrupted)
        elif stage == "before_kill":
            prior._stop_before_the_fence(failing)
        else:
            prior.restore._refuse_writes(failing, "entry-freeze.json")
        with pytest.raises(OSError):
            home_backup.restore(archive, restored)
    assert (restored / "config.json").is_file()
    hold = live_gate.restore_hold(restored, prior.KRAKEN)
    assert hold is not None and not hold.agreed and hold.journal is None


def test_omission_does_not_hide_a_secret_marker_from_backup_checks(tmp_path_factory, monkeypatch):
    saved = prior._agreed_and_released(tmp_path_factory, monkeypatch)
    path = live_gate.restore_hold_path(saved, prior.KRAKEN)
    record = json.loads(path.read_bytes())
    record["agreed"][0]["pack_id"] = "kb_live_" + "x" * 20
    path.write_text(json.dumps(record), encoding="utf-8")
    assert live_gate.restore_hold(saved, prior.KRAKEN).agreed
    with pytest.raises(home_backup.BackupError) as error:
        home_backup.create(saved, tmp_path_factory.mktemp("backup") / "home.tar.gz", now=prior.restore.SAVED_AT)
    assert error.value.code == "secret_detected"
