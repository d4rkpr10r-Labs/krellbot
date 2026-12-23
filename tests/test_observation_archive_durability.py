"""The capture archive survives crashes and damage without silently restarting its history."""

import errno
import os
import sqlite3
import sys
from contextlib import closing, nullcontext
from pathlib import Path

import pytest

from krellbot.application.capture import CaptureService, capture_coverage
from krellbot.application.observation_store import ObservationStore
from krellbot.run.lock import TickLock
from tests.test_observation_capture import NOW, api, sample, watch

ARCHIVE = Path("markets") / "observations-v1.sqlite3"


def read(home, provider, key):
    return sample(key, NOW)


def crashed_copy(home, crashed):
    """Copy the archive mid-commit: partly written pages and a hot journal, as a crash leaves them."""
    archive = home / ARCHIVE
    watch(crashed)
    with closing(sqlite3.connect(archive, isolation_level=None)) as writer:
        writer.execute("PRAGMA cache_size=1")
        writer.execute("BEGIN IMMEDIATE")
        writer.executemany(
            "INSERT INTO observation_v1 VALUES (?,?,?,?,?,?,?,?,?)",
            [
                ("kalshi", "KX-0", n, NOW + n, NOW + n, None, None, None, '{"pad":"%s"}' % ("x" * 4000))
                for n in range(2, 52)
            ],
        )
        for name in (archive.name, archive.name + "-journal"):
            (crashed / "markets" / name).write_bytes((archive.parent / name).read_bytes())
        writer.execute("ROLLBACK")
    journal = crashed / "markets" / (archive.name + "-journal")
    # Only a journal with a header makes SQLite roll it back.
    assert journal.read_bytes()[:1] not in (b"", b"\0")
    return journal


def test_next_capture_rolls_back_a_crashed_write_and_resumes_the_sequence(tmp_path):
    watch(tmp_path)
    clock = NOW

    def read(home, provider, key):
        return sample(key, clock)

    assert CaptureService(tmp_path, reader=read, clock_ms=lambda: clock).run_once({"kalshi": 1})["captured"] == 1
    crashed = tmp_path / "crashed"
    journal = crashed_copy(tmp_path, crashed)
    clock += 15_000
    assert CaptureService(crashed, reader=read, clock_ms=lambda: clock).run_once({"kalshi": 1})["captured"] == 1
    assert not journal.exists()
    rows = ObservationStore(crashed).history("kalshi", "KX-0")
    assert [(row["sequence"], row["observed_ms"]) for row in rows] == [(1, NOW), (2, clock)]
    (item,) = capture_coverage(crashed)["items"]
    assert item["latest"]["sequence"] == 2


def test_interrupted_first_creation_never_leaves_an_archive_that_later_passes_refuse(tmp_path, monkeypatch):
    watch(tmp_path)

    class PowerLoss(sqlite3.Connection):
        def execute(self, sql, *args):
            if sql.lstrip().upper().startswith("CREATE"):
                raise OSError("power lost while the archive was being created")
            return super().execute(sql, *args)

    connect = sqlite3.connect
    with monkeypatch.context() as patch:
        patch.setattr(sqlite3, "connect", lambda *args, **kwargs: connect(*args, factory=PowerLoss, **kwargs))
        with pytest.raises(OSError):
            CaptureService(tmp_path, reader=read, clock_ms=lambda: NOW)
    assert not (tmp_path / ARCHIVE).exists()
    assert CaptureService(tmp_path, reader=read, clock_ms=lambda: NOW).run_once({"kalshi": 1})["captured"] == 1
    (row,) = ObservationStore(tmp_path).history("kalshi", "KX-0")
    assert row["sequence"] == 1 and row["gap"] is None


def test_temporary_files_left_by_a_crash_do_not_block_creation(tmp_path):
    watch(tmp_path)
    names = ("observations-v1.sqlite3.tmp", "observations-v1.sqlite3.x.tmp", "observations-v1.sqlite3.x.tmp-journal")
    leftovers = [tmp_path / "markets" / name for name in names]
    for leftover in leftovers:
        leftover.write_bytes(b"\xd9 partial")
    assert CaptureService(tmp_path, reader=read, clock_ms=lambda: NOW).run_once({"kalshi": 1})["captured"] == 1
    assert [leftover.read_bytes() for leftover in leftovers] == [b"\xd9 partial"] * 3
    (row,) = ObservationStore(tmp_path).history("kalshi", "KX-0")
    assert row["sequence"] == 1


def test_creation_never_replaces_a_file_another_writer_put_at_the_archive_path(tmp_path, monkeypatch):
    archive = tmp_path / ARCHIVE

    def after_a_rival(publish):
        def publish_late(source, destination, *args, **kwargs):
            Path(destination).write_bytes(b"")
            return publish(source, destination, *args, **kwargs)

        return publish_late

    monkeypatch.setattr(os, "link", after_a_rival(os.link))
    monkeypatch.setattr(os, "rename", after_a_rival(os.rename))
    with pytest.raises(sqlite3.Error):
        ObservationStore(tmp_path)
    assert archive.read_bytes() == b""
    assert [path.name for path in archive.parent.iterdir()] == [archive.name]


def test_an_archive_removed_before_a_pass_reads_it_is_never_recreated_empty(tmp_path):
    watch(tmp_path)
    archive = tmp_path / ARCHIVE
    CaptureService(tmp_path, reader=read, clock_ms=lambda: NOW).run_once({"kalshi": 1})
    service = CaptureService(tmp_path, reader=read, clock_ms=lambda: NOW + 15_000)
    archive.unlink()
    with pytest.raises(sqlite3.Error):
        service.run_once({"kalshi": 1})
    assert not archive.exists()
    # The next pass starts a new archive instead of refusing an empty one forever.
    assert CaptureService(tmp_path, reader=read, clock_ms=lambda: NOW + 30_000).run_once({"kalshi": 1})["captured"] == 1


def test_a_storage_failure_stops_the_pass_and_never_recreates_the_archive(tmp_path):
    watch(tmp_path, 2)
    archive = tmp_path / ARCHIVE
    CaptureService(tmp_path, reader=read, clock_ms=lambda: NOW).run_once({"kalshi": 0})
    calls = []

    def vanishing(home, provider, key):
        calls.append(key)
        archive.unlink()
        return sample(key, NOW)

    with pytest.raises(sqlite3.Error):
        CaptureService(tmp_path, reader=vanishing, clock_ms=lambda: NOW).run_once({"kalshi": 2})
    assert calls == ["KX-0"] and not archive.exists()


def test_status_reads_never_create_or_write_the_archive(tmp_path):
    watch(tmp_path)
    status, _, body = api(tmp_path).get()
    assert status == 200 and body["items"][0]["latest"] is None
    assert not (tmp_path / ARCHIVE).exists()
    CaptureService(tmp_path, reader=read, clock_ms=lambda: NOW).run_once({"kalshi": 1})
    crashed = tmp_path / "crashed"
    journal = crashed_copy(tmp_path, crashed)
    before = (crashed / ARCHIVE).read_bytes()
    # A read-only check cannot roll back the interrupted commit; the next capture pass does.
    assert api(crashed).get()[0] == 503
    assert journal.exists() and (crashed / ARCHIVE).read_bytes() == before


@pytest.mark.parametrize("rival", [False, True])
def test_a_drive_without_hard_links_still_gets_an_archive_and_never_loses_a_rivals(tmp_path, monkeypatch, rival):
    watch(tmp_path)
    archive = tmp_path / ARCHIVE

    def unsupported(source, target):
        if rival:
            Path(target).write_bytes(b"another writer's file")
        raise PermissionError(errno.EPERM, "Operation not permitted")

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(os, "link", unsupported, raising=False)
    if rival:
        with pytest.raises(sqlite3.DatabaseError):
            CaptureService(tmp_path, reader=read, clock_ms=lambda: NOW)
        assert archive.read_bytes() == b"another writer's file"
    else:
        assert CaptureService(tmp_path, reader=read, clock_ms=lambda: NOW).run_once({"kalshi": 1})["captured"] == 1
    assert not list(archive.parent.glob("*.tmp"))


@pytest.mark.parametrize("suffix", ["-journal", "-wal"])
def test_a_journal_left_beside_a_removed_archive_is_refused_and_kept(tmp_path, suffix):
    watch(tmp_path)
    CaptureService(tmp_path, reader=read, clock_ms=lambda: NOW).run_once({"kalshi": 1})
    crashed = tmp_path / "crashed"
    journal = crashed_copy(tmp_path, crashed)
    # After the crash the user removes only the archive.
    (crashed / ARCHIVE).unlink()
    data = journal.read_bytes()
    journal.unlink()
    left = crashed / "markets" / (ARCHIVE.name + suffix)
    left.write_bytes(data)
    status, _, body = api(crashed, transport=object()).post(b'{"kalshi":1}')
    assert status == 503 and body["error"]["code"] == "capture_unavailable"
    assert left.read_bytes() == data
    assert sorted(path.name for path in left.parent.iterdir()) == [left.name, "watchlist-v1.json"]
    left.rename(tmp_path / left.name)
    assert CaptureService(crashed, reader=read, clock_ms=lambda: NOW).run_once({"kalshi": 1})["captured"] == 1
    (row,) = ObservationStore(crashed).history("kalshi", "KX-0")
    assert row["sequence"] == 1


@pytest.mark.parametrize("creating", [False, True])
def test_a_late_creator_uses_a_rivals_archive_even_mid_write(tmp_path, monkeypatch, creating):
    watch(tmp_path)
    archive = tmp_path / ARCHIVE
    CaptureService(tmp_path, reader=read, clock_ms=lambda: NOW).run_once({"kalshi": 1})
    # This creator found no archive. Since then a rival made one and is writing to it,
    # while another creator may still hold the creation lock.
    monkeypatch.setattr(ObservationStore, "exists", staticmethod(lambda home: False))
    lock = TickLock(tmp_path, "observation-archive") if creating else nullcontext(True)
    with closing(sqlite3.connect(archive, isolation_level=None)) as rival, lock as acquired:
        assert acquired
        rival.execute("BEGIN IMMEDIATE")
        rival.execute(
            "INSERT INTO observation_v1 VALUES ('kalshi','KX-0',2,?,?,NULL,NULL,'read_failed',NULL)", (NOW + 1, NOW + 2)
        )
        assert (archive.parent / (archive.name + "-journal")).exists()
        store = ObservationStore(tmp_path)
        rival.execute("COMMIT")
    assert [(row["sequence"], row["gap"]) for row in store.history("kalshi", "KX-0")] == [(1, None), (2, "read_failed")]


def test_a_creator_whose_link_fails_never_replaces_a_rivals_archive(tmp_path, monkeypatch):
    watch(tmp_path)
    link, rename = os.link, os.rename
    links, rivals = [], []

    def full_once(source, target):
        links.append(target)
        if len(links) == 1:
            raise OSError(errno.ENOSPC, "No space left on device")
        return link(source, target)

    def rename_after_a_rival(source, target):
        # A rival first pass, whose link works, starts while this creator falls back.
        try:
            rivals.append(CaptureService(tmp_path, reader=read, clock_ms=lambda: NOW).run_once({"kalshi": 1}))
        except BlockingIOError:
            rivals.append("busy")
        return rename(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(sys, "platform", "linux")
        patch.setattr(os, "link", full_once, raising=False)
        patch.setattr(os, "rename", rename_after_a_rival)
        ObservationStore(tmp_path)
    assert rivals == ["busy"]
    assert CaptureService(tmp_path, reader=read, clock_ms=lambda: NOW).run_once({"kalshi": 1})["captured"] == 1
    (row,) = ObservationStore(tmp_path).history("kalshi", "KX-0")
    assert row["sequence"] == 1


def test_no_archive_is_created_while_another_creator_holds_the_lock(tmp_path):
    watch(tmp_path)
    with TickLock(tmp_path, "observation-archive") as acquired:
        assert acquired
        with pytest.raises(BlockingIOError):
            CaptureService(tmp_path, reader=read, clock_ms=lambda: NOW)
    assert sorted(path.name for path in (tmp_path / "markets").iterdir()) == ["watchlist-v1.json"]
    assert CaptureService(tmp_path, reader=read, clock_ms=lambda: NOW).run_once({"kalshi": 1})["captured"] == 1


def test_a_dangling_link_at_the_archive_path_is_refused_not_read_as_empty(tmp_path):
    watch(tmp_path)
    archive, moved = tmp_path / ARCHIVE, tmp_path / "moved.sqlite3"
    archive.symlink_to(moved)
    client = api(tmp_path, transport=object())
    for status, _, body in (client.get(), client.post(b'{"kalshi":1}')):
        assert status == 503 and body["error"]["code"] == "capture_unavailable"
    assert archive.is_symlink() and not moved.exists()
