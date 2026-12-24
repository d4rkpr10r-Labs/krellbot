"""Test configuration for krellbot.

Every test loads the fake keyring backend through the PYTHON_KEYRING_BACKEND
env var before any `import keyring` resolves a backend. The fresh_keyring
fixture resets the backend to a brand-new FakeKeyring per test so state from
one case never leaks into the next.
"""

from __future__ import annotations

import errno
import os
import stat
import sys

# Set the keyring backend BEFORE importing pytest/keyring so the resolution
# machinery picks up our fake.
os.environ.setdefault("PYTHON_KEYRING_BACKEND", "tests.fakes.fake_keyring.FakeKeyring")

import keyring
import pytest
from fakes.fake_keyring import FakeKeyring

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None

_fstat = os.fstat


def _fsync_without_the_flush(fd):
    """Refuse what ``os.fsync`` refuses, but skip the flush itself.

    Every home here is a throwaway folder, so no test needs its files to
    survive a power cut, and a flush costs far more on the Windows runners.
    Only Windows refuses to flush a file opened read-only, and it is the one
    refusal missing there, so the other systems make it here instead. Child
    interpreters and SQLite keep their real flushes.
    """
    if not isinstance(fd, int):
        fileno = getattr(fd, "fileno", None)
        if fileno is None:
            raise TypeError("argument must be an int, or have a fileno() method.")
        fd = fileno()
        if not isinstance(fd, int):
            raise TypeError("fileno() returned a non-integer")
    if fd < 0:
        raise ValueError(f"file descriptor cannot be a negative integer ({fd})")
    mode = _fstat(fd).st_mode
    if fcntl is None:
        return
    if stat.S_ISREG(mode):
        if fcntl.fcntl(fd, fcntl.F_GETFL) & os.O_ACCMODE == os.O_RDONLY:
            raise OSError(
                errno.EBADF, "Bad file descriptor (tests/conftest.py refuses a read-only flush, as Windows does)"
            )
    elif sys.platform.startswith("linux") and (stat.S_ISFIFO(mode) or stat.S_ISSOCK(mode) or stat.S_ISCHR(mode)):
        raise OSError(errno.EINVAL, os.strerror(errno.EINVAL))


os.fsync = _fsync_without_the_flush


@pytest.fixture
def fresh_keyring() -> FakeKeyring:
    """Replace the active keyring backend with a fresh FakeKeyring per test."""
    fake = FakeKeyring()
    keyring.set_keyring(fake)
    return fake


@pytest.fixture
def home(monkeypatch, tmp_path):
    """Point both KRELLBOT_HOME and Path.home() at a temp dir."""
    monkeypatch.setenv("KRELLBOT_HOME", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setattr("pathlib.Path.home", lambda: tmp_path)
    return tmp_path


@pytest.fixture
def live_capable_release(monkeypatch):
    """Test-only simulation of a future owner-approved live-capable release.

    v0.9.6 ships paper-only (see ``krellbot.release_policy``). Legacy
    live-mechanics suites opt into this fixture so the dormant live code
    stays covered and the documented re-enable seam is exercised. No
    environment variable, config file, or UI control can do this.
    """
    from krellbot import release_policy

    monkeypatch.setattr(release_policy, "PAPER_ONLY_RELEASE", False)
    return release_policy
