"""A pass from the Markets page is one pass of the observation worker: one lock, one request budget, one archive.

Each scenario runs once through the workstation route and once through the terminal worker's own code path, on
another home with the same dated venue fixtures, and both must leave the same archive and provider pause records.
"""

import json
from types import SimpleNamespace

import pytest

from krellbot.application import observation_scheduler
from krellbot.application.observation_scheduler import ObservationScheduler
from krellbot.application.observation_store import ObservationStore
from krellbot.application.prediction_runs import PredictionRuns
from krellbot.application.watchlist import change_watchlist
from krellbot.predictions.public_http import PredictionReadError
from krellbot.run.lock import TickLock
from tests.test_forecast_lock_interrupted_archive import leave_hot_journal
from tests.test_forecast_registry import post
from tests.test_kalshi_public_markets import MARKET as KALSHI_ID
from tests.test_markets_read_api import session
from tests.test_ns06_api import _build_app
from tests.test_prediction_market_workflow import VenueFixtures, command, config

PASS = "/api/v1/prediction-watchlist/observation-pass"
CAPTURE = "/api/v1/prediction-watchlist/capture"
ZERO = {"kalshi": 0, "polymarket": 0}
KEYS = (("kalshi", KALSHI_ID), ("polymarket", "123"))
BUSY = {"error": {"code": "capture_busy", "message": "Another capture pass is still running."}}
RUNNING = {
    "error": {
        "code": "observation_pass_running",
        "message": "Another pass from the Markets page is still running in this home.",
    }
}
RATE_LIMITED = PredictionReadError(
    429, "prediction_rate_limited", "The provider is busy. Try again shortly.", retry_after=30
)
# What the public transport raises when a provider does not answer within its five seconds.
TIMED_OUT = PredictionReadError(503, "prediction_unavailable", "Public market data is unavailable.")


class Venues(VenueFixtures):
    """Dated public venue fixtures. ``down`` makes every request to that provider's hosts fail as given."""

    def __init__(self):
        super().__init__()
        self.down = {}

    def get_json(self, url):
        provider = "kalshi" if "kalshi" in url else "polymarket"
        if provider in self.down:
            self.calls.append(url)
            self.ms += 1000
            raise self.down[provider]
        return super().get_json(url)


@pytest.fixture
def venues(monkeypatch):
    """A new set of venue fixtures for each home. The newest one drives the clock, as each request moves it."""
    current = [Venues()]
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    monkeypatch.setattr("time.time", lambda: current[-1].ms / 1000)
    monkeypatch.setattr("time.time_ns", lambda: current[-1].ms * 1_000_000)

    def fresh():
        current.append(Venues())
        return current[-1]

    return fresh


def watch(home, keys=KEYS):
    for provider, market_id in keys:
        change_watchlist(home, {"action": "save", "provider": provider, "market_id": market_id, "title": market_id})


def page(home, transport):
    """The Markets page: an authenticated workstation session that asks for one pass at a time."""
    app = _build_app(home)
    app.state.krellbot.prediction_transport = transport
    headers = session(app)
    return SimpleNamespace(app=app, headers=headers, run=lambda: post(app, PASS, headers, {}))


def terminal(home, transport, monkeypatch):
    """The terminal worker's pass, `step` as the scheduler runs it, with no paper checks, on its own transport."""
    monkeypatch.setattr(observation_scheduler, "PublicPredictionTransport", lambda provider: transport)
    return ObservationScheduler(home).step(check_budgets=ZERO)


def archive(home, keys=KEYS):
    store = ObservationStore(home)
    return {key: store.history(*key) for key in keys}


def pauses(home):
    return {path.name: path.read_bytes() for path in sorted((home / "run").glob("observation-backoff-*.json"))}


def windows(home):
    return {
        path.name: json.loads(path.read_bytes()) for path in sorted((home / "run").glob("observation-requests-*.json"))
    }


def answer(report):
    """What the route answers for a pass the terminal worker reported."""
    return {**report["capture"], "paused": report["paused"]}


def test_a_pass_records_what_the_terminal_worker_records_one_due_watch_per_venue(tmp_path, venues, monkeypatch):
    # A second Kalshi watch is due too, but a pass attempts one due watch per venue, as the worker's does.
    keys = (*KEYS, ("kalshi", "KXZZZ-26DEC-T1"))
    transport = venues()
    watch(tmp_path / "page", keys)
    status, extra, body = page(tmp_path / "page", transport).run()
    assert (status, extra["cache-control"]) == (200, "no-store")
    assert body == {
        "attempts": {"kalshi": 1, "polymarket": 1},
        "captured": 2,
        "gaps": 0,
        "backlog": {"kalshi": 1, "polymarket": 0},
        "paused": [],
    }
    transport = venues()
    watch(tmp_path / "terminal", keys)
    assert answer(terminal(tmp_path / "terminal", transport, monkeypatch)) == body
    assert archive(tmp_path / "page", keys) == archive(tmp_path / "terminal", keys)


def test_a_pass_reserves_each_request_in_the_shared_window_and_skips_a_paused_venue(tmp_path, venues):
    transport = venues()
    watch(tmp_path)
    window = tmp_path / "run" / "observation-requests-kalshi.json"
    asked = Venues.get_json

    def reserved_first(self, url):
        if "kalshi" in url:
            # The start is in the window the terminal worker reads, before the request leaves.
            assert self.ms in json.loads(window.read_bytes())
        return asked(self, url)

    transport.get_json = reserved_first.__get__(transport)
    # Polymarket failed a moment ago for another collector, which paused it for 30 seconds.
    (tmp_path / "run").mkdir(exist_ok=True)
    (tmp_path / "run" / "observation-backoff-polymarket.json").write_text(json.dumps([1, transport.ms + 30_000]))
    status, _, body = page(tmp_path, transport).run()
    assert status == 200
    assert body["paused"] == ["polymarket"]
    assert (body["attempts"], body["backlog"]) == ({"kalshi": 1, "polymarket": 0}, {"kalshi": 0, "polymarket": 1})
    assert transport.calls and all("kalshi" in url for url in transport.calls)
    assert [len(rows) for rows in archive(tmp_path).values()] == [1, 0]


@pytest.mark.parametrize("failure", [RATE_LIMITED, TIMED_OUT], ids=["rate-limited", "timed-out"])
def test_a_failed_read_records_a_gap_and_pauses_that_venue_as_the_terminal_worker_does(
    tmp_path, venues, monkeypatch, failure
):
    homes = {}
    for name in ("page", "terminal"):
        home = tmp_path / name
        transport = venues()
        watch(home)
        transport.down["polymarket"] = failure
        workstation = page(home, transport) if name == "page" else None
        reports = []
        for _ in range(2):
            if workstation:
                status, _, body = workstation.run()
                assert status == 200
                reports.append(body)
            else:
                reports.append(answer(terminal(home, transport, monkeypatch)))
        first, second = reports
        assert (first["captured"], first["gaps"], first["paused"]) == (1, 1, [])
        # The next pass asks the paused venue nothing, and the other venue's watch is not due yet.
        assert (second["attempts"], second["paused"]) == (ZERO, ["polymarket"])
        assert sum("polymarket" in url for url in transport.calls) == 1
        homes[name] = (reports, archive(home), pauses(home))
    assert homes["page"] == homes["terminal"]
    _, rows, paused = homes["page"]
    assert [row["gap"] for row in rows["polymarket", "123"]] == ["read_failed"]
    assert list(paused) == ["observation-backoff-polymarket.json"]


def test_a_second_pass_or_a_capture_due_during_a_pass_is_refused_and_nothing_is_captured_twice(tmp_path, venues):
    transport = venues()
    watch(tmp_path)
    workstation = page(tmp_path, transport)
    during = []
    asked = Venues.get_json

    def interrupted(self, url):
        if not during:
            # Another tab's pass, then a Capture due button, while this pass holds the worker and capture locks.
            during.append(workstation.run())
            during.append(post(workstation.app, CAPTURE, workstation.headers, {"kalshi": 5}))
        return asked(self, url)

    transport.get_json = interrupted.__get__(transport)
    status, _, body = workstation.run()
    assert (status, body["captured"], body["gaps"]) == (200, 2, 0)
    assert [(status, refusal) for status, _, refusal in during] == [(409, RUNNING), (409, BUSY)]
    # Right after it, nothing is due: each watch is due again 15 seconds after its capture.
    status, _, again = workstation.run()
    assert (status, again["attempts"], again["captured"]) == (200, ZERO, 0)
    assert [len(rows) for rows in archive(tmp_path).values()] == [1, 1]


def test_a_pass_while_a_capture_due_holds_the_capture_lock_answers_busy_and_captures_nothing(tmp_path, venues):
    transport = venues()
    watch(tmp_path)
    workstation = page(tmp_path, transport)
    with TickLock(tmp_path, "observation-capture") as locked:
        assert locked
        status, extra, body = workstation.run()
    assert (status, body, extra["cache-control"]) == (409, BUSY, "no-store")
    assert transport.calls == []
    assert not ObservationStore.exists(tmp_path) or archive(tmp_path) == {key: [] for key in KEYS}
    status, _, body = workstation.run()
    assert (status, body["captured"]) == (200, 2)


def test_a_pass_never_takes_the_worker_lock_so_it_cannot_stop_a_worker_holding_it(tmp_path, venues):
    # A terminal worker of an earlier build holds only this lock while it checks runs. A page pass never meets it.
    transport = venues()
    watch(tmp_path)
    workstation = page(tmp_path, transport)
    with TickLock(tmp_path, "observation-worker") as locked:
        assert locked
        status, _, body = workstation.run()
        assert (status, body["captured"]) == (200, 2)
        with TickLock(tmp_path, "observation-worker") as again:
            assert not again


@pytest.mark.parametrize(("spent", "kalshi"), [(9, [None]), (10, ["read_failed"])], ids=["one slot free", "full"])
def test_a_pass_starts_at_most_ten_requests_to_a_provider_in_any_second(tmp_path, venues, monkeypatch, spent, kalshi):
    transport = venues()
    watch(tmp_path)
    workstation = page(tmp_path, transport)
    # Another collector started this many Kalshi requests this second. The fixture clock stands still until a
    # request leaves, so no slot frees while the pass waits: it is refused at once instead of after two seconds.
    monkeypatch.setattr(observation_scheduler, "WAIT_S", 0)
    (tmp_path / "run").mkdir(exist_ok=True)
    (tmp_path / "run" / "observation-requests-kalshi.json").write_text(json.dumps([transport.ms] * spent))
    status, _, body = workstation.run()
    assert (status, body["attempts"]) == (200, {"kalshi": 1, "polymarket": 1})
    assert [row["gap"] for row in archive(tmp_path)["kalshi", KALSHI_ID]] == kalshi
    asked = [url for url in transport.calls if "kalshi" in url]
    assert bool(asked) == (spent < 10)
    # A request refused for want of a local slot is no provider failure, so nothing pauses Kalshi.
    assert pauses(tmp_path) == {}


def test_an_unfinished_archive_write_is_cleared_by_the_next_pass_as_the_terminal_worker_clears_it(
    tmp_path, venues, monkeypatch
):
    results = {}
    for name in ("page", "terminal"):
        home = tmp_path / name
        transport = venues()
        watch(home)
        workstation = page(home, transport) if name == "page" else None

        def run(home=home, transport=transport, workstation=workstation):
            if workstation is None:
                return answer(terminal(home, transport, monkeypatch))
            status, _, body = workstation.run()
            assert status == 200
            return body

        first = run()
        # The workstation stopped part way through an archive write.
        journal = leave_hot_journal(ObservationStore(home))
        # Both watches are due again, and the next pass is on time.
        transport.ms += 15_000
        second = run()
        assert not journal.exists()
        results[name] = ([first, second], archive(home))
    assert results["page"] == results["terminal"]
    (_, second), rows = results["page"]
    assert (second["captured"], second["gaps"]) == (2, 0)
    assert [[row["gap"] for row in series] for series in rows.values()] == [[None, None], [None, None]]


def test_due_times_request_windows_and_pauses_survive_a_restart_of_the_workstation(tmp_path, venues, monkeypatch):
    results = {}
    for name in ("page", "terminal"):
        home = tmp_path / name
        transport = venues()
        watch(home)
        transport.down["polymarket"] = RATE_LIMITED

        def run(home=home, transport=transport, name=name):
            # A new workstation, or a new terminal worker, for every pass: each pass follows a restart.
            if name == "terminal":
                return answer(terminal(home, transport, monkeypatch))
            status, _, body = page(home, transport).run()
            assert status == 200
            return body

        reports = [run()]
        asked, spent = len(transport.calls), windows(home)
        reports.append(run())
        # After the restart: the Kalshi watch is not due again yet, and Polymarket's 30-second pause still holds.
        assert (reports[1]["attempts"], reports[1]["paused"], len(transport.calls)) == (ZERO, ["polymarket"], asked)
        # The request windows the first pass spent are still there after the restart, untouched by the second.
        assert windows(home) == spent and set(spent) == {
            "observation-requests-kalshi.json",
            "observation-requests-polymarket.json",
        }
        assert all(spent.values())
        transport.ms += 31_000
        del transport.down["polymarket"]
        reports.append(run())
        results[name] = (reports, archive(home), pauses(home), windows(home))
    assert results["page"] == results["terminal"]
    reports, rows, paused, _ = results["page"]
    # Both captures land more than an interval after they were due, so each also records a missed interval.
    assert reports[2] == {
        "attempts": {"kalshi": 1, "polymarket": 1},
        "captured": 2,
        "gaps": 2,
        "backlog": ZERO,
        "paused": [],
    }
    assert [row["gap"] for row in rows["kalshi", KALSHI_ID]] == [None, "missed_interval"]
    assert [row["gap"] for row in rows["polymarket", "123"]] == ["read_failed", "missed_interval"]
    assert paused == {}


def test_a_pass_checks_or_values_no_paper_run_works_out_no_age_and_changes_only_the_archive_and_budgets(
    tmp_path, venues, monkeypatch
):
    transport = venues()
    watch(tmp_path)
    workstation = page(tmp_path, transport)
    command(workstation.app, workstation.headers, "arm", **config("kalshi"))
    commands = []
    checked, valued, aged = PredictionRuns.command, PredictionRuns.status_each, observation_scheduler.observation_age

    def spy(self, action, body):
        commands.append(action)
        return checked(self, action, body)

    def values(self):
        commands.append("value every run")
        return valued(self)

    def age(*args):
        commands.append("observation age")
        return aged(*args)

    monkeypatch.setattr(PredictionRuns, "command", spy)
    monkeypatch.setattr(PredictionRuns, "status_each", values)
    monkeypatch.setattr(observation_scheduler, "observation_age", age)
    before = {
        path.relative_to(tmp_path).as_posix(): path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()
    }
    status, _, body = workstation.run()
    assert (status, body["captured"]) == (200, 2)
    assert commands == []
    after = {path.relative_to(tmp_path).as_posix(): path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    changed = {name for name in before.keys() | after.keys() if before.get(name) != after.get(name)}
    assert changed and all(
        name.startswith(("markets/observations-v1.sqlite3", "run/observation-")) for name in changed
    ), sorted(changed)
    # The run was due: the terminal worker's own pass, with its paper checks and age report, checks it.
    monkeypatch.setattr(observation_scheduler, "PublicPredictionTransport", lambda provider: transport)
    report = ObservationScheduler(tmp_path).step()
    assert report["runs"] == ["weather-kalshi"] and "age" in report
    assert commands == ["value every run", "tick", "observation age"]
