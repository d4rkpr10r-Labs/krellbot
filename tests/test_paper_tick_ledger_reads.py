"""One paper tick may reuse a database handle, never a ledger snapshot."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from krellbot.execution.obligations import read_obligations
from krellbot.run import tick
from krellbot.storage.database import OperationalStore, StoreBusy, tick_store_scope
from tests.test_m3_out_store_faults import _arm_paper, _entry_signal_candles, _FakeVenue, _write_pack
from tests.test_paper_vs_replay_attribution import J10_ROWS, _eth_engine_run


def test_preflight_serves_repeat_reads_without_skipping_queries(home, monkeypatch, fresh_keyring):
    connect = sqlite3.connect
    opened = []
    headers = []
    statements = []

    def track(path, *args, **kwargs):
        conn = connect(path, *args, **kwargs)
        if Path(path).name == "ops.sqlite":
            opened.append(conn)
            conn.set_trace_callback(statements.append)
        elif kwargs.get("uri") and "ops.sqlite?" in str(path):
            headers.append(conn)
        return conn

    monkeypatch.setattr(sqlite3, "connect", track)
    _eth_engine_run(home)
    assert sum(sql.startswith("SELECT id, kind, payload FROM ledger") for sql in statements) >= 4 * len(J10_ROWS)
    assert statements.count("BEGIN IMMEDIATE") >= 12
    assert statements.count("BEGIN IMMEDIATE") == statements.count("COMMIT")
    # One preflight per bar plus room for independent writes and changed stores.
    assert len(opened) <= 2 * len(J10_ROWS)
    if os.name == "nt":
        assert not headers
    else:
        assert len(J10_ROWS) <= len(headers) <= 4 * len(J10_ROWS)
    for conn in [*opened, *headers]:
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            conn.execute("SELECT 1")


def _publish(path):
    with OperationalStore(path).transaction() as conn:
        conn.execute("INSERT INTO ledger(kind,payload) VALUES('outbox',?)", ('{"coid":"pending","sent":false}',))


def test_second_snapshot_callback_can_hold_entry(home):
    pack_id = "pending-in-snapshot"
    _arm_paper(home, _write_pack(home, pack_id), pack_id=pack_id)
    path = home / "ops.sqlite"
    with tick_store_scope():
        OperationalStore(path).connect()

    class Venue(_FakeVenue):
        calls = 0

        def snapshot(self):
            self.calls += 1
            if self.calls == 2:
                _publish(path)
            return super().snapshot()

    venue = Venue()
    tick(venue="kraken", venue_obj=venue, reader=lambda *_: _entry_signal_candles(), home=home)
    assert venue.calls >= 2
    assert not venue.place_calls
    assert read_obligations(home).blocks_entries(venue="kraken", mode="paper")


@pytest.fixture()
def reader(home):
    from krellbot.storage.paper_reader import PaperTickReader

    path = home / "ops.sqlite"
    with tick_store_scope():
        OperationalStore(path).connect()
    with tick_store_scope():
        yield PaperTickReader(path)


@pytest.mark.parametrize("filename", ["other.sqlite", "absent.sqlite"])
def test_read_refuses_wrong_home_and_vanished_or_replaced_file(home, reader, monkeypatch, filename):
    path = home / "ops.sqlite"
    assert not read_obligations(home / "other", paper_reader=reader).available
    # Windows disallows replacing an open SQLite file. Redirect the lookup
    # instead, keeping the handle alive and the replacement a valid database.
    other = home / "other.sqlite"
    with tick_store_scope():
        OperationalStore(other).connect()
    original = Path.open
    original_stat = Path.stat
    target = home / filename
    monkeypatch.setattr(Path, "open", lambda self, *a, **kw: original(target if self == path else self, *a, **kw))
    monkeypatch.setattr(Path, "stat", lambda self, *a, **kw: original_stat(target if self == path else self, *a, **kw))
    assert not read_obligations(home, paper_reader=reader).available
    assert not (home / "absent.sqlite").exists()


def test_read_refuses_damaged_header_after_preflight(home, reader):
    path = home / "ops.sqlite"
    with path.open("r+b") as db:
        db.write(b"NOT a SQLite DB!")
    view = read_obligations(home, paper_reader=reader)
    assert not view.available and view.error_code == "store_corrupt"
    assert view.blocks_entries(venue="kraken", mode="paper")


def test_open_read_transaction_does_not_hide_new_commits(home, reader):
    path = home / "ops.sqlite"
    conn = reader.for_path(path).connect()
    conn.execute("BEGIN")
    conn.execute("SELECT * FROM ledger").fetchall()
    _publish(path)
    view = read_obligations(home, paper_reader=reader)
    assert view.blocks_entries(venue="kraken", mode="paper")
    assert conn.in_transaction
    conn.rollback()
    refreshed = read_obligations(home, paper_reader=reader)
    assert [intent.coid for intent in refreshed.unresolved] == ["pending"]


def test_read_failure_after_preflight_still_holds_entries(home, reader, monkeypatch):
    def refuse(self):
        raise StoreBusy("reader busy")

    monkeypatch.setattr(OperationalStore, "connect", refuse)
    view = read_obligations(home, paper_reader=reader)
    assert not view.available and view.error_code == "store_busy"
    assert view.blocks_entries(venue="kraken", mode="paper")


def test_unchanged_metadata_cannot_hide_a_committed_intent(home, reader, monkeypatch):
    from krellbot.storage import paper_reader

    path = home / "ops.sqlite"
    monkeypatch.setattr(paper_reader, "_stamp", lambda _: (0, 0, 0))
    before = reader.for_path(path).connect()
    assert not read_obligations(home, paper_reader=reader).unresolved
    _publish(path)
    assert reader.for_path(path).connect() is before
    view = read_obligations(home, paper_reader=reader)
    assert [intent.coid for intent in view.unresolved] == ["pending"]


def test_post_snapshot_store_fault_returns_refusal_and_never_sends(home, capsys):
    pack_id = "damaged-in-snapshot"
    _arm_paper(home, _write_pack(home, pack_id), pack_id=pack_id)
    path = home / "ops.sqlite"
    with tick_store_scope():
        OperationalStore(path).connect()

    class Venue(_FakeVenue):
        calls = 0

        def snapshot(self):
            self.calls += 1
            if self.calls == 2:
                with path.open("r+b") as file:
                    file.write(b"NOT a SQLite DB!")
            return super().snapshot()

    venue = Venue()
    result = tick(venue="kraken", venue_obj=venue, reader=lambda *_: _entry_signal_candles(), home=home)
    assert venue.calls >= 2
    assert not venue.place_calls
    assert result == 1
    assert "store refused: store_corrupt" in capsys.readouterr().out


def test_live_capable_build_does_not_borrow_paper_reader(home, monkeypatch, live_capable_release):
    pack_id = "isolated-read"
    _arm_paper(home, _write_pack(home, pack_id), pack_id=pack_id)

    def unexpected(_path):
        raise AssertionError("paper preflight handle borrowed outside a paper-only build")

    monkeypatch.setattr("krellbot.run.PaperTickReader", unexpected)
    assert tick(venue="kraken", venue_obj=_FakeVenue(), reader=lambda *_: [], home=home) == 0


@pytest.mark.parametrize("affected", ["ops.sqlite", "ops.sqlite-wal"])
def test_initial_tick_refuses_truncated_database_or_missing_wal(home, monkeypatch, affected):
    from krellbot.storage.paper_reader import PaperTickReader

    with tick_store_scope():
        source = PaperTickReader(home / "ops.sqlite")
        original = Path.stat

        def altered(path, *args, **kwargs):
            info = original(path, *args, **kwargs)
            if path.name != affected:
                return info
            if affected.endswith("-wal"):
                raise FileNotFoundError
            fields = list(info)
            fields[6] = 0
            return os.stat_result(fields)

        monkeypatch.setattr(Path, "stat", altered)
        view = read_obligations(home, paper_reader=source)
        assert not view.available
        assert view.blocks_entries(venue="kraken", mode="paper")


@pytest.mark.parametrize("platform", ["posix", "nt"])
def test_unchanged_read_rechecks_header_only_where_closing_raw_handles_is_safe(home, monkeypatch, platform):
    from krellbot.storage import paper_reader

    path = home / "ops.sqlite"
    original = Path.open
    opens = []

    def record(target, *args, **kwargs):
        if target == path:
            opens.append((args, kwargs))
        return original(target, *args, **kwargs)

    monkeypatch.setattr(paper_reader, "os", SimpleNamespace(name=platform, path=os.path))
    with tick_store_scope():
        OperationalStore(path).connect()
    with tick_store_scope():
        source = paper_reader.PaperTickReader(path)
        monkeypatch.setattr(Path, "open", record)
        assert read_obligations(home, paper_reader=source).available
    assert opens == ([(("rb",), {"buffering": 0})] if platform == "nt" else [])


def test_same_timestamp_does_not_hide_a_corrupt_header(home, reader, monkeypatch):
    from krellbot.storage import paper_reader

    monkeypatch.setattr(paper_reader, "_stamp", lambda _: (0, 0, 0))
    with (home / "ops.sqlite").open("r+b") as stream:
        stream.write(b"NOT a SQLite DB!")
    view = read_obligations(home, paper_reader=reader)
    assert not view.available and view.error_code == "store_corrupt"


@pytest.mark.parametrize("fault", ["header", "callback", "none"])
def test_posix_header_probe_never_opens_a_raw_handle_or_leaks_even_on_error(home, monkeypatch, fault):
    from krellbot.storage import paper_reader
    from krellbot.storage.database import StoreCorrupt

    path = home / "ops.sqlite"
    with tick_store_scope():
        OperationalStore(path).connect()
    if fault == "header":
        path.write_bytes(b"NOT a SQLite DB!")
    probes = []
    statements = []
    original, connect = Path.open, sqlite3.connect

    def watch_raw(target, *args, **kwargs):
        assert target != path, "a raw file close can drop another SQLite connection's locks"
        return original(target, *args, **kwargs)

    class Probe(sqlite3.Connection):
        def execute(self, sql, parameters=()):
            # A damaged header can abort preparation before a trace fires.
            statements.append(sql)
            return super().execute(sql, parameters)

    def track(target, *args, **kwargs):
        if kwargs.get("uri"):
            kwargs["factory"] = Probe
        conn = connect(target, *args, **kwargs)
        if kwargs.get("uri"):
            probes.append(conn)
            assert "mode=ro" in target and "immutable=1" in target
        return conn

    monkeypatch.setattr(paper_reader, "os", SimpleNamespace(name="posix", path=os.path))
    monkeypatch.setattr(Path, "open", watch_raw)
    monkeypatch.setattr(sqlite3, "connect", track)
    if fault == "header":
        with pytest.raises(StoreCorrupt), tick_store_scope():
            paper_reader.PaperTickReader(path)
        assert len(probes) == 1
    else:
        try:
            with tick_store_scope():
                source = paper_reader.PaperTickReader(path)
                conn = source.for_path(path).connect()
                assert len(probes) == 2
                for probe in probes:
                    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
                        sqlite3.Connection.execute(probe, "SELECT 1")
                if fault == "callback":
                    raise RuntimeError("callback interrupted")
        except RuntimeError as exc:
            assert fault == "callback" and str(exc) == "callback interrupted"
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            conn.execute("SELECT 1")
    assert statements and statements == ["PRAGMA page_count"] * len(probes)
    for probe in probes:
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            sqlite3.Connection.execute(probe, "SELECT 1")


def _child_locks(path: Path) -> str:
    # SQLite's shared-byte range and WAL-index write lock. Only a different
    # process can tell whether a POSIX process-wide lock still exists.
    script = """
import errno, os, sys
for name, offset, length in ((sys.argv[1], 0x40000002, 510), (sys.argv[1] + "-shm", 120, 1)):
    with open(name, "r+b") as file:
        file.seek(offset)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, length)
            else:
                import fcntl
                fcntl.lockf(file, fcntl.LOCK_EX | fcntl.LOCK_NB, length, offset)
        except OSError as exc:
            if exc.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
                raise
            print("held")
        else:
            print("free")
"""
    return subprocess.check_output([sys.executable, "-I", "-c", script, str(path)], text=True).strip()


def test_external_writer_keeps_database_and_wal_locks_through_paper_teardown(home):
    from krellbot.storage.paper_reader import PaperTickReader

    path = home / "ops.sqlite"
    with tick_store_scope():
        OperationalStore(path).connect()
    with closing(sqlite3.connect(path, isolation_level=None)) as writer:
        writer.execute("BEGIN IMMEDIATE")
        assert _child_locks(path) == "held\nheld"
        with tick_store_scope():
            source = PaperTickReader(path)
            assert read_obligations(home, paper_reader=source).available
            # Exercise the independent fallback as well as the borrowed handle.
            source.for_path(path).connect().execute("BEGIN")
            assert read_obligations(home, paper_reader=source).available
            assert _child_locks(path) == "held\nheld"
        assert _child_locks(path) == "held\nheld"
        writer.rollback()
        assert _child_locks(path) == "held\nfree"
    path.with_name(path.name + "-shm").touch()
    assert _child_locks(path) == "free\nfree"


def test_posix_header_checks_empty_store_and_damage_hidden_by_valid_wal_page(home, monkeypatch):
    from krellbot.storage import paper_reader

    monkeypatch.setattr(paper_reader, "os", SimpleNamespace(name="posix", path=os.path))
    path = home / "ops.sqlite"
    path.touch()
    with tick_store_scope():
        source = paper_reader.PaperTickReader(path)
        assert read_obligations(home, paper_reader=source).available
        with closing(sqlite3.connect(path, isolation_level=None)) as other:
            other.execute("CREATE TABLE valid_wal_page_one (id INTEGER PRIMARY KEY)")
        with path.open("r+b") as db:
            db.write(b"NOT a SQLite DB!")
        view = read_obligations(home, paper_reader=source)
        assert not view.available and view.error_code == "store_corrupt"
