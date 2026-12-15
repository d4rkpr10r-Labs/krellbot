"""Each Windows layout check can read its ordinary sibling types in one listing."""

import os
import stat
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from krellbot import paths


@pytest.fixture
def windows(home, monkeypatch):
    paths.ensure_layout()
    seen = SimpleNamespace(scans=[], checks=[], fault=None)
    is_dir = Path.is_dir

    def checked(path, *args, **kwargs):
        seen.checks.append(path)
        return is_dir(path, *args, **kwargs)

    class Entry:
        def __init__(self, item):
            self.name = item.name.upper() if seen.fault == "case" else item.name
            self.item = item

        def stat(self, *, follow_symlinks):
            assert not follow_symlinks
            if self.name == "cache":
                if seen.fault == "reparse":
                    return SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
                if seen.fault == "unknown":
                    return SimpleNamespace(st_mode=stat.S_IFDIR)
                if seen.fault == "disappeared":
                    raise FileNotFoundError
            info = self.item.stat(follow_symlinks=False)
            if os.name == "nt":
                return info
            return SimpleNamespace(st_mode=info.st_mode, st_file_attributes=0)

    @contextmanager
    def scan(root):
        seen.scans.append(root)
        if seen.fault == "denied":
            raise PermissionError
        with os.scandir(root) as entries:
            yield (Entry(item) for item in entries)

    monkeypatch.setattr(paths, "_IS_WINDOWS", True)
    monkeypatch.setattr(paths, "os", SimpleNamespace(environ=os.environ, scandir=scan))
    monkeypatch.setattr(Path, "is_dir", checked)
    return seen


def test_one_listing_per_visit_and_no_individual_sibling_lookups(home, windows):
    for _ in range(2):
        assert paths.ensure_layout() == home
    assert windows.scans == [home, home]
    assert windows.checks == [home, home / "packs" / "community"] * 2


@pytest.mark.parametrize("fault", ["denied", "reparse", "unknown", "disappeared", "case"])
def test_unconfirmed_windows_layout_still_checks_paths(home, windows, fault):
    windows.fault = fault
    assert paths.ensure_layout() == home
    assert windows.scans == [home]
    assert home / "cache" in windows.checks


def test_large_custom_home_bounds_listing_work(home, windows, monkeypatch):
    def entries():
        for _ in range(64):
            yield SimpleNamespace(name="unrelated")
        pytest.fail("walked more than 64 directory entries")

    @contextmanager
    def scan(root):
        assert root == home
        yield entries()

    monkeypatch.setattr(paths.os, "scandir", scan)
    assert paths.ensure_layout() == home
    assert home / "cache" in windows.checks


@pytest.mark.parametrize("name", ["cache", "packs/community"])
def test_subsequent_listing_never_reuses_a_previous_directory_type(home, windows, name):
    target = home / name
    assert paths.ensure_layout() == home
    target.rmdir()
    assert paths.ensure_layout() == home
    target.rmdir()
    target.write_bytes(b"keep this file")
    with pytest.raises(FileExistsError):
        paths.ensure_layout()
    assert target.read_bytes() == b"keep this file"


def test_repairs_do_not_reuse_earlier_sibling_types(home, windows, monkeypatch):
    nested = home / "packs" / "community"
    nested.rmdir()
    cache = home / "cache"
    mkdir = Path.mkdir

    def replace_during_repair(path, *args, **kwargs):
        if path == nested:
            cache.rmdir()
            cache.write_bytes(b"racing file")
        return mkdir(path, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", replace_during_repair)
    with pytest.raises(FileExistsError):
        paths.ensure_layout()
    assert cache.read_bytes() == b"racing file"
