"""The entry freeze is ordered with commits across processes, including restarts."""

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from functools import partial

import pytest

from krellbot.application import live_gate as gate
from tests.test_markets_read_api import HOST, call, session
from tests.test_ns06_api import _build_app


def test_read_requires_session_and_does_not_disclose_operator_reason(tmp_path):
    path = "/api/v1/operations/entry-freeze"
    app = _build_app(tmp_path)
    assert call(app, path, [HOST])[0] == 403
    headers = session(app)
    assert call(app, path, headers)[2] == {"schema_version": "1", "generation": 0, "engaged": False}
    gate.engage_kill(tmp_path, reason="private", now=123)
    status, _, body = call(app, path, headers)
    assert status == 200
    assert body == {"schema_version": "1", "generation": 1, "engaged": True}


def test_concurrent_freezes_and_restart_are_monotonic(tmp_path, monkeypatch):
    # Exercise every durable transition even when Windows CI takes longer to
    # flush contending writes. The separate busy-lock test covers denial.
    wait_for_writes = 30
    monkeypatch.setattr(gate, "home_file_lock", partial(gate.home_file_lock, timeout=wait_for_writes))

    def engage(index):
        gate.engage_kill(tmp_path, reason="pause", now=index)

    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(engage, range(12)))
    code = """
import sys
from functools import partial
from pathlib import Path
from krellbot.application import live_gate as gate
home = Path(sys.argv[1])
gate.home_file_lock = partial(gate.home_file_lock, timeout=int(sys.argv[2]))
for _ in range(4):
    gate.engage_kill(home, reason="other process", now=42)
"""
    with ThreadPoolExecutor(max_workers=3) as pool:
        children = [
            pool.submit(
                subprocess.run,
                [sys.executable, "-c", code, str(tmp_path), str(wait_for_writes)],
                check=True,
                env=os.environ.copy(),
                timeout=60,
            )
            for _ in range(3)
        ]
        for child in children:
            child.result()
    assert gate.freeze_state(tmp_path).generation == 24
    gate.release_kill(tmp_path)
    assert gate.freeze_state(tmp_path) == gate.FreezeState(25, False)
    with pytest.raises(gate.EntryFrozen), gate.entry_commit(tmp_path, 0):
        pytest.fail("an intent born before a freeze cannot commit after release")
    with gate.entry_commit(tmp_path, 25):
        pass


def test_busy_freeze_lock_refuses_writes_and_entries(tmp_path, monkeypatch):
    lock = gate.home_file_lock
    monkeypatch.setattr(gate, "home_file_lock", partial(lock, timeout=0))

    with lock(tmp_path, gate._ENTRY_LOCK) as acquired:
        assert acquired
        with pytest.raises(gate.EntryFrozen, match="freeze_lock_busy"):
            gate.engage_kill(tmp_path, reason="busy", now=42)
        with pytest.raises(gate.EntryFrozen, match="freeze_lock_busy"):
            gate.release_kill(tmp_path)
        with pytest.raises(gate.EntryFrozen), gate.entry_commit(tmp_path, 0):
            pytest.fail("a busy freeze lock cannot admit new entries")
        assert gate.freeze_state(tmp_path) == gate.FreezeState(0, False)

    gate.engage_kill(tmp_path, reason="released", now=42)
    assert gate.freeze_state(tmp_path) == gate.FreezeState(1, True)


def test_legacy_kill_is_enforced_and_corruption_fails_closed(tmp_path):
    path = gate.kill_path(tmp_path)
    path.parent.mkdir()
    path.write_text(json.dumps({"engaged": True, "reason": "legacy", "engaged_at": 0}))
    assert gate.freeze_state(tmp_path).engaged
    gate.release_kill(tmp_path)
    assert gate.freeze_state(tmp_path) == gate.FreezeState(1, False)
    (path.parent / "entry-freeze.json").write_text('{"generation":false,"engaged":false}')
    assert gate.freeze_state(tmp_path) == gate.FreezeState(None, True)
    assert gate.kill_state(tmp_path).engaged
    with pytest.raises(gate.EntryFrozen), gate.entry_commit(tmp_path, 1):
        pytest.fail("unknown generation must block entries")


def test_committed_entry_wins_when_freeze_waits_for_lock(tmp_path):
    from threading import Event

    started = Event()

    def freeze():
        started.set()
        gate.engage_kill(tmp_path, reason="concurrent", now=12)

    with ThreadPoolExecutor(max_workers=1) as pool:
        with gate.entry_commit(tmp_path, 0):
            other = pool.submit(freeze)
            assert started.wait(5)
            assert not other.done()
        other.result()
    assert gate.freeze_state(tmp_path) == gate.FreezeState(1, True)
    with pytest.raises(gate.EntryFrozen), gate.entry_commit(tmp_path, 1):
        pytest.fail("engaged generation cannot enter")


def test_interrupted_transition_never_opens_a_gate(tmp_path, monkeypatch):
    original = gate.atomic_write

    def fail_sidecar(path, *args, **kwargs):
        if path.name == "entry-freeze.json":
            raise OSError("disk failure")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(gate, "atomic_write", fail_sidecar)
    with pytest.raises(OSError, match="disk failure"):
        gate.engage_kill(tmp_path, reason="pause", now=12)
    assert gate.freeze_state(tmp_path).engaged
    with pytest.raises(OSError, match="disk failure"):
        gate.release_kill(tmp_path)
    assert gate.freeze_state(tmp_path).engaged
    monkeypatch.setattr(gate, "atomic_write", original)
    gate.release_kill(tmp_path)
    assert gate.freeze_state(tmp_path) == gate.FreezeState(1, False)
