"""A stale kernel denial is not evidence that a paper writer still owns the lock."""

import importlib
import os
from decimal import Decimal
from types import SimpleNamespace

import pytest

from krellbot import config
from krellbot.application.paper import PaperService
from tests.test_paper_command_concurrent_updates import _finish, _launch, _seed, _snapshot, _wait_any


def _delay_denial(monkeypatch, release=lambda: None):
    """Let a real lock attempt fail, then model descheduling before its handler runs."""
    module, name = ("msvcrt", "locking") if os.name == "nt" else ("fcntl", "flock")
    native = importlib.import_module(module)
    kernel_lock = getattr(native, name)
    denials = []

    def delayed(*args):
        try:
            return kernel_lock(*args)
        except OSError as error:
            if not denials:
                release()
            denials.append(error.errno)
            raise

    def unexpected_sleep(_seconds):
        pytest.fail("The original five-second budget is exhausted")

    monkeypatch.setattr(native, name, delayed)
    monkeypatch.setattr(config, "time", SimpleNamespace(monotonic=lambda: 5.0 * len(denials), sleep=unexpected_sleep))
    return denials


def test_resume_finishes_while_stop_waiter_is_descheduled(home, monkeypatch):
    _seed(home, paused=True)
    barrier = home / "barrier"
    barrier.mkdir()
    owner = _launch(home, barrier, "A", "resume")
    resumed = []

    def finish_resume():
        (barrier / "A.release").write_text("release", encoding="utf-8")
        rc, result = _finish(owner)
        assert rc == 0, result
        resumed.append(result)

    try:
        _wait_any([barrier / "A.ready"])
        denials = _delay_denial(monkeypatch, finish_resume)
        stop = PaperService(home=home).raise_stop(venue="kraken", pair="SUIUSD", new_stop=Decimal(99))
        assert len(denials) == 1
        assert stop.ok, stop.to_dict()
        assert stop.revision_before == resumed[0]["revision_after"]
        assert _snapshot(home)["SUIUSD"] == {"stop": "99", "paused": False}
    finally:
        if owner.poll() is None:
            owner.terminate()
            owner.communicate(timeout=10)


@pytest.mark.parametrize("timeout", [0, 5])
def test_busy_paper_command_checks_at_most_once_at_the_deadline(home, monkeypatch, timeout):
    with config._paper_command_transaction(home) as owner:
        assert owner
        denials = _delay_denial(monkeypatch)
        with config._paper_command_transaction(home, timeout=timeout) as acquired:
            assert not acquired
        assert len(denials) == 1


def test_ordinary_home_lock_does_not_change_its_contention_policy(home, monkeypatch):
    with config.home_file_lock(home, "separate.lock") as owner:
        assert owner
        denials = _delay_denial(monkeypatch)
        with config.home_file_lock(home, "separate.lock") as acquired:
            assert not acquired
        assert len(denials) == 1


@pytest.mark.parametrize("timeout,attempts", [(0, 1), (5, 2)])
def test_stop_waiter_confirms_real_contention_once_and_preserves_the_stop(home, monkeypatch, timeout, attempts):
    _seed(home)
    before = (home / "run" / "paper-kraken.json").read_bytes()
    with config._paper_command_transaction(home) as owner:
        assert owner
        if timeout == 0:
            transaction = config._paper_command_transaction
            monkeypatch.setattr(config, "_paper_command_transaction", lambda target: transaction(target, timeout=0))
        denials = _delay_denial(monkeypatch)
        stop = PaperService(home=home).raise_stop(venue="kraken", pair="SUIUSD", new_stop=Decimal(99))
        assert not stop.ok and stop.code == "invalid_request"
        assert len(denials) == attempts
    assert (home / "run" / "paper-kraken.json").read_bytes() == before


@pytest.mark.parametrize("fail", [False, True])
def test_stop_lock_policy_is_local_to_acquisition_even_on_error(home, monkeypatch, fail):
    from concurrent.futures import ThreadPoolExecutor

    lock = config.home_file_lock
    calls = []

    def other_command(target):
        with config._paper_command_transaction(target) as acquired:
            assert acquired

    def observe(target, name, **options):
        calls.append((target.name, options.get("confirm_handoff", False)))
        if target == home / "stop":
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(other_command, home / "overlap").result(timeout=5)
            if fail:
                raise OSError("synthetic acquisition failure")
        return lock(target, name, **options)

    monkeypatch.setattr(config, "home_file_lock", observe)
    if fail:
        with (
            pytest.raises(OSError, match="synthetic acquisition failure"),
            config._paper_stop_transaction(home / "stop"),
        ):
            pytest.fail("An acquisition exception cannot enter the command body")
    else:
        with config._paper_stop_transaction(home / "stop") as acquired:
            assert acquired
            other_command(home / "body")
    other_command(home / "after")
    expected = [("stop", True), ("overlap", False)]
    if not fail:
        expected.append(("body", False))
    assert calls == [*expected, ("after", False)]
