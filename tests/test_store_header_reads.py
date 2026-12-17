"""Opening an existing ledger must not copy the ledger into Python."""

from pathlib import Path

import pytest

from krellbot.storage.database import OperationalStore, StoreCorrupt, tick_store_scope


def test_reopen_reads_only_sqlite_header(tmp_path, monkeypatch):
    path = tmp_path / "ops.sqlite"
    with tick_store_scope(), OperationalStore(path).transaction() as db:
        db.execute("INSERT INTO ledger(kind, payload) VALUES ('example', ?)", ("x" * 65536,))
    assert path.stat().st_size > 65536
    original = Path.open
    reads = []

    def watch(file, *args, **kwargs):
        stream = original(file, *args, **kwargs)
        if file == path and stream.mode == "rb":
            read = stream.read

            def record(size=-1):
                data = read(size)
                reads.append(len(data))
                return data

            stream.read = record
        return stream

    monkeypatch.setattr(Path, "open", watch)
    with tick_store_scope():
        assert OperationalStore(path).read_ledger() == [(1, "example", "x" * 65536)]
    assert reads == [16]


@pytest.mark.parametrize("header", [b"S", b"SQLite format 3", b"SQLite format 3!"])
def test_reopen_refuses_partial_or_wrong_signature_before_writing(tmp_path, header):
    path = tmp_path / "ops.sqlite"
    path.write_bytes(header)
    with pytest.raises(StoreCorrupt, match="header"):
        OperationalStore(path).connect()
    assert path.read_bytes() == header
