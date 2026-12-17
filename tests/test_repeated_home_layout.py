"""Repeated paper ticks must check the current layout without trying to rebuild it."""

import os
from pathlib import Path
from stat import S_IMODE

import pytest

from krellbot import paths


def test_existing_layout_needs_no_directory_creation_and_still_repairs_permissions(home, monkeypatch):
    root = paths.ensure_layout()
    directories = [root, *(root / name for name in paths._LAYOUT_DIRS)]
    if os.name == "posix":
        for directory in directories:
            directory.chmod(0o755)
    attempted = []
    mkdir = Path.mkdir

    def observe(path, *args, **kwargs):
        attempted.append(path)
        return mkdir(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "mkdir", observe)
        assert paths.ensure_layout() == root == home
        assert paths.home() == root
    assert attempted == []
    for directory in directories:
        assert directory.is_dir()
        if os.name == "posix":
            assert S_IMODE(directory.stat().st_mode) == 0o700


def test_layout_checks_each_visit_and_rejects_a_file_in_place_of_a_directory(home):
    nested = paths.ensure_layout() / "packs" / "community"
    nested.rmdir()
    assert paths.ensure_layout() == home
    assert nested.is_dir()
    nested.rmdir()
    nested.write_bytes(b"someone else's data")
    with pytest.raises(FileExistsError):
        paths.ensure_layout()
    assert nested.read_bytes() == b"someone else's data"


def test_concurrent_directory_creation_is_still_accepted(home, monkeypatch):
    cache = paths.ensure_layout() / "cache"
    cache.rmdir()
    mkdir = Path.mkdir
    raced = []

    def create_first(path, *args, **kwargs):
        if path == cache and not raced:
            raced.append(path)
            mkdir(path)
        return mkdir(path, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", create_first)
    assert paths.ensure_layout() == home
    assert raced == [cache]
    assert cache.is_dir()
