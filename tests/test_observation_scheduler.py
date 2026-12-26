"""The continuous worker has finite independent public read budgets and the same minute tick keys."""

import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import pytest

from krellbot.application import global_loss, observation_scheduler
from krellbot.application.observation_scheduler import (
    BUSY_S,
    HOUR_MS,
    OBSERVE_MS,
    WAIT_S,
    ObservationScheduler,
    RequestWindow,
    WorkerBusy,
    main,
)
from krellbot.application.prediction_runs import PredictionRuns
from krellbot.application.watchlist import change_watchlist
from krellbot.data.kalshi_public import BASE_URL
from krellbot.predictions.public_http import PredictionReadError
from krellbot.run.lock import TickLock
from krellbot.storage.outbox import Outbox
from tests.test_kalshi_public_markets import MARKET as KALSHI_ID
from tests.test_prediction_market_workflow import VenueFixtures, config

pytest_plugins = ["tests.test_prediction_run_recovery"]
RUN = "weather-kalshi"


def test_read_budget_is_independent_per_provider_and_persists_before_dispatch(tmp_path):
    now = 123_000
    path = tmp_path / "run" / "observation-requests-kalshi.json"
    calls, pauses = [], []

    class Read:
        def get_json(self, url):
            calls.append((url, now))
            if url != "other":
                assert now in json.loads(path.read_bytes())
            if url == "down":
                raise TimeoutError
            return {"value": 1}

        def get_json_with_metadata(self, url):
            return self.get_json(url), None

    def wait(seconds):
        nonlocal now
        pauses.append(seconds)
        now += round(seconds * 1000)

    def limited(name):
        return RequestWindow(tmp_path, name, Read(), limit=2, clock_ms=lambda: now, sleep=wait)

    assert limited("kalshi").get_json("first") == {"value": 1}
    with pytest.raises(TimeoutError):
        limited("kalshi").get_json_with_metadata("down")
    assert limited("polymarket").get_json("other") == {"value": 1}
    assert pauses == []
    # A full second waits for its oldest slot instead of refusing.
    assert limited("kalshi").get_json("later") == {"value": 1}
    assert pauses == [1.0]
    assert calls == [("first", 123_000), ("down", 123_000), ("other", 123_000), ("later", 124_000)]


def test_busy_allocation_and_least_recently_checked_rotation_across_restarts(tmp_path, fixture):
    svc, clock, _, config = fixture
    for i in range(6):
        svc.command("arm", {**config, "run_id": f"run-{i}"})

    def run():
        return ObservationScheduler(tmp_path, providers=svc.providers, clock_ms=clock).step(
            check_budgets={"kalshi": 2}, capture_budgets={}
        )["runs"]

    with TickLock(tmp_path, "prediction-run-0") as locked:
        assert locked
        assert run() == ["run-1", "run-2"]
    assert run() == ["run-0", "run-3"]
    assert run() == ["run-4", "run-5"]
    assert run() == []
    assert len([r for r in svc.status()["runs"] if r["last_check_ms"] > 0]) == 6
    clock.ms += 61_000
    assert len(run()) == 2


def test_stopped_position_serviced_once_until_flat_even_frozen(tmp_path, fixture):
    from krellbot.application import live_gate

    svc, clock, client, config = fixture
    svc.command("arm", config)
    assert svc.command("tick", {"run_id": "forecast", "request_id": "first"})["last_decision"]["status"] == "filled"
    svc.command("stop", {"run_id": "forecast"})
    live_gate.engage_kill(tmp_path, reason="testing", now=1)
    client.final = True
    clock.ms += OBSERVE_MS
    worker = ObservationScheduler(tmp_path, providers=svc.providers, clock_ms=clock)
    assert worker.step()["runs"] == ["forecast"]
    after = svc.status()["runs"][0]
    assert after["last_decision"]["status"] == "settled"
    clock.ms += 61_000
    assert worker.step()["runs"] == []
    assert after["account"]["cash"] == svc.status()["runs"][0]["account"]["cash"]


def test_loop_releases_lock_and_waits_between_passes(tmp_path, monkeypatch):
    monkeypatch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
    pauses = []
    worker = ObservationScheduler(tmp_path)

    def wait(seconds):
        pauses.append(seconds)
        return len(pauses) == 3

    worker.serve(wait=wait)
    assert pauses == [1, 1, 1]
    with TickLock(tmp_path, "observation-worker") as available:
        assert available


class Recorder:
    def __init__(self):
        self.calls = []

    def get_json(self, url):
        self.calls.append(url)
        return {}


class Venues(VenueFixtures):
    """Public replies that take no time. The clock moves only when the worker waits."""

    def __init__(self, home):
        super().__init__()
        self.home, self.starts, self.errors = home, [], {}

    def get_json(self, url):
        provider = "kalshi" if url.startswith(BASE_URL + "/") else "polymarket"
        window = json.loads((self.home / "run" / f"observation-requests-{provider}.json").read_bytes())
        assert self.ms in window  # The slot is written down before the request starts.
        self.starts.append((provider, self.ms))
        for part, error in self.errors.items():
            if part in url:
                raise error
        ms = self.ms
        try:
            return super().get_json(url)
        finally:
            self.ms = ms

    def sleep(self, seconds):
        self.ms += round(seconds * 1000)

    def busiest_second(self, provider):
        times = [t for p, t in self.starts if p == provider]
        return max((sum(t - 1000 < u <= t for u in times) for t in times), default=0)


@pytest.fixture
def venues(tmp_path, monkeypatch):
    venues = Venues(tmp_path)
    monkeypatch.delenv("KRELLBOT_PREDICTIONS_OFFLINE", raising=False)
    monkeypatch.setattr(time, "time", lambda: venues.ms / 1000)
    monkeypatch.setattr(time, "time_ns", lambda: venues.ms * 1_000_000)
    monkeypatch.setattr(observation_scheduler, "PublicPredictionTransport", lambda provider: venues)
    return venues


def observer(home, venues, reads=10):
    """The real worker and request windows over fixture replies."""
    limits = {"kalshi": reads, "polymarket": reads}
    return ObservationScheduler(home, limits=limits, clock_ms=lambda: venues.ms, sleep=venues.sleep)


def watch(home):
    change_watchlist(home, {"action": "save", "provider": "kalshi", "market_id": KALSHI_ID, "title": "Question"})


def edit_run(home, run_id, **changes):
    with closing(sqlite3.connect(home / "ops.sqlite")) as db:
        (payload,) = db.execute("SELECT payload FROM prediction_runs WHERE id=?", (run_id,)).fetchone()
        payload = json.dumps(json.loads(payload) | changes)
        db.execute("UPDATE prediction_runs SET payload=? WHERE id=?", (payload, run_id))
        db.commit()


def test_a_request_waits_at_most_two_seconds_for_a_stuck_clock_or_a_busy_lock(tmp_path):
    read, pauses = Recorder(), []

    def wait(seconds):
        pauses.append(seconds)
        with TickLock(tmp_path, "observation-requests-kalshi") as free:
            assert free  # Waiting never holds the request lock.

    stuck = RequestWindow(tmp_path, "kalshi", read, limit=1, clock_ms=lambda: 5_000, sleep=wait)
    stuck.get_json("first")
    with pytest.raises(PredictionReadError) as refused:
        stuck.get_json("second")
    assert refused.value.code == "local_read_budget" and pauses == [1.0, 1.0]
    pauses.clear()
    busy = RequestWindow(tmp_path, "polymarket", read, limit=1, clock_ms=lambda: 5_000, sleep=pauses.append)
    with TickLock(tmp_path, "observation-requests-polymarket") as held:
        assert held
        with pytest.raises(PredictionReadError, match="slot"):
            busy.get_json("third")
    assert read.calls == ["first"] and set(pauses) == {BUSY_S} and sum(pauses) <= WAIT_S


@pytest.mark.parametrize(
    "damage",
    [b"", b"[1,", b"{}", b'["1"]', b"[-1]", b"[true]", b"[" * 70_000, "refused"],
    ids=["empty", "cut", "object", "text", "negative", "boolean", "deep", "refused"],
)
def test_an_unreadable_budget_counts_as_full_for_one_second_then_is_replaced(tmp_path, monkeypatch, damage):
    now, pauses, read = [9_000], [], Recorder()
    path = tmp_path / "run" / "observation-requests-kalshi.json"
    path.parent.mkdir()
    path.write_bytes(b"[]" if damage == "refused" else damage)
    if damage == "refused":
        real, refusals = open, []

        def refuse(file, *args, **kwargs):
            if Path(file) == path and not refusals:
                refusals.append(file)
                raise PermissionError(13, "Permission denied")
            return real(file, *args, **kwargs)

        monkeypatch.setattr(observation_scheduler, "open", refuse, raising=False)

    def wait(seconds):
        pauses.append(seconds)
        now[0] += round(seconds * 1000)

    other = RequestWindow(tmp_path, "polymarket", read, limit=3, clock_ms=lambda: now[0], sleep=wait)
    assert other.get_json("other") == {} and pauses == []
    window = RequestWindow(tmp_path, "kalshi", read, limit=3, clock_ms=lambda: now[0], sleep=wait)
    assert window.get_json("kalshi") == {}
    assert pauses == [1.0] and json.loads(path.read_bytes()) == [10_000]


def test_a_clock_step_back_frees_spent_slots_within_a_second(tmp_path):
    now, pauses = [3_605_000], []

    def wait(seconds):
        pauses.append(seconds)
        now[0] += round(seconds * 1000)

    window = RequestWindow(tmp_path, "kalshi", Recorder(), limit=2, clock_ms=lambda: now[0], sleep=wait)
    window.get_json("a")
    window.get_json("b")
    now[0] = 5_000  # The system clock steps back an hour.
    window.get_json("c")
    assert pauses == [1.0]
    assert json.loads((tmp_path / "run" / "observation-requests-kalshi.json").read_bytes()) == [6_000]


@pytest.mark.parametrize("value", ["0", "-1", "101", "1.5", "ten"])
def test_request_limits_outside_one_to_one_hundred_are_refused_briefly(tmp_path, capsys, value):
    with pytest.raises(SystemExit) as stopped:
        main(["--once", "--kalshi-reads", value])
    assert stopped.value.code == 2
    assert capsys.readouterr().err.strip().endswith("argument --kalshi-reads: use a whole number from 1 to 100")
    with pytest.raises(ValueError, match="Use 1 to 100 public requests per second"):
        RequestWindow(tmp_path, "kalshi", Recorder(), limit=0, clock_ms=lambda: 0)


def test_one_request_per_second_still_lets_every_check_and_capture_decide(tmp_path, venues):
    work = observer(tmp_path, venues, reads=1)
    work.runs.command("arm", config("kalshi"))
    work.runs.command("arm", config("kalshi", run_id="second"))
    watch(tmp_path)
    report = work.step()
    assert report["runs"] == ["second", RUN] and report["failed"] == {}
    assert report["capture"]["captured"] == 1 and report["capture"]["gaps"] == 0
    decisions = {run["run_id"]: run["last_decision"] for run in work.runs.status()["runs"]}
    assert decisions["second"]["status"] == "filled"
    assert decisions[RUN]["reason"] == "market_owned_by_another_strategy"
    assert venues.busiest_second("kalshi") == 1 and len(venues.starts) > 10


def test_one_bad_run_is_named_while_other_runs_and_captures_continue(tmp_path, venues):
    work = observer(tmp_path, venues)
    for run_id, market in (("broken", KALSHI_ID), ("late", KALSHI_ID), ("odd", "KXODD-26DEC-T1"), (RUN, KALSHI_ID)):
        work.runs.command("arm", config("kalshi", run_id=run_id, market_id=market))
    edit_run(tmp_path, "broken", capital="11")
    edit_run(tmp_path, "late", last_check_ms="soon")
    venues.errors = {"KXODD": RuntimeError("unexpected reply")}
    watch(tmp_path)
    report = work.step(check_budgets={"kalshi": 3})
    assert report["failed"] == {"broken": "ValueError", "late": "ValueError", "odd": "RuntimeError"}
    assert report["runs"] == [RUN] and report["capture"]["captured"] == 1
    with pytest.raises(ValueError, match="differs from its pack"):
        PredictionRuns(tmp_path, {}).status()  # The workstation's status route still reports the bad row.


def test_runs_that_cannot_be_listed_never_stop_captures_or_the_reverse(tmp_path, venues):
    work = observer(tmp_path, venues)
    work.runs.command("arm", config("kalshi"))
    watch(tmp_path)
    with TickLock(tmp_path, "observation-capture") as held:
        assert held
        report = work.step()
    assert report["runs"] == [RUN] and report["capture_error"] == "BlockingIOError"
    (tmp_path / "ops.sqlite").write_bytes(b"not a database")
    venues.ms += 60_000
    report = work.step()
    assert report["runs_error"] == "DatabaseError" and report["capture"]["captured"] == 1


@pytest.mark.parametrize("reason", ["open", "frozen", "closed"])
def test_an_armed_run_that_cannot_buy_now_is_checked_every_four_minutes(tmp_path, venues, reason):
    from krellbot.application import live_gate

    work = observer(tmp_path, venues)
    expires = venues.ms + 600_000
    work.runs.command("arm", config("kalshi", probability_yes="0.5", expires_at_ms=expires))
    if reason == "frozen":
        live_gate.engage_kill(tmp_path, reason="testing", now=1)
    if reason == "closed":
        venues.kalshi = {**venues.kalshi, "status": "closed"}
    assert work.step()["runs"] == [RUN]
    start = work.runs.status()["runs"][0]["last_check_ms"]
    venues.ms = start + 60_000
    assert work.step()["runs"] == ([RUN] if reason == "open" else [])
    venues.ms = start + OBSERVE_MS
    assert work.step()["runs"] == [RUN]


def test_a_holding_is_checked_every_four_minutes_until_a_correction_settles(tmp_path, venues):
    work = observer(tmp_path, venues)
    work.runs.command("arm", config("kalshi"))
    assert work.step()["runs"] == [RUN]
    start = work.runs.status()["runs"][0]["last_check_ms"]
    checked = []
    for minute in range(1, 9):
        venues.ms = start + minute * 60_000
        checked += [minute] if work.step()["runs"] else []
    assert checked == [4, 8]
    # The settled market is amended, and the hourly check sees it. Then the run is stopped, and its
    # unresolved position is still checked.
    for status, result, position, wait in (
        ("finalized", "yes", "settled", OBSERVE_MS),
        ("amended", "yes", "unresolved", HOUR_MS),
        ("stop", None, "unresolved", OBSERVE_MS),
        ("finalized", "no", "settled", OBSERVE_MS),
    ):
        if status == "stop":
            work.runs.command("stop", {"run_id": RUN})
        else:
            venues.kalshi = {**venues.kalshi, "status": status, "result": result}
        venues.ms += wait
        assert work.step()["runs"] == [RUN]
        assert work.runs.status()["runs"][0]["account"]["positions"][0]["status"] == position
    venues.ms += OBSERVE_MS
    assert work.step()["runs"] == []


@pytest.mark.parametrize(
    ("case", "pace"),
    [("settled", 3600), ("expired", 3600), ("held after expiry", 240), ("not yet open", 240)],
)
def test_an_armed_run_that_can_never_buy_again_and_holds_nothing_is_checked_hourly(tmp_path, venues, case, pace):
    work = observer(tmp_path, venues)
    expires = venues.ms + (10 * HOUR_MS if case in ("settled", "not yet open") else 60_000)
    probability = "0.5" if case == "expired" else "0.9"
    work.runs.command("arm", config("kalshi", probability_yes=probability, expires_at_ms=expires))
    if case == "not yet open":
        venues.kalshi = {**venues.kalshi, "status": "initialized"}
    assert work.step()["runs"] == [RUN]
    if case == "settled":
        venues.kalshi = {**venues.kalshi, "status": "finalized", "result": "yes"}
        venues.ms += OBSERVE_MS
        assert work.step()["runs"] == [RUN]
    run = work.runs.status()["runs"][0]
    positions = [(p["status"], p["quantity"] != "0") for p in run["account"]["positions"]]
    expected = {"settled": [("settled", False)], "held after expiry": [("open", True)]}
    assert positions == expected.get(case, []) and run["account"]["reserved"] == "0"
    venues.ms = run["last_check_ms"] + pace * 1000 - 1000
    assert work.step()["runs"] == []
    venues.ms = run["last_check_ms"] + pace * 1000
    assert work.step()["runs"] == [RUN]


def test_a_frozen_run_turns_hourly_the_moment_its_forecast_expires(tmp_path, venues):
    from krellbot.application import live_gate

    work = observer(tmp_path, venues)
    start = venues.ms
    work.runs.command("arm", config("kalshi", expires_at_ms=start + OBSERVE_MS))
    live_gate.engage_kill(tmp_path, reason="testing", now=1)
    assert work.step()["runs"] == [RUN]
    assert work.runs.status()["runs"][0]["last_check_ms"] == start
    # The four-minute pace of a frozen run would check it now, but its forecast expires this millisecond.
    venues.ms = start + OBSERVE_MS
    assert work.step()["runs"] == []
    venues.ms = start + 3_600_000
    assert work.step()["runs"] == [RUN]


def test_an_expired_run_that_still_reserves_cash_keeps_the_four_minute_pace(tmp_path, venues, monkeypatch):
    work = observer(tmp_path, venues)
    start = venues.ms
    work.runs.command("arm", config("kalshi", expires_at_ms=start + 120_000))
    venues.errors = {"/orderbook": PredictionReadError(503, "prediction_unavailable", "Unavailable")}
    assert work.step()["runs"] == [RUN]  # A refused check sets the last check time.
    venues.errors = {}
    dispatch = Outbox.dispatch

    def power_loss(box, coid, body, send, **kwargs):
        def lost(*_args):
            raise RuntimeError("interrupted")

        return dispatch(box, coid, body, lost, **kwargs)

    monkeypatch.setattr(Outbox, "dispatch", power_loss)
    venues.ms = start + 60_000
    assert work.step()["failed"] == {RUN: "RuntimeError"}
    monkeypatch.setattr(Outbox, "dispatch", dispatch)
    assert work.runs.status()["runs"][0]["account"]["reserved"] != "0"
    # The forecast expires at two minutes, but the reserved cash keeps the four-minute pace.
    venues.ms = start + OBSERVE_MS - 1000
    assert work.step()["runs"] == []
    venues.ms = start + OBSERVE_MS
    assert work.step()["runs"] == [RUN]
    assert work.runs.status()["runs"][0]["account"]["reserved"] == "0"


def test_a_failed_check_still_uses_its_slot_in_the_pass(tmp_path, venues):
    work = observer(tmp_path, venues)
    work.runs.command("arm", config("kalshi", run_id="odd", market_id="KXODD-26DEC-T1"))
    work.runs.command("arm", config("kalshi"))
    venues.errors = {"KXODD": RuntimeError("unexpected reply")}
    # The failed check spent provider requests, so the next run waits for a later pass.
    report = work.step(check_budgets={"kalshi": 1}, capture_budgets={})
    assert report["failed"] == {"odd": "RuntimeError"} and report["runs"] == []


def test_runs_whose_check_raises_wait_for_the_next_minute_so_a_healthy_run_is_checked(tmp_path, venues):
    work = observer(tmp_path, venues)
    for run_id in ("odd-a", "odd-b"):
        work.runs.command("arm", config("kalshi", run_id=run_id, market_id="KXODD-26DEC-T1"))
    work.runs.command("arm", config("kalshi"))
    venues.errors = {"KXODD": RuntimeError("unexpected reply")}
    tried, command = [], work.runs.command
    work.runs.command = lambda action, body: tried.append(body["run_id"]) or command(action, body)
    failing, start = {"odd-a": "RuntimeError", "odd-b": "RuntimeError"}, venues.ms
    # The failing runs sort first and take both check slots.
    report = work.step(check_budgets={"kalshi": 2}, capture_budgets={})
    assert tried == ["odd-a", "odd-b"] and report["runs"] == [] and report["failed"] == failing
    # For the rest of the minute they are left out but still reported, so the healthy run gets a slot.
    tried.clear()
    report = work.step(check_budgets={"kalshi": 2}, capture_budgets={})
    assert tried == [RUN] and report["runs"] == [RUN] and report["failed"] == failing
    assert venues.ms // 60_000 == start // 60_000
    # The next minute tries them again.
    tried.clear()
    venues.ms = start + 60_000
    report = work.step(check_budgets={"kalshi": 2}, capture_budgets={})
    assert tried == ["odd-a", "odd-b"] and report["runs"] == [] and report["failed"] == failing


@pytest.mark.parametrize(("age", "pace"), [(None, 240), (600, 240), (150, 90), (61, 60), ("corrupt", 60)])
def test_a_loss_limit_checks_holdings_before_their_price_ages_out(tmp_path, venues, age, pace):
    work = observer(tmp_path, venues)
    work.runs.command("arm", config("kalshi"))
    work.step()
    if age == "corrupt":
        (tmp_path / "run" / "paper-loss-v1.json").write_text("{")
    elif age:
        global_loss.save(tmp_path, {"revision": 0, "limits": {"USD": "100"}, "max_age_seconds": age})
    checked = work.runs.status()["runs"][0]["last_check_ms"]
    venues.ms = checked + pace * 1000 - 1000
    assert work.step()["runs"] == []
    venues.ms = checked + pace * 1000
    assert work.step()["runs"] == [RUN]


def test_a_held_price_that_was_not_refreshed_is_retried_until_it_ages_out(tmp_path, venues):
    begin = venues.ms  # A whole minute.
    work = observer(tmp_path, venues)
    work.runs.command("arm", config("kalshi"))
    work.step()
    global_loss.save(tmp_path, {"revision": 0, "limits": {"USD": "100"}, "max_age_seconds": 150})
    # The fill records the held bid one second in. Each check now reads the market but not the book.
    assert work.runs.status()["runs"][0]["last_check_ms"] == begin + 1000
    venues.errors = {"/orderbook": PredictionReadError(503, "prediction_unavailable", "Unavailable")}
    checked = {}
    for second in (91, 120, 180, 210):
        venues.ms = begin + second * 1000
        checked[second] = work.step()["runs"] == [RUN]
    # 91: the 90 s pace. 120: the next minute, as the bid would expire before 181. 180: the bid is stale.
    assert checked == {91: True, 120: True, 180: False, 210: True}


def test_a_stopped_run_that_still_reserves_cash_is_checked_and_released(tmp_path, venues, monkeypatch):
    work = observer(tmp_path, venues)
    work.runs.command("arm", config("kalshi"))
    dispatch = Outbox.dispatch

    def power_loss(box, coid, body, send, **kwargs):
        def lost(*_args):
            raise RuntimeError("interrupted")

        return dispatch(box, coid, body, lost, **kwargs)

    monkeypatch.setattr(Outbox, "dispatch", power_loss)
    assert work.step()["failed"] == {RUN: "RuntimeError"}
    monkeypatch.setattr(Outbox, "dispatch", dispatch)
    edit_run(tmp_path, RUN, state="stopped")
    assert work.runs.status()["runs"][0]["account"]["reserved"] != "0"
    venues.ms += OBSERVE_MS
    assert work.step()["runs"] == [RUN]
    assert work.runs.status()["runs"][0]["account"]["reserved"] == "0"


def test_a_second_worker_exits_without_reading(tmp_path, venues, monkeypatch, capsys):
    work = observer(tmp_path, venues)
    work.runs.command("arm", config("kalshi"))
    watch(tmp_path)
    monkeypatch.setenv("KRELLBOT_HOME", str(tmp_path))
    with TickLock(tmp_path, "observation-worker") as held:
        assert held
        with pytest.raises(WorkerBusy):
            work.serve(wait=lambda seconds: pytest.fail("A busy worker kept looping."))
        assert main(["--once"]) == 1
    assert json.loads(capsys.readouterr().out) == {
        "error": "observation_worker_active",
        "message": "Another observation worker is running in this home.",
    }
    assert venues.calls == []


def test_offline_mode_reads_nothing_for_runs_or_captures(tmp_path, venues, monkeypatch):
    work = observer(tmp_path, venues)
    work.runs.command("arm", config("kalshi"))
    watch(tmp_path)
    monkeypatch.setenv("KRELLBOT_PREDICTIONS_OFFLINE", "1")
    assert work.step() == {"runs": [], "offline": True}
    assert venues.calls == [] and not list((tmp_path / "run").glob("observation-requests-*"))


def test_a_failed_pass_names_its_error_class(tmp_path):
    reports = []
    ObservationScheduler(tmp_path).serve(
        wait=lambda seconds: len(reports) == 2, emit=reports.append, check_budgets={"kalshi": -1}
    )
    assert reports == [{"error": "observation_pass_unavailable", "error_class": "ValueError"}] * 2
