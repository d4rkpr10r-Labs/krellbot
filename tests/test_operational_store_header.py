"""Opening an existing store must not copy a growing ledger just to identify SQLite."""

from contextlib import closing
from pathlib import Path

import pytest

from krellbot.storage.database import OperationalStore, StoreCorrupt


def test_reopening_a_large_store_reads_only_the_header_before_sqlite(home, monkeypatch):
    path = home / "ops.sqlite"
    with closing(OperationalStore(path).connect()) as conn:
        conn.execute("INSERT INTO ledger (kind, payload) VALUES ('intent', 'saved')")
        conn.execute("CREATE TABLE history (data BLOB)")
        conn.execute("INSERT INTO history VALUES (zeroblob(1048576))")
    assert path.stat().st_size > 1048576

    opened = Path.open
    reads = []

    def measure(target, *args, **kwargs):
        stream = opened(target, *args, **kwargs)
        if target == path:
            original = stream.read

            def read(*args, **kwargs):
                data = original(*args, **kwargs)
                reads.append(len(data))
                return data

            stream.read = read
        return stream

    monkeypatch.setattr(Path, "open", measure)
    store = OperationalStore(path)
    with closing(store.connect()) as conn:
        assert store.read_ledger() == [(1, "intent", "saved")]
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert reads == [16]


@pytest.mark.parametrize("exists", [False, True])
def test_missing_and_empty_stores_still_initialize(home, exists):
    path = home / "ops.sqlite"
    if exists:
        path.touch()
    store = OperationalStore(path)
    with closing(store.connect()):
        assert store.read_ledger() == []


@pytest.mark.parametrize("bad", [b"SQLite format 3", b"SQLite format 3X", b"x" * 4096])
def test_short_or_unrecognized_header_is_refused_without_mutating_the_file(home, bad):
    path = home / "ops.sqlite"
    path.write_bytes(bad)
    with pytest.raises(StoreCorrupt, match="database header is not sqlite"):
        OperationalStore(path).connect()
    assert path.read_bytes() == bad


def test_valid_header_does_not_override_sqlite_corruption_checks(home):
    path = home / "ops.sqlite"
    path.write_bytes(b"SQLite format 3\x00" + b"x" * 496)
    with pytest.raises(StoreCorrupt):
        OperationalStore(path).connect()


def test_existing_database_does_not_repeat_directory_creation(home, monkeypatch):
    path = home / "nested" / "ops.sqlite"
    with closing(OperationalStore(path).connect()):
        assert path.is_file()

    attempts = []
    mkdir = Path.mkdir

    def measure(target, *args, **kwargs):
        if target == path.parent:
            attempts.append(target)
        return mkdir(target, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", measure)
    with closing(OperationalStore(path).connect()):
        assert attempts == []
