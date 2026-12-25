"""A background config read cannot fail a Stop on Windows, and the capital report reads one snapshot."""

import io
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
        """The Windows guard, on every platform, telling the test when a reader waits on it. No sleep."""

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
            if not published.wait(10):
                handle.close()
                raise AssertionError("reader stranded")
        return handle

    def publish(source, target):
        if target != path:
            return replace(source, target)
        readers.append(pool.submit(snapshot, home))
        try:
            assert attempted.wait(10)
            if opened.is_set():
                # On Windows an ordinary read handle denies the replacement.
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


def test_a_stop_between_two_reads_never_shows_an_unreadable_record_in_the_capital_report(home, monkeypatch):
    _save(home, _record())
    path = config.config_path(home)
    path_open = Path.open
    reads = []

    def read_then_stop(target, mode="r", *args, **kwargs):
        handle = path_open(target, mode, *args, **kwargs)
        if target != path or "r" not in mode:
            return handle
        with handle:
            data = handle.read()
        reads.append(data)
        if len(reads) == 1:
            # Another writer publishes a stop once this read's handle has closed.
            path.write_bytes(b'{"armed": []}\n')
        return io.BytesIO(data) if isinstance(data, bytes) else io.StringIO(data)

    monkeypatch.setattr(Path, "open", read_then_stop)
    report = paper.project_capital_commitments(home)
    assert report["config"] == "ok" and report["skipped"] == []
    assert [(arm["venue"], arm["pair"]) for arm in report["arms"]] == [("kraken", "SOLUSD")]
    assert paper.project_capital_commitments(home)["arms"] == []


def test_capital_does_not_report_an_empty_account_when_the_snapshot_disappears(home, monkeypatch):
    _save(home, _record())
    path = config.config_path(home)
    exists = Path.exists

    def first_arm_rolled_back(target, *args, **kwargs):
        present = exists(target, *args, **kwargs)
        if target == path and present:
            target.unlink()
        return present

    monkeypatch.setattr(Path, "exists", first_arm_rolled_back)
    assert paper._capital_config(home) == ("unreadable", [], 0)
    assert paper._capital_config(home) == ("missing", [], 0)
