"""Paper ticks check each parent without repeated creation attempts."""

import json
import os
from decimal import Decimal
from pathlib import Path

import pytest

from krellbot import config, journal
from krellbot.application import global_loss
from krellbot.domain.spot_fill_models import declaration
from krellbot.run.lock import TickLock
from krellbot.venues.paper import PaperVenue, default_rules

MODEL = declaration("bar_close", "1h")


@pytest.fixture(params=["home", "tick", "wallet", "mark", "model"])
def target(home, request):
    return {
        "home": home / "nested" / "locks",
        "tick": home / "run",
        "wallet": home / "run",
        "mark": home / "run" / "observed-marks-v1",
        "model": home / "paper-fill-models",
    }[request.param], request.param


def _publish(home, target, stamp=1000):
    directory, kind = target
    if kind == "home":
        with config.home_file_lock(directory, ".paper-command.lock", timeout=0) as held:
            assert held
        return directory / ".paper-command.lock"
    if kind == "tick":
        with TickLock(home, "kraken") as held:
            assert held
        return directory / "kraken.lock"
    if kind == "wallet":
        wallet = PaperVenue("kraken", home=home, rules_provider=default_rules, candle_reader=lambda *_: [])
        wallet._persist()
        return directory / "paper-kraken.json"
    if kind == "mark":
        global_loss.record_mark(home, "kraken", "SUIUSD", "spot", Decimal("1.50"), stamp)
        return global_loss._mark_path(home, ["kraken", "SUIUSD", "spot"])
    path = journal.append(
        {
            "ts": stamp,
            "kind": "tick",
            "venue": "kraken",
            "pack": "sample",
            "bar_ts": stamp,
            "detail": {"mode": "paper", "fill_model": MODEL},
        }
    )
    return directory / path.name


def test_established_directories_keep_the_locks_and_writes_without_mkdir(home, target, monkeypatch):
    directory, kind = target
    path = _publish(home, target)
    initial = path.stat()
    calls, replaced = [], []
    mkdir, replace = Path.mkdir, os.replace

    def track(self, *args, **kwargs):
        if self == directory:
            calls.append(self)
        return mkdir(self, *args, **kwargs)

    def record(src, dst):
        replaced.append(Path(dst))
        return replace(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "mkdir", track)
        patch.setattr(os, "replace", record)
        assert _publish(home, target, stamp=1001) == path
    if kind in ("home", "tick"):
        assert os.path.samestat(initial, path.stat())
    elif kind == "model":
        assert len(path.read_bytes().splitlines()) == 2
        assert [r["detail"]["fill_model"] for r in journal.read_records_lenient(home)] == [MODEL, MODEL]
    else:
        assert replaced == [path]
        if kind == "mark":
            assert json.loads(path.read_bytes())["at_ms"] == 1001
    assert calls == []


@pytest.mark.parametrize("race", [False, True])
def test_missing_or_removed_directory_uses_original_creation_options(home, target, monkeypatch, race):
    directory, kind = target
    mkdir = Path.mkdir
    attempts = []
    creating = False

    def create(self, mode=0o777, parents=False, exist_ok=False):
        nonlocal creating
        # pathlib itself recurses when an ancestor is absent. Observe only
        # the calls from the publisher and let every nested mkdir run.
        if self != directory or creating:
            return mkdir(self, mode=mode, parents=parents, exist_ok=exist_ok)
        creating = True
        try:
            attempts.append((mode, parents, exist_ok))
            if race:
                mkdir(self, mode=mode, parents=parents)
            return mkdir(self, mode=mode, parents=parents, exist_ok=exist_ok)
        finally:
            creating = False

    monkeypatch.setattr(Path, "mkdir", create)
    path = _publish(home, target)
    assert path.is_file()
    expected = (0o700, False, True) if kind == "model" else (0o777, True, True)
    assert attempts == [expected]
    path.unlink()
    directory.rmdir()
    attempts.clear()
    assert _publish(home, target).is_file()
    assert attempts == [expected]


def test_file_replacing_the_directory_is_never_overwritten(home, target):
    directory, kind = target
    path = _publish(home, target)
    path.unlink()
    directory.rmdir()
    directory.write_bytes(b"unrelated")
    if kind == "model":
        # Failed model publication leaves the already durable tick with unknown assumptions.
        _publish(home, target)
        records = journal.read_records_lenient(home)
        assert len(records) == 2 and "fill_model" not in records[-1]["detail"]
    else:
        with pytest.raises(FileExistsError):
            _publish(home, target)
    assert directory.read_bytes() == b"unrelated"


def test_inconclusive_directory_check_still_attempts_the_original_operation(home, target, monkeypatch):
    directory, _ = target
    directory.mkdir(parents=True)
    is_dir, mkdir = Path.is_dir, Path.mkdir
    events = []

    def unavailable(self):
        if self == directory and not events:
            events.append("unavailable")
            raise PermissionError("stat unavailable")
        return is_dir(self)

    def track(self, *args, **kwargs):
        if self == directory:
            events.append("create")
        return mkdir(self, *args, **kwargs)

    monkeypatch.setattr(Path, "is_dir", unavailable)
    monkeypatch.setattr(Path, "mkdir", track)
    assert _publish(home, target).is_file()
    assert events == ["unavailable", "create"]
