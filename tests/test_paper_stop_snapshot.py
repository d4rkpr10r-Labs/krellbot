"""A background config read cannot keep the Windows stop command from publishing."""

import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from krellbot import config
from krellbot.application import paper
from tests.test_paper_command_receipts import SOL, _api, _command, _receipts, _record, _save


@pytest.mark.parametrize("snapshot", [config.load_config, paper._capital_config, paper._revision])
def test_stop_publishes_once_when_a_background_reader_arrives_at_replace(home, monkeypatch, snapshot):
    _save(home, _record())
    app, headers = _api(home)
    path = config.config_path(home)
    replace = os.replace
    path_open = Path.open
    attempted = threading.Event()
    opened = threading.Event()
    published = threading.Event()
    writer = threading.get_ident()
    readers = []
    lock = config._CONFIG_IO if os.name == "nt" else threading.RLock()

    class ObservedGuard:
        """Expose actual lock contention to the test without a scheduling sleep."""

        def __enter__(self):
            if not lock.acquire(blocking=False):
                attempted.set()
                lock.acquire()

        def __exit__(self, *_):
            lock.release()

    def read(target, *args, **kwargs):
        handle = path_open(target, *args, **kwargs)
        if target == path and threading.get_ident() != writer:
            opened.set()
            attempted.set()
            if not published.wait(5):
                handle.close()
                raise AssertionError("reader stranded")
        return handle

    def publish(source, target):
        if target != path:
            return replace(source, target)
        readers.append(pool.submit(snapshot, home))
        try:
            assert attempted.wait(5)
            if opened.is_set():
                # On Windows this ordinary read handle denies deletion.
                raise PermissionError("config.json is still open at replacement")
            return replace(source, target)
        finally:
            published.set()

    monkeypatch.setattr(config, "_CONFIG_IO", ObservedGuard(), raising=False)
    monkeypatch.setattr(Path, "open", read)
    monkeypatch.setattr(os, "replace", publish)
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = _command(app, headers, "paper.disarm", SOL)
    assert result["code"] == "disarmed"
    assert len(readers) == 1 and opened.is_set()
    assert readers[0].result() == snapshot(home)
    assert not config.load_config(home).armed
    assert [r["detail"]["code"] for r in _receipts(home)] == ["disarmed"]


def test_real_publish_failure_preserves_the_arm_and_never_reports_a_stop(home, monkeypatch):
    _save(home, _record())
    path = config.config_path(home)
    before = path.read_bytes()
    replace = os.replace
    attempts = []

    def denied(source, target):
        if target == path:
            attempts.append(source)
            raise PermissionError("config write denied")
        return replace(source, target)

    monkeypatch.setattr(os, "replace", denied)
    with pytest.raises(PermissionError, match="config write denied"):
        paper.PaperService(home=home).disarm(**SOL)
    assert len(attempts) == 1 and not attempts[0].exists()
    assert path.read_bytes() == before
    assert _receipts(home) == []


def test_capital_cannot_mix_arms_and_dropped_count_across_a_stop(home, monkeypatch):
    _save(home, _record())
    read = config.read_config_bytes
    snapshots = []

    def stop_after_read(target):
        data = read(target)
        snapshots.append(data)
        if len(snapshots) == 1:
            # A different writer publishes a flat snapshot after our handle closes.
            config.config_path(home).write_bytes(b'{"armed": []}')
        return data

    monkeypatch.setattr(config, "read_config_bytes", stop_after_read)
    state, arms, dropped = paper._capital_config(home)
    assert (state, [a.pair for a in arms], dropped) == ("ok", ["SOLUSD"], 0)
    assert len(snapshots) == 1
    assert paper._capital_config(home) == ("ok", [], 0)


def test_capital_does_not_report_an_empty_account_when_the_snapshot_disappears(home, monkeypatch):
    _save(home, _record())
    path = config.config_path(home)
    exists = Path.exists

    def first_arm_rolled_back(target):
        present = exists(target)
        if target == path and present:
            target.unlink()
        return present

    monkeypatch.setattr(Path, "exists", first_arm_rolled_back)
    assert paper._capital_config(home) == ("unreadable", [], 0)
    assert paper._capital_config(home) == ("missing", [], 0)
