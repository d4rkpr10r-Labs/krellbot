"""Offline home exports must never treat a SQLite main file as the whole archive."""

import sqlite3
from contextlib import closing

import pytest

from krellbot.application.observation_store import ObservationStore
from krellbot.storage import home_backup


def test_home_export_preserves_committed_observations_only(tmp_path):
    home = tmp_path / "home"
    store = ObservationStore(home)
    archive = tmp_path / "home.tar.gz"
    with closing(sqlite3.connect(store.path)) as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
        writer.execute("PRAGMA wal_autocheckpoint=0")
        writer.execute("INSERT INTO observation_v1 VALUES ('test','one',1,1,1,NULL,NULL,NULL,NULL)")
        writer.commit()
        writer.execute("INSERT INTO observation_v1 VALUES ('test','one',2,2,2,NULL,NULL,NULL,NULL)")
        home_backup.create(home, archive, now=123)
        writer.rollback()
    restored = tmp_path / "restored"
    home_backup.restore(archive, restored)
    with closing(sqlite3.connect(ObservationStore(restored, read_only=True).path)) as reader:
        assert reader.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert reader.execute("SELECT sequence FROM observation_v1").fetchall() == [(1,)]


def test_a_locked_observation_database_does_not_replace_an_earlier_backup(tmp_path):
    home = tmp_path / "home"
    store = ObservationStore(home)
    archive = tmp_path / "home.tar.gz"
    home_backup.create(home, archive, now=123)
    original = archive.read_bytes()
    with closing(sqlite3.connect(store.path)) as writer:
        writer.execute("PRAGMA journal_mode=DELETE")
        writer.execute("BEGIN EXCLUSIVE")
        writer.execute("INSERT INTO observation_v1 VALUES ('test','one',1,1,1,NULL,NULL,NULL,NULL)")
        with pytest.raises(home_backup.BackupError) as error:
            home_backup.create(home, archive, now=456)
        assert error.value.code == "observation_snapshot_unavailable"
        assert archive.read_bytes() == original
        assert writer.in_transaction


def test_home_export_scans_committed_wal_pages_for_secrets(tmp_path):
    home = tmp_path / "home"
    store = ObservationStore(home)
    archive = tmp_path / "home.tar.gz"
    with closing(sqlite3.connect(store.path)) as writer:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("PRAGMA wal_autocheckpoint=0")
        marker = "kb_live_" + "x" * 24
        writer.execute("INSERT INTO observation_v1 VALUES ('test','one',1,1,1,NULL,NULL,NULL,?)", (marker,))
        writer.commit()
        assert marker.encode() not in store.path.read_bytes()
        with pytest.raises(home_backup.BackupError) as error:
            home_backup.create(home, archive, now=123)
        assert error.value.code == "secret_detected"
        assert not archive.exists()


def test_export_never_rolls_back_the_capture_writers_hot_journal(tmp_path):
    from tests.test_observation_archive_durability import ARCHIVE, crashed_copy

    source = tmp_path / "source"
    ObservationStore(source)
    home = tmp_path / "interrupted"
    journal = crashed_copy(source, home)
    original = (home / ARCHIVE).read_bytes(), journal.read_bytes()
    archive = tmp_path / "home.tar.gz"
    with pytest.raises(home_backup.BackupError) as error:
        home_backup.create(home, archive, now=123)
    assert error.value.code == "observation_snapshot_unavailable"
    assert not archive.exists()
    assert ((home / ARCHIVE).read_bytes(), journal.read_bytes()) == original
