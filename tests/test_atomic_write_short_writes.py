"""A short disk write must never replace the last complete file with a prefix."""

import errno
import os

import pytest

from krellbot import paths


def test_short_writes_finish_exactly_once_before_replacing_the_file(tmp_path, monkeypatch):
    target = tmp_path / "config.json"
    target.write_bytes(b"original")
    data = '€\n{"armed": []}\n'.encode()
    write = os.write
    chunks = []

    def short(fd, remaining):
        assert target.read_bytes() == b"original"
        count = write(fd, remaining[:2])
        chunks.append(bytes(remaining[:count]))
        return count

    with monkeypatch.context() as patch:
        patch.setattr(os, "write", short)
        paths.atomic_write(target, data)
    assert len(chunks) > 1
    assert b"".join(chunks) == target.read_bytes() == data
    assert not (tmp_path / "config.json.tmp").exists()


@pytest.mark.parametrize("existing", [True, False])
@pytest.mark.parametrize("full", [True, False])
def test_disk_full_or_no_progress_discards_partial_file(tmp_path, monkeypatch, existing, full):
    target = tmp_path / "state.json"
    if existing:
        target.write_bytes(b"previous")
    write = os.write
    calls = 0

    def stall(fd, remaining):
        nonlocal calls
        calls += 1
        if calls == 1:
            return write(fd, remaining[:1])
        assert calls == 2
        if full:
            raise OSError(errno.ENOSPC, "disk full")
        return 0

    with monkeypatch.context() as patch:
        patch.setattr(os, "write", stall)
        with pytest.raises(OSError) as exc:
            paths.atomic_write(target, b"replacement")
    assert calls == 2
    if full:
        assert exc.value.errno == errno.ENOSPC
    if existing:
        assert target.read_bytes() == b"previous"
    else:
        assert not target.exists()
    assert not (tmp_path / "state.json.tmp").exists()


def test_intentional_empty_write_replaces_previous_contents(tmp_path):
    target = tmp_path / "empty"
    target.write_bytes(b"previous")
    paths.atomic_write(target, b"")
    assert target.read_bytes() == b""
