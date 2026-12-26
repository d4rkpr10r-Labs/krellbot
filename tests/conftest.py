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
from itertools import groupby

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


# Files that share something in the checkout, so one worker runs them all.
_SAME_WORKER = {
    # Both build and read ``frontend/dist``.
    "tests/test_ns07_assets.py": "frontend/dist",
    "tests/test_ns07_serve.py": "frontend/dist",
    # One writes a file into ``tests/`` for a moment, the other copies every file it finds.
    "tests/test_owned_crossover_generated_pack.py": "checkout files",
    "tests/test_m1r_t2_clean_export.py": "checkout files",
}


@pytest.hookimpl(tryfirst=True)
def pytest_cmdline_main(config):
    """Give the whole suite one worker per processor on CI, file by file.

    The Windows runners need up to an hour with one worker. A run of named files,
    a run outside CI, a run with its own ``-n``, a debugger run and a run without
    pytest-xdist stay as they are. A worker gets the same command line and calls
    this too, so it must not start workers of its own.
    """
    option = config.option
    if hasattr(config, "workerinput") or option.usepdb or option.trace:
        return
    whole = config.args_source is pytest.Config.ArgsSource.TESTPATHS
    if whole and os.environ.get("CI") == "true" and getattr(option, "numprocesses", 0) is None:
        option.numprocesses = os.cpu_count()
        option.dist = "loadfile"
        config.pluginmanager.register(_EveryTestFinished(), "every-test-finished")


class _EveryTestFinished:
    """Fail a run whose workers were lost before they ran every test.

    pytest-xdist reports a test that takes its worker down, but workers lost
    between tests can end the run early with a passing exit code.
    """

    def __init__(self):
        self.finished = 0

    def pytest_runtest_logreport(self, report):
        self.finished += report.when == "teardown"

    @pytest.hookimpl(tryfirst=True)
    def pytest_sessionfinish(self, session, exitstatus):
        option = session.config.option
        if option.collectonly or option.showfixtures or option.show_fixtures_per_test or exitstatus not in (0, 5):
            return
        if not self.finished or self.finished < session.testscollected:
            print(f"\nOnly {self.finished} of {session.testscollected} tests finished: workers were lost.")
            session.exitstatus = 1


@pytest.hookimpl(optionalhook=True)
def pytest_xdist_make_scheduler(config, log):
    from xdist.scheduler import LoadFileScheduling

    if config.option.dist != "loadfile":
        return None

    class ByFile(LoadFileScheduling):
        def _split_scope(self, nodeid):
            file = super()._split_scope(nodeid)
            return _SAME_WORKER.get(file, file)

    return ByFile(config, log)


@pytest.fixture(autouse=True, scope="module")
def _forget_the_secrets_a_file_registered():
    """Let no file's fake secrets redact text in the next one, whichever file a worker runs next."""
    from krellbot import sanitize

    before = set(sanitize._REGISTERED)
    yield
    sanitize._REGISTERED.clear()
    sanitize._REGISTERED.update(before)


def pytest_collection_modifyitems(config, items):
    """List each test's cases in one order in every worker, or they refuse to start.

    A test whose cases come from a set lists them in the interpreter's hash order.
    """
    if hasattr(config, "workerinput"):
        of_one_test = groupby(items, key=lambda item: item.nodeid.split("[", 1)[0])
        items[:] = [item for _, cases in of_one_test for item in sorted(cases, key=lambda item: item.nodeid)]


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
