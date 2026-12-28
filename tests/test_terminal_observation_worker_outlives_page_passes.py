"""A pass from the Markets page never stops a terminal observation worker (ADR 0918).

The page and the terminal worker run on separate threads, or in separate processes, each with its own real home
locks. A terminal worker that starts during a page pass waits for it and goes on, and while one runs the page is
refused. Its paper checks go on, a second terminal worker is still refused, and a crashed one frees its locks.
Where the order of the two matters, the tests wait on what each side has done, never on time passing.
"""

import json
import os
import queue
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

from krellbot.application import observation_scheduler
from krellbot.application.markets import _provider
from krellbot.application.observation_scheduler import (
    OBSERVE_MS,
    PAGE_PASS_LOCK,
    TERMINAL_LOCK,
    TERMINAL_ON_LOCK,
    ObservationScheduler,
    WorkerBusy,
)
from krellbot.application.prediction_runs import PredictionRuns, tick_scheduled_predictions
from krellbot.application.watchlist import change_watchlist
from krellbot.run.lock import TickLock
from tests.test_forecast_registry import post
from tests.test_kalshi_public_markets import MARKET as KALSHI_ID
from tests.test_markets_read_api import session
from tests.test_ns06_api import _build_app
from tests.test_prediction_market_workflow import VenueFixtures, command, config

PASS = "/api/v1/prediction-watchlist/observation-pass"
RUN = "weather-kalshi"
ZERO = {"kalshi": 0, "polymarket": 0}
BUSY = {"error": "observation_worker_active", "message": "Another observation worker is running in this home."}
WAITING = {
    "waiting": "observation_page_pass",
    "message": "A pass from the Markets page is running in this home. This worker's first pass starts when it ends.",
}
WAIT_S = 30  # The longest one step here waits for another thread or process. Each normally takes milliseconds.


class Venues(VenueFixtures):
    """Dated venue fixtures that the page and the terminal worker share. A held request waits until it is let go."""

    def __init__(self):
        super().__init__()
        self.hold = None
        self.entered = threading.Event()

    def get_json(self, url):
        hold, self.hold = self.hold, None
        if hold is not None:
            self.entered.set()
            assert hold.wait(WAIT_S)
        return super().get_json(url)


@pytest.fixture
def workstation(tmp_path, monkeypatch):
    """A workstation with one watched Kalshi contract and an armed Kalshi paper run on it, on the fixture clock."""
    transport = Venues()
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    monkeypatch.setattr("time.time", lambda: transport.ms / 1000)
    monkeypatch.setattr("time.time_ns", lambda: transport.ms * 1_000_000)
    # A terminal worker started from the command line reads the fixtures too, never a provider.
    monkeypatch.setattr(observation_scheduler, "PublicPredictionTransport", lambda provider: transport)
    monkeypatch.setenv("KRELLBOT_HOME", str(tmp_path))
    change_watchlist(tmp_path, {"action": "save", "provider": "kalshi", "market_id": KALSHI_ID, "title": KALSHI_ID})
    app = _build_app(tmp_path)
    app.state.krellbot.prediction_transport = transport
    headers = session(app)
    command(app, headers, "arm", **config("kalshi"))
    return SimpleNamespace(home=tmp_path, transport=transport, page=lambda: post(app, PASS, headers, {}))


class Terminal:
    """The terminal worker's loop on a thread of its own. After each pass it waits for the test to say go on."""

    def __init__(self, home, transport):
        self.reports, self.steps, self.errors = queue.Queue(), queue.Queue(), []
        worker = ObservationScheduler(home, transport=transport)
        self.thread = threading.Thread(target=self._serve, args=(worker,), daemon=True)
        self.thread.start()

    def _serve(self, worker):
        try:
            worker.serve(wait=lambda seconds: self.steps.get(timeout=WAIT_S), emit=self.reports.put)
        except BaseException as exc:  # noqa: BLE001 - the test reports how the worker ended
            self.errors.append(exc)

    def report(self):
        return self.reports.get(timeout=WAIT_S)

    def go_on(self):
        self.steps.put(False)

    def stop(self):
        self.steps.put(True)
        self.thread.join(WAIT_S)
        assert not self.thread.is_alive() and self.errors == []


class Handshake:
    """Watches the page and a terminal worker meet: each look the worker takes at the page lock and finds held, and
    each pass it starts. It can also stop the next page right after its look at the terminal worker's lock."""

    def __init__(self, monkeypatch):
        self.changed = threading.Condition()
        self.looks = self.passes = 0
        self.page_looked, self.page_go = threading.Event(), None
        free, step = observation_scheduler._free, ObservationScheduler.step

        def look(home, lock):
            result = free(home, lock)
            if lock == PAGE_PASS_LOCK and not result:
                self._count("looks")
            elif lock == TERMINAL_ON_LOCK and self.page_go is not None:
                go, self.page_go = self.page_go, None
                self.page_looked.set()
                assert go.wait(WAIT_S)
            return result

        def start(worker, **budgets):
            self._count("passes")
            return step(worker, **budgets)

        monkeypatch.setattr(observation_scheduler, "_free", look)
        monkeypatch.setattr(ObservationScheduler, "step", start)

    def _count(self, name):
        with self.changed:
            setattr(self, name, getattr(self, name) + 1)
            self.changed.notify_all()

    def stop_next_page_after_its_look(self):
        """The next page pass stops right after it looks at the terminal worker's lock, until the event is set."""
        self.page_go = threading.Event()
        return self.page_go

    def until_the_worker_waits_or_starts_a_pass(self):
        """Return once the terminal worker has found the page lock held three times in a row, or started a pass.

        A worker that waits prints its line at its second look, so by the third the line is out.
        """
        with self.changed:
            assert self.changed.wait_for(lambda: self.passes or self.looks >= 3, timeout=WAIT_S)


@pytest.fixture
def handshake(monkeypatch):
    return Handshake(monkeypatch)


def background(call):
    """Start a call on its own thread. The returned function waits for its result."""
    box = queue.Queue()
    threading.Thread(target=lambda: box.put(call()), daemon=True).start()
    return lambda: box.get(timeout=WAIT_S)


def held_page_pass(workstation):
    """A page pass that has seen no terminal worker and holds its lock, stopped at its first public request."""
    release = threading.Event()
    workstation.transport.hold = release
    answer = background(workstation.page)
    assert workstation.transport.entered.wait(WAIT_S)
    return release, answer


def wait_until(home, lock, *, held):
    """Return once someone holds this home lock, or once no one does.

    Looking holds the lock for a moment. A terminal worker waits out a look at its second lock, but not at its first.
    """
    deadline = time.monotonic() + WAIT_S
    while True:
        with TickLock(home, lock) as free:
            if free is not held:
                return
        assert time.monotonic() < deadline, lock + (" was never taken." if held else " was never freed.")
        time.sleep(0.01)


def refused(answer):
    """Whether the page was refused in the terminal worker's words. Any other answer is not that refusal."""
    status, extra, body = answer
    code = body.get("error", {}).get("code") if status == 409 else None
    return (code, extra["cache-control"]) == ("terminal_worker_active", "no-store")


def test_a_terminal_worker_that_starts_during_a_page_pass_starts_no_pass_until_it_ends_then_goes_on_checking_runs(
    workstation, handshake
):
    release, answer = held_page_pass(workstation)
    terminal = Terminal(workstation.home, workstation.transport)
    # Held past the worker's would-be first pass: it found the page lock held three times and started no pass.
    handshake.until_the_worker_waits_or_starts_a_pass()
    assert handshake.passes == 0
    with TickLock(workstation.home, "observation-worker") as free:
        assert free
    # It said once that it waits, and reported no pass, so it checked no paper run either.
    assert terminal.report() == WAITING
    assert terminal.reports.empty() and terminal.thread.is_alive()
    # A new page pass is refused in the terminal worker's words, while the first still holds the page lock.
    assert refused(workstation.page())
    release.set()
    status, _, body = answer()
    assert (status, body["captured"], body["gaps"]) == (200, 1, 0)
    # Then its own first pass, with a capture of its own: no capture overlapped the page's. It checks the armed run,
    # and the page has just captured the only watch.
    first = terminal.report()
    assert (first["runs"], first["capture"]["attempts"], first["failed"]) == ([RUN], ZERO, {})
    assert "capture_error" not in first
    assert refused(workstation.page())
    workstation.transport.ms += OBSERVE_MS
    terminal.go_on()
    second = terminal.report()
    assert (second["runs"], second["capture"]["captured"]) == ([RUN], 1)
    terminal.stop()
    status, _, body = workstation.page()
    assert (status, body["attempts"]) == (200, ZERO)


def test_a_page_pass_while_a_terminal_worker_runs_is_refused_and_a_second_terminal_worker_still_is(workstation, capsys):
    terminal = Terminal(workstation.home, workstation.transport)
    first = terminal.report()
    assert (first["runs"], first["capture"]["captured"]) == ([RUN], 1)
    asked = len(workstation.transport.calls)
    assert refused(workstation.page())
    with pytest.raises(WorkerBusy):
        ObservationScheduler(workstation.home, transport=workstation.transport).serve(
            wait=lambda seconds: pytest.fail("A second terminal worker kept looping.")
        )
    assert observation_scheduler.main(["--once"]) == 1
    assert observation_scheduler.main([]) == 1
    assert [json.loads(line) for line in capsys.readouterr().out.splitlines()] == [BUSY, BUSY]
    # Neither the refused page pass nor the refused workers asked a provider anything.
    assert len(workstation.transport.calls) == asked
    # The first terminal worker goes on, with its paper checks.
    workstation.transport.ms += OBSERVE_MS
    terminal.go_on()
    assert terminal.report()["runs"] == [RUN]
    terminal.stop()
    # Its last pass captured the watch. Once that is due again, the page captures it.
    workstation.transport.ms += 20_000
    status, _, body = workstation.page()
    assert (status, body["captured"], body["gaps"]) == (200, 1, 0)


def test_a_page_stopped_right_after_its_look_holds_off_a_terminal_worker_until_its_pass_ends(workstation, handshake):
    go = handshake.stop_next_page_after_its_look()
    answer = background(workstation.page)
    assert handshake.page_looked.wait(WAIT_S)
    # The page found no terminal worker. One starts now, before the page's pass goes on.
    terminal = Terminal(workstation.home, workstation.transport)
    handshake.until_the_worker_waits_or_starts_a_pass()
    assert handshake.passes == 0
    assert terminal.report() == WAITING
    go.set()
    status, _, body = answer()
    assert (status, body["captured"], body["gaps"]) == (200, 1, 0)
    # No overlap: the worker's first pass captured after the page's had ended, finding the watch done.
    first = terminal.report()
    assert (first["runs"], first["capture"]["attempts"], first["failed"]) == ([RUN], ZERO, {})
    assert "capture_error" not in first
    terminal.stop()


def test_a_single_terminal_pass_that_starts_during_a_page_pass_waits_for_it_says_so_and_runs(
    workstation, handshake, capsys
):
    release, answer = held_page_pass(workstation)
    once = background(lambda: observation_scheduler.main(["--once"]))
    handshake.until_the_worker_waits_or_starts_a_pass()
    assert handshake.passes == 0
    release.set()
    assert answer()[0] == 200
    assert once() == 0
    waiting, report = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert waiting == WAITING
    assert (report["runs"], report["capture"]["attempts"]) == ([RUN], ZERO)
    status, _, body = workstation.page()
    assert (status, body["attempts"]) == (200, ZERO)


def test_the_hourly_tick_checks_a_paper_run_while_a_page_pass_runs(workstation, monkeypatch):
    checked, actions = PredictionRuns.command, []

    def spy(self, action, body):
        actions.append(action)
        return checked(self, action, body)

    monkeypatch.setattr(PredictionRuns, "command", spy)
    release, answer = held_page_pass(workstation)
    clients = {p: _provider(p, workstation.transport) for p in ("kalshi", "polymarket")}
    # The page pass holds the page and capture locks. The tick needs neither, and a page pass checks no run.
    assert tick_scheduled_predictions(workstation.home, providers=clients) == 0
    assert actions == ["tick"]
    release.set()
    status, _, body = answer()
    assert (status, body["captured"]) == (200, 1)
    assert actions == ["tick"]


def first_line(process):
    """The process's first line of output, or "" if it wrote none within WAIT_S."""
    box = queue.Queue()
    threading.Thread(target=lambda: box.put(process.stdout.readline()), daemon=True).start()
    try:
        return box.get(timeout=WAIT_S)
    except queue.Empty:
        return ""


def test_a_crashed_terminal_worker_frees_its_locks_for_the_page_and_the_next_worker(workstation):
    # Offline, the worker in its own process reads nothing. It still holds its locks from start to exit.
    env = {**os.environ, "KRELLBOT_HOME": str(workstation.home), "KRELLBOT_PREDICTIONS_OFFLINE": "1"}
    worker = subprocess.Popen(
        [sys.executable, "-m", "krellbot.application.observation_scheduler"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        line = first_line(worker)
        if not line:
            worker.kill()
            worker.wait(WAIT_S)
            pytest.fail("The terminal worker wrote nothing: " + worker.stderr.read())
        assert json.loads(line) == {"offline": True, "runs": []}
        assert refused(workstation.page())
        worker.kill()  # As a crash: no clean-up runs.
        worker.wait(WAIT_S)
    finally:
        if worker.poll() is None:
            worker.kill()
            worker.wait(WAIT_S)
        worker.stdout.close()
        worker.stderr.close()
    # Windows can free a dead process's byte-range locks a moment after wait() returns.
    deadline = time.monotonic() + WAIT_S
    while refused(answer := workstation.page()):
        assert time.monotonic() < deadline, "The crashed worker's lock was never freed."
        time.sleep(0.05)
    assert (answer[0], answer[2]["captured"]) == (200, 1)
    wait_until(workstation.home, TERMINAL_LOCK, held=False)
    terminal = Terminal(workstation.home, workstation.transport)
    assert terminal.report()["runs"] == [RUN]
    terminal.stop()
