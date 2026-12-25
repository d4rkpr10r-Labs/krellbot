"""The suite skips disk flushes, but a flush of a file that cannot be flushed still fails."""

import errno
import os
import sys

import pytest


def test_an_open_writable_file_is_accepted_by_descriptor_or_object(tmp_path):
    with (tmp_path / "state").open("wb") as handle:
        handle.write(b"x")
        assert os.fsync(handle) is None
        assert os.fsync(handle.fileno()) is None
        assert os.fsync(fd=handle.fileno()) is None


def test_a_closed_descriptor_is_refused(tmp_path):
    fd = os.open(tmp_path / "state", os.O_CREAT | os.O_WRONLY)
    os.close(fd)
    with pytest.raises(OSError) as refused:
        os.fsync(fd)
    assert refused.value.errno == errno.EBADF


def test_a_path_is_refused(tmp_path):
    with pytest.raises(TypeError):
        os.fsync(tmp_path)


def test_a_negative_descriptor_is_refused_as_a_bad_value_not_a_failed_flush():
    with pytest.raises(ValueError):
        os.fsync(-1)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="macOS flushes these and Windows is not checked")
def test_a_descriptor_that_is_not_a_file_or_folder_is_refused():
    read_end, write_end = os.pipe()
    null = os.open(os.devnull, os.O_WRONLY)
    try:
        for fd in (write_end, null):
            with pytest.raises(OSError) as refused:
                os.fsync(fd)
            assert refused.value.errno == errno.EINVAL
    finally:
        for fd in (read_end, write_end, null):
            os.close(fd)


def test_the_flush_itself_is_skipped():
    assert os.fsync.__name__ == "_fsync_without_the_flush"


@pytest.mark.skipif(sys.platform == "win32", reason="only the real flush sees a read-only file on Windows")
def test_a_read_only_file_is_refused_but_a_folder_is_not(tmp_path):
    (tmp_path / "state").write_bytes(b"x")
    with (tmp_path / "state").open("rb") as handle, pytest.raises(OSError) as refused:
        os.fsync(handle.fileno())
    assert refused.value.errno == errno.EBADF
    folder = os.open(tmp_path, os.O_RDONLY)
    try:
        assert os.fsync(folder) is None
    finally:
        os.close(folder)
