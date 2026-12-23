"""Stop comparisons must not inherit delayed SQLite cleanup from earlier ticks."""

import gc
import sqlite3
from contextlib import closing

import pytest

from krellbot.storage.database import OperationalStore
from tests.test_paper_vs_replay_attribution import (
    J10_ROWS,
    _build_app,
    _eth_engine_run,
    _get,
    _session,
    _store_dataset,
    _tree,
)
from tests.test_spot_stop_variants import URL


def test_stop_variants_stay_read_only_when_tick_connections_are_collected(home, fresh_keyring, monkeypatch):
    # Hold each handle until after tick returns. Incidental collection must not
    # determine whether the final writer checkpoints inside a later comparison.
    handles = []
    connect = OperationalStore.connect
    with closing(OperationalStore(home / "ops.sqlite").connect()) as outside:

        def track(store):
            connection = connect(store)
            if connection is not outside:
                handles.append(connection)
            return connection

        with monkeypatch.context() as patch:
            patch.setattr(OperationalStore, "connect", track)
            _eth_engine_run(home)
        assert handles
        for handle in handles:
            with pytest.raises(sqlite3.ProgrammingError, match="closed"):
                handle.execute("SELECT 1")
        assert outside.execute("SELECT 1").fetchone()[0] == 1

    _store_dataset(home, J10_ROWS)
    app = _build_app(home)
    session = _session(app)
    before = _tree(home)
    handles.clear()
    gc.collect()
    for model in ("static_v1", "ratcheted_v1"):
        assert _get(app, URL + model, session=session)[0] == 200
        assert _tree(home) == before


def test_both_variants_leave_another_writers_wal_intact(home, fresh_keyring, monkeypatch):
    with closing(sqlite3.connect(home / "ops.sqlite")) as writer:
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("SELECT * FROM sqlite_master").fetchall()
        _eth_engine_run(home)
        _store_dataset(home, J10_ROWS)
        app = _build_app(home)
        session = _session(app)
        before = _tree(home)
        assert (home / "ops.sqlite-wal").stat().st_size > 0
        monkeypatch.setattr(sqlite3, "connect", lambda *_a, **_kw: pytest.fail("variant opened SQLite"))
        for model in ("static_v1", "ratcheted_v1"):
            assert _get(app, URL + model, session=session)[0] == 200
            gc.collect()
            assert _tree(home) == before
            assert writer.execute("SELECT 1").fetchone()[0] == 1
