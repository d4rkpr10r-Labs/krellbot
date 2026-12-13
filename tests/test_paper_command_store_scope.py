"""A paper close or explicit paper reconcile finishes all of its own SQLite work."""

import gc
import sqlite3
from contextlib import closing

import pytest

from krellbot import run
from krellbot.storage.database import OperationalStore, tick_store_scope
from tests import test_unresolved_intents_are_recovered_from_evidence as recovery
from tests.test_close_position_sells_only_owned_qty import _PaperMarket


@pytest.mark.parametrize("command", ["close", "reconcile"])
@pytest.mark.parametrize("interrupted", [False, True])
def test_paper_commands_close_only_owned_handles(home, monkeypatch, command, interrupted):
    if command == "close":
        market = _PaperMarket(home)
    else:
        recovery._arm(home)
        with tick_store_scope():
            coid = recovery._crash(home=home, venue_obj=recovery._paper(home, recovery.BARS))

    def interrupt(*args, **kwargs):
        raise RuntimeError("interrupted")

    if interrupted:
        if command == "close":
            monkeypatch.setattr(run, "_record_tick", interrupt)
        else:
            monkeypatch.setattr(recovery.kb_obligations, "record_resolution", interrupt)

    preexisting = OperationalStore(home / "ops.sqlite")
    original = OperationalStore.connect
    opened = set()

    def track(store):
        connection = original(store)
        if store is not preexisting:
            opened.add(connection)
        return connection

    def apply():
        if command == "close":
            assert market.close().code == "position_closed"
        else:
            assert (
                run.reconcile_intents(venue="kraken", venue_obj=recovery._paper(home, recovery.BARS), home=home)
                == "done"
            )
            assert len(recovery._reconciled(home, coid)) == 1

    monkeypatch.setattr(OperationalStore, "connect", track)
    with closing(preexisting.connect()) as caller:
        if interrupted:
            with pytest.raises(RuntimeError, match="interrupted"):
                apply()
        else:
            apply()
        assert opened
        for connection in opened:
            with pytest.raises(sqlite3.ProgrammingError, match="closed"):
                connection.execute("SELECT 1")
        assert caller.execute("SELECT 1").fetchone()[0] == 1
    assert not (home / "ops.sqlite-wal").exists()
    contents = (home / "ops.sqlite").read_bytes()
    gc.collect()
    assert (home / "ops.sqlite").read_bytes() == contents


def test_closed_arm_is_rechecked_under_lock_before_selecting_cleanup(home, monkeypatch):
    """An arm removed after input validation no longer owns the command's storage."""
    paper = _PaperMarket(home)
    config = run.kb_config.load_config(home)
    reads = iter([config, run.kb_config.Config()])
    monkeypatch.setattr(run.kb_config, "load_config", lambda _: next(reads))
    calls = []

    def record():
        calls.append("paper")
        return tick_store_scope()

    monkeypatch.setattr(run, "tick_store_scope", record)
    assert paper.close().code == "not_armed"
    assert not calls and not paper.opened
