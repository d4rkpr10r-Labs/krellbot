"""The foreground worker reads spot books only with an explicit budget, apart from prediction work."""

import _thread
import io
import itertools
import json
import threading
import time
import urllib.error
import urllib.request
from email.message import Message
from types import SimpleNamespace

import pytest

from krellbot.application import observation_scheduler as scheduler
from krellbot.application.observation_scheduler import ObservationScheduler, WorkerBusy
from krellbot.application.observation_store import ObservationStore
from krellbot.application.spot_capture import SpotCaptureService
from krellbot.data import spot_books
from krellbot.run.lock import TickLock
from tests.test_public_spot_books import COINBASE, KRAKEN


def _watch(home):
    service = SpotCaptureService(home)
    service.watch("kraken", "XBTUSD", True)
    for pair in ("BTC-USD", "ETH-USD"):
        service.watch("coinbase", pair, True)


def _captured(report):
    return sum(row["captured"] for rows in report["spot"].values() for row in rows)


def _until(condition):
    """Wait for another thread. The limit ends only a wrong run, never a slow runner."""
    deadline = time.monotonic() + 30
    while not condition():
        assert time.monotonic() < deadline, "The other thread never got there."
        time.sleep(0.005)


def _pass_starts(monkeypatch, worker):
    """Count each exchange's spot passes as they start. A pass is in the next report once the one after it starts."""
    starts = {}
    real = worker._spot_pass

    def counted(provider, budget, stop):
        starts[provider] = starts.get(provider, 0) + 1
        return real(provider, budget, stop)

    monkeypatch.setattr(worker, "_spot_pass", counted)
    return starts


def test_once_and_restart_preserve_budgeted_spot_cadence(home, monkeypatch, capsys):
    monkeypatch.setenv("KRELLBOT_HOME", str(home))
    monkeypatch.setattr(spot_books.time, "time_ns", lambda: 1_800_000_000_000_000_000)
    _watch(home)
    calls = []

    def fetch(host, path):
        calls.append((host, path))
        return json.dumps(COINBASE if "coinbase" in host else KRAKEN).encode()

    monkeypatch.setattr(spot_books, "_fetch", fetch)
    for quiet in (["--once"], ["--once", "--spot-budget", "0"]):
        assert scheduler.main(quiet) == 0
        assert "spot" not in json.loads(capsys.readouterr().out) and calls == []
    for count in (2, 1, 0):
        assert scheduler.main(["--once", "--spot-budget", "1"]) == 0
        report = json.loads(capsys.readouterr().out)
        assert _captured(report) == count
        assert all(row["attempts"][provider] <= 1 for provider, rows in report["spot"].items() for row in rows)
    assert len(calls) == len(set(calls)) == 3


def test_offline_suppresses_public_spot_and_invalid_budgets_never_start(home, monkeypatch, capsys):
    monkeypatch.setenv("KRELLBOT_HOME", str(home))
    monkeypatch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
    SpotCaptureService(home).watch("kraken", "XBTUSD", True)
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: pytest.fail("Unexpected public request"))
    assert scheduler.main(["--once", "--spot-budget", "1"]) == 0
    assert json.loads(capsys.readouterr().out) == {"runs": [], "offline": True}
    reports = []
    ObservationScheduler(home).serve(
        wait=lambda seconds: len(reports) == 3, emit=reports.append, spot_budgets={"spot-kraken": 1}
    )
    assert reports == [{"runs": [], "offline": True}] * 3
    for value in ("-1", "2.5", "11"):
        with pytest.raises(SystemExit) as rejected:
            scheduler.main(["--once", "--spot-budget", value])
        assert rejected.value.code == 2


def test_a_stalled_exchange_delays_neither_prediction_passes_nor_the_other_exchange(home, monkeypatch):
    _watch(home)
    monkeypatch.setattr(spot_books, "READ_S", 60)  # The stalled read ends only when the test lets it.
    release = threading.Event()

    def fetch(host, path):
        if "coinbase" in host:
            release.wait(60)  # A read that never ends on its own while the test runs.
            return json.dumps(COINBASE).encode()
        return json.dumps(KRAKEN).encode()

    monkeypatch.setattr(spot_books, "_fetch", fetch)
    reports, waits = [], []
    worker = ObservationScheduler(home)
    starts = _pass_starts(monkeypatch, worker)

    def wait(seconds):
        waits.append(seconds)
        if any("spot-kraken" in r.get("spot", {}) for r in reports):
            return len(reports) >= 3
        # Kraken's first pass is in the next report once its second pass starts. Coinbase is still reading.
        _until(lambda: starts.get("spot-kraken", 0) >= 2)
        return False

    try:
        worker.serve(wait=wait, emit=reports.append, spot_budgets={"spot-kraken": 1, "spot-coinbase": 1})
        assert not release.is_set() and set(waits) == {1}
        kraken = [row for r in reports if "spot" in r for row in r["spot"].get("spot-kraken", [])]
        assert kraken[0]["captured"] == 1 and kraken[0]["busy"] == []
        assert all("spot-coinbase" not in r.get("spot", {}) for r in reports)
        assert all("capture" in r and "runs" in r for r in reports)
        assert [row["gap"] for row in ObservationStore(home).history("spot-kraken", "XBTUSD")] == [None]
        assert not list((home / "run").glob("observation-backoff-*"))
    finally:
        release.set()
        for thread in threading.enumerate():
            if thread.name.startswith(("observation-spot-", "spot-book-")):
                thread.join(30)
    assert not any(t.name.startswith("observation-spot-") for t in threading.enumerate())


def test_a_failing_exchange_leaves_a_gap_and_never_pauses_prediction_providers(home, monkeypatch):
    _watch(home)

    def fetch(host, path):
        raise ConnectionResetError("private")

    monkeypatch.setattr(spot_books, "_fetch", fetch)
    worker = ObservationScheduler(home)
    report = worker.step(spot_budgets={"spot-kraken": 1, "spot-coinbase": 1})
    assert {p: rows[0]["gaps"] for p, rows in report["spot"].items()} == {"spot-kraken": 1, "spot-coinbase": 1}
    assert report["paused"] == [] and not any(window.paused() for window in worker.windows.values())
    assert not list((home / "run").glob("observation-backoff-*"))
    assert ObservationStore(home).history("spot-kraken", "XBTUSD")[0]["gap"] == "provider_unavailable"


def test_a_second_worker_starts_no_spot_reads(home, monkeypatch, capsys):
    monkeypatch.setenv("KRELLBOT_HOME", str(home))
    _watch(home)
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: pytest.fail("A busy worker read a spot book"))
    with TickLock(home, "observation-worker") as held:
        assert held
        with pytest.raises(WorkerBusy):
            ObservationScheduler(home).serve(
                wait=lambda seconds: pytest.fail("A busy worker kept looping."), spot_budgets={"spot-kraken": 1}
            )
        assert scheduler.main(["--spot-budget", "1"]) == 1
    assert json.loads(capsys.readouterr().out)["error"] == "observation_worker_active"
    assert not any(t.name.startswith("observation-spot-") for t in threading.enumerate())


def test_an_interrupt_during_once_starts_no_further_spot_read(home, monkeypatch):
    _watch(home)
    monkeypatch.setattr(spot_books, "READ_S", 60)  # The first read ends only when the test lets it.
    started, passes, release, read_ended, pass_ended = [], [], threading.Event(), threading.Event(), threading.Event()

    def fetch(host, path):
        started.append(path)
        if len(started) == 1:
            _thread.interrupt_main()  # Ctrl-C while the first read is under way.
        release.wait(60)
        read_ended.set()
        return json.dumps(COINBASE).encode()

    monkeypatch.setattr(spot_books, "_fetch", fetch)
    worker = ObservationScheduler(home)
    real_pass = worker._spot_pass

    def spot_pass(provider, budget, stop):
        passes.append(threading.current_thread())
        try:
            return real_pass(provider, budget, stop)
        finally:
            pass_ended.set()

    monkeypatch.setattr(worker, "_spot_pass", spot_pass)
    try:
        with pytest.raises(KeyboardInterrupt):
            worker.step(spot_budgets={"spot-coinbase": 2})
        # The read under way may finish, and the process need not wait for it. The test's own events say
        # so: on Python 3.10, Ctrl-C inside join() marks a running thread as stopped.
        assert not read_ended.is_set() and not pass_ended.is_set()
        assert [thread.daemon for thread in passes] == [True]
    finally:
        release.set()
    _until(pass_ended.is_set)
    assert started == ["/products/BTC-USD/book?level=2"]
    _until(lambda: passes[0] not in threading.enumerate())


def test_spot_reads_on_one_exchange_start_at_least_a_second_apart_whatever_the_budget(home, monkeypatch, capsys):
    assert scheduler.SPOT_GAP_S == 1
    service = SpotCaptureService(home)
    for pair in ("BTC-USD", "ETH-USD", "SOL-USD"):
        service.watch("coinbase", pair, True)
    # The worker's clock moves only while it waits. Every other wait wakes half way, and the worker
    # must wait again for the rest.
    now, wakes = [1000.0], []

    class Stop(threading.Event):
        def wait(self, timeout=None):
            if timeout and timeout > 0 and not self.is_set():
                early = len(wakes) % 2 == 0
                now[0] += timeout / 2 if early else timeout
                wakes.append(early)
            return self.is_set()

    monkeypatch.setattr(scheduler, "time", SimpleNamespace(monotonic=lambda: now[0], time_ns=time.time_ns))
    monkeypatch.setattr(
        scheduler, "threading", SimpleNamespace(Event=Stop, Lock=threading.Lock, Thread=threading.Thread)
    )
    starts = []

    def fetch(host, path):
        starts.append(now[0])
        return json.dumps(COINBASE).encode()

    monkeypatch.setattr(spot_books, "_fetch", fetch)
    worker = ObservationScheduler(home)
    report = worker.step(spot_budgets={"spot-coinbase": 3})
    assert [row["captured"] for row in report["spot"]["spot-coinbase"]] == [3]
    # A new pass, with a budget of one, still waits a second after the last read.
    service.watch("coinbase", "AVAX-USD", True)
    report = worker.step(spot_budgets={"spot-coinbase": 1})
    assert [row["captured"] for row in report["spot"]["spot-coinbase"]] == [1]
    assert len(starts) == 4 and all(later - earlier >= 1 for earlier, later in itertools.pairwise(starts))
    assert True in wakes and False in wakes
    with pytest.raises(SystemExit):
        scheduler.main(["--help"])
    assert "at least a second apart" in " ".join(capsys.readouterr().out.split())


def test_failures_and_a_rate_limit_pause_only_that_exchange_in_the_prediction_window_shape(home, monkeypatch):
    _watch(home)
    clock = [1_800_000_000_000]
    monkeypatch.setattr(spot_books, "time", SimpleNamespace(time_ns=lambda: clock[0] * 1_000_000))
    monkeypatch.setattr(scheduler, "SPOT_GAP_S", 0)
    refusals = {"coinbase": [spot_books.RateLimited(30)], "kraken": [ConnectionResetError(), ConnectionResetError()]}
    calls = []

    def fetch(host, path):
        venue = "coinbase" if "coinbase" in host else "kraken"
        calls.append(venue)
        if refusals[venue]:
            raise refusals[venue].pop(0)
        return json.dumps(COINBASE if venue == "coinbase" else KRAKEN).encode()

    monkeypatch.setattr(spot_books, "_fetch", fetch)
    worker = ObservationScheduler(home, clock_ms=lambda: clock[0])
    passes = []
    for later in (0, 15_000, 1_000, 15_000):
        clock[0] += later
        report = worker.step(spot_budgets={"spot-kraken": 1, "spot-coinbase": 2})
        assert report["paused"] == []
        passes.append({p[5:]: rows[0] for p, rows in report["spot"].items()})
    # A first failure pauses one second and the next two. Coinbase's Retry-After of 30 seconds is longer.
    assert passes[0]["kraken"]["gaps"] == 1
    assert {k: passes[0]["coinbase"][k] for k in ("attempts", "backlog", "gaps")} == {
        "attempts": {"spot-kraken": 0, "spot-coinbase": 1},
        "backlog": {"spot-kraken": 0, "spot-coinbase": 1},
        "gaps": 1,
    }
    assert passes[1]["kraken"]["gaps"] == 1 and passes[1]["coinbase"] == {"paused_ms": 15_000}
    assert passes[2] == {"kraken": {"paused_ms": 1_000}, "coinbase": {"paused_ms": 14_000}}
    assert passes[3]["kraken"]["captured"] == 1 and passes[3]["coinbase"]["captured"] == 2
    assert sorted(calls) == ["coinbase"] * 3 + ["kraken"] * 3
    assert not any(window.paused() for window in worker.windows.values())


def test_a_rate_limit_reply_carries_its_retry_after_and_stays_a_gap(monkeypatch):
    replies = []

    def refuse(request, timeout):
        headers = Message()
        headers["Retry-After"] = replies.pop(0)
        raise urllib.error.HTTPError(request.full_url, 429, "Too Many Requests", headers, io.BytesIO(b"/private"))

    monkeypatch.setattr(urllib.request, "build_opener", lambda *_: SimpleNamespace(open=refuse))
    for header, seconds in (("30", 30), ("Wed, 21 Oct 2015 07:28:00 GMT", None)):
        replies.append(header)
        with pytest.raises(spot_books.RateLimited) as limited:
            spot_books._fetch("api.kraken.com", "/0/public/Depth?pair=XBTUSD&count=50")
        assert limited.value.retry_after == seconds and "private" not in str(limited.value)
    replies.append("5")
    seen = []
    row = spot_books.observe("coinbase", "ETH-USD", refused=seen.append)
    assert row["gap"] == "provider_unavailable" and [e.retry_after for e in seen] == [5]


def test_serve_starts_spot_reads_after_owning_the_home_and_reports_each_pass_since_the_last_line(home, monkeypatch):
    SpotCaptureService(home).watch("kraken", "XBTUSD", True)
    monkeypatch.setattr(spot_books, "_fetch", lambda *_: json.dumps(KRAKEN).encode())
    worker = ObservationScheduler(home)
    starts = _pass_starts(monkeypatch, worker)
    real_step, steps = worker.step, []

    def step(**options):
        steps.append(options)
        if len(steps) == 1:
            raise OSError("The worker lock could not be opened.")
        return real_step(**options)

    monkeypatch.setattr(worker, "step", step)
    reports, spot_threads = [], []

    def wait(seconds):
        spot_threads.append(sum(t.name.startswith("observation-spot-") for t in threading.enumerate()))
        if len(reports) == 2:
            reported = len(reports[1].get("spot", {}).get("spot-kraken", []))
            # Two more passes have ended once the pass after them starts.
            _until(lambda: starts.get("spot-kraken", 0) >= reported + 3)
        return len(reports) == 3

    try:
        worker.serve(wait=wait, emit=reports.append, spot_budgets={"spot-kraken": 1})
    finally:
        for thread in threading.enumerate():
            if thread.name.startswith(("observation-spot-", "spot-book-")):
                thread.join(30)
    assert reports[0]["error"] == "observation_pass_unavailable" and spot_threads[:2] == [0, 1]
    assert len(reports[2]["spot"]["spot-kraken"]) >= 2
