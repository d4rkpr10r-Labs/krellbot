"""Atomic first-open setup and read-only admission of current schemas."""

import sqlite3
from contextlib import closing

import pytest

from krellbot.storage.database import OperationalStore, StoreFull


def test_fresh_schema_and_version_share_one_commit(tmp_path, monkeypatch):
    statements = []
    connect = sqlite3.connect

    def traced(*args, **kwargs):
        conn = connect(*args, **kwargs)
        conn.set_trace_callback(statements.append)
        return conn

    monkeypatch.setattr(sqlite3, "connect", traced)
    with closing(OperationalStore(tmp_path / "ops.sqlite").connect()) as conn:
        assert not conn.in_transaction
        assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert conn.execute("SELECT version FROM schema_migrations").fetchone()[0] == 1
    writes = [
        sql.strip().split()[0] for sql in statements if sql.strip().startswith(("BEGIN", "CREATE", "INSERT", "COMMIT"))
    ]
    assert writes == ["BEGIN", "CREATE", "CREATE", "INSERT", "COMMIT"]
    assert not any("synchronous" in sql.lower() for sql in statements)


def test_failed_version_write_exposes_no_partial_schema_and_releases_writer(tmp_path, monkeypatch):
    path = tmp_path / "ops.sqlite"
    store = OperationalStore(path)

    class Full(sqlite3.Connection):
        def execute(self, sql, parameters=()):
            if sql.startswith("INSERT INTO schema_migrations"):
                raise sqlite3.OperationalError("database or disk is full")
            return super().execute(sql, parameters)

    with monkeypatch.context() as m:
        m.setattr(sqlite3, "connect", Full)
        with pytest.raises(StoreFull), store.transaction():
            pytest.fail("A failed migration must refuse the caller's write")
    with closing(sqlite3.connect(path)) as observer:
        assert observer.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == []
    with closing(store.connect()), store.transaction() as conn:
        assert conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == 1
        assert store.read_ledger() == []


def test_another_opener_can_finish_before_migration_takes_the_writer(tmp_path):
    path = tmp_path / "ops.sqlite"
    opened = []

    class Contender(sqlite3.Connection):
        def execute(self, sql, parameters=()):
            if sql == "BEGIN IMMEDIATE":
                with closing(OperationalStore(path).connect()) as other:
                    other.execute("INSERT INTO ledger (kind, payload) VALUES ('intent', 'first')")
                    opened.append(True)
            return super().execute(sql, parameters)

    with closing(sqlite3.connect(path, isolation_level=None, factory=Contender)) as waiting:
        waiting.execute("PRAGMA journal_mode=WAL")
        OperationalStore(path)._migrate(waiting)
        assert opened == [True]
        assert waiting.execute("SELECT version FROM schema_migrations").fetchall() == [(1,)]
        assert waiting.execute("SELECT payload FROM ledger").fetchall() == [("first",)]
        assert not waiting.in_transaction


def test_current_schema_stays_readable_during_an_uncommitted_write(tmp_path):
    path = tmp_path / "ops.sqlite"
    writer = OperationalStore(path)
    reader = OperationalStore(path)
    with closing(writer.connect()) as first:
        first.execute("INSERT INTO ledger (kind, payload) VALUES ('intent', 'first')")
        with writer.transaction() as db:
            db.execute("INSERT INTO ledger (kind, payload) VALUES ('intent', 'second')")
            with closing(reader.connect()) as second:
                assert not second.in_transaction
                assert reader.read_ledger() == [(1, "intent", "first")]


def test_current_schema_uses_sqlite_identifier_matching_before_taking_a_write_lock(tmp_path):
    path = tmp_path / "ops.sqlite"
    with closing(sqlite3.connect(path, isolation_level=None)) as writer:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("CREATE TABLE SCHEMA_MIGRATIONS (version INTEGER PRIMARY KEY)")
        writer.execute("INSERT INTO SCHEMA_MIGRATIONS VALUES (1)")
        writer.execute("CREATE TABLE ledger (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, payload TEXT NOT NULL)")
        writer.execute("BEGIN IMMEDIATE")
        reader = OperationalStore(path)
        with closing(reader.connect()):
            assert reader.read_ledger() == []
