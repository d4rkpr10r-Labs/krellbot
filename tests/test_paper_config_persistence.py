"""An unchanged paper tick can preserve an already durable config under the save lock."""

from __future__ import annotations

import json
import os
import stat
from decimal import Decimal
from types import SimpleNamespace

import pytest

from krellbot import config, paths


def _arm(mode="paper"):
    return config.ArmedPack(
        pack_path="sample.json",
        pack_sha256="a" * 64,
        pack_id="sample",
        pack_version="1.0.0",
        venue="kraken",
        pair="SUIUSD",
        cap=Decimal(20),
        stop=Decimal(5),
        mode=mode,
        starting_cash=Decimal(1000),
        requires_license=False,
        armed_at_ts=1,
        arm_id=config.NEW_ARM_ID,
    )


@pytest.fixture
def saves(home, monkeypatch):
    config.save_config(home, config.Config(armed=[_arm()]))
    writes = []
    original = paths.atomic_write

    def track(path, data):
        if path == config.config_path(home):
            assert config._SAVE_THREAD_LOCK.locked()
            writes.append(data)
        original(path, data)

    monkeypatch.setattr(paths, "atomic_write", track)
    return writes


def test_same_paper_bytes_keep_the_existing_file_then_persist_a_change(home, saves):
    loaded = config.load_config(home)
    before = config.config_path(home).read_bytes()
    config.save_config(home, loaded)
    assert saves == []
    assert config.config_path(home).read_bytes() == before
    loaded.armed[0].owned_qty = Decimal("2.50")
    config.save_config(home, loaded)
    config.save_config(home, loaded)
    assert saves == [config.config_path(home).read_bytes()]
    assert config.load_config(home).armed[0].owned_qty == Decimal("2.50")


@pytest.mark.parametrize("case", ["live", "live_flag", "unknown", "future", "unread", "coerced", "duplicate", "absent"])
def test_any_ambiguous_or_live_config_still_uses_the_normal_writer(home, saves, case):
    path = config.config_path(home)
    body = json.loads(path.read_bytes())
    arm = body["armed"][0]
    if case == "live":
        arm["mode"] = "live"
    elif case == "live_flag":
        body["live_first_armed"] = True
    elif case == "unknown":
        arm["format"] = 2
    elif case == "future":
        body["additional"] = {"accounts": []}
    elif case == "unread":
        body["armed"].append("new format")
    elif case == "coerced":
        arm["entries_paused"] = 0
    elif case == "duplicate":
        body["armed"].append(arm)
    else:
        body["armed"] = []
    original = (json.dumps(body, sort_keys=True) + "\n").encode()
    path.write_bytes(original)
    config.save_config(home, config.load_config(home))
    assert saves == [original]
    assert path.read_bytes() == original


@pytest.mark.parametrize("case", ["new", "crlf", "missing", "corrupt", "hardlink", "permissions", "symlink"])
def test_same_logical_config_needing_replacement_still_gets_a_fresh_file(home, saves, case, monkeypatch):
    path = config.config_path(home)
    original = path.read_bytes()
    loaded = config.load_config(home)
    other = home / "copy"
    if case == "new":
        loaded = config.Config(armed=loaded.armed)
    elif case == "crlf":
        path.write_bytes(original[:-1] + b"\r\n")
    elif case == "missing":
        path.unlink()
        original = b'{"armed": [], "live_first_armed": false}\n'
    elif case == "corrupt":
        path.write_bytes(b"\xff")
    elif case == "hardlink":
        os.link(path, other)
    elif case == "permissions":
        if os.name == "nt":
            # A read-only Windows file must still report a replacement refusal.
            path.chmod(stat.S_IREAD)
            try:
                with pytest.raises(PermissionError):
                    config.save_config(home, loaded)
                assert saves == [original]
            finally:
                path.chmod(stat.S_IWRITE)
            return
        path.chmod(0o644)
    else:
        if os.name == "nt":
            # No symlink privilege required on Windows runners.
            info = path.lstat()
            reparse = SimpleNamespace(
                st_mode=info.st_mode,
                st_nlink=1,
                st_file_attributes=info.st_file_attributes | stat.FILE_ATTRIBUTE_REPARSE_POINT,
            )
            with monkeypatch.context() as patch:
                patch.setattr(type(path), "lstat", lambda self: reparse)
                config.save_config(home, loaded)
            assert saves == [original]
            return
        path.rename(other)
        path.symlink_to(other)
    config.save_config(home, loaded)
    assert saves == [original]
    assert path.read_bytes() == original
    assert not path.is_symlink() and path.stat().st_nlink == 1
    if os.name != "nt":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_save_rechecks_late_commands_and_replacement_arms(home, saves):
    tick = config.load_config(home)
    command = config.load_config(home)
    command.armed[0].entries_paused = True
    config.save_config(home, command)
    config.save_config(home, tick)
    assert len(saves) == 2
    assert config.load_config(home).armed[0].entries_paused
    tick.armed[0].owned_qty = Decimal(1)
    config.save_config(home, tick)
    assert config.load_config(home).armed[0].entries_paused
    config.save_config(home, config.Config(armed=[_arm()]))
    tick.armed[0].owned_qty = Decimal(2)
    with pytest.raises(config.ConfigConflict):
        config.save_config(home, tick)
    assert config.load_config(home).armed[0].arm_id == "2"


def test_changed_paper_write_failure_propagates_and_leaves_previous_bytes(home, saves, monkeypatch):
    loaded = config.load_config(home)
    loaded.armed[0].owned_qty = Decimal(4)
    before = config.config_path(home).read_bytes()

    def fail(path, data):
        raise OSError("write failed")

    monkeypatch.setattr(paths, "atomic_write", fail)
    with pytest.raises(OSError, match="write failed"):
        config.save_config(home, loaded)
    assert config.config_path(home).read_bytes() == before
