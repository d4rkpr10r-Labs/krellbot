"""A sweep's grid scored by trial workers leaves what one worker leaves (ADR 1159).

With research workers, a parameter and cost grid is scored in a few processes and still recorded by the job, in the
planned order (``trial_workers``, ADR 0711). Each test runs a sweep on one worker and again with workers, and
compares the two. Most stand in for the processes with ``_Pool``: it scores a trial in the job's own thread only when
the job waits for its outcome, and every later trial already sent first, so later trials finish first, with no clock
and no race. A few tests start real spawned processes. Every candle is synthetic local data and every figure a
simulated backtest, never market performance.
"""

from __future__ import annotations

import copy
import json
import multiprocessing
import os
import pickle
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import Future
from concurrent.futures.process import BrokenProcessPool
from contextlib import ExitStack, suppress
from pathlib import Path

import pytest

from krellbot.api import jobs as jobs_module
from krellbot.api import trial_workers
from krellbot.api.jobs import JobManager
from krellbot.application.research import ResearchService
from krellbot.research import holdout_locks
from tests.test_ns06_jobs import _bootstrap_session, _build_app
from tests.test_ordered_trial_workers import _count_pools, _still_locked
from tests.test_research_coverage_manifest import _determinism_inputs
from tests.test_research_sweep_trial_ledger import _cancel_every_job, _holdout, _inputs, _run, _sweep
from tests.test_research_walk_forward import _lock, _reveal_count

# The folder where a spawned worker notes each trial it scores (``_score_and_note``). Spawned processes inherit it.
_NOTES = "KRELLBOT_TEST_GRID_NOTES"
# The file whose appearance lets a held worker go on (``_raise_or_hold``).
_GATE = "KRELLBOT_TEST_GRID_GATE"
# The real scorer. A test swaps it in its own process only; a spawned worker imports this module and calls it.
_REAL_SCORE = trial_workers.score_with_windows
# Two variants that score the same (neither stop is reached), so the earlier one must win.
TIE = [{"path": "risk.stop.pct", "type": "number", "values": [5, 50]}]


def _running(earlier=()) -> list[int]:
    """The child processes still running. One that has ended counts as ended before Python's executor reaps it."""

    from multiprocessing.connection import wait

    return [
        child.pid
        for child in multiprocessing.active_children()
        if child not in earlier and not wait([child.sentinel], 0)
    ]


class _Studies:
    """Run each sweep on a fresh workstation; ``manager`` is the latest one's job manager."""

    def __init__(self, home: Path, monkeypatch) -> None:
        self.home, self.monkeypatch, self.managers = home, monkeypatch, []

    @property
    def manager(self) -> JobManager:
        return self.managers[-1]

    def __call__(self, workers: int, payload: dict, expect: str = "succeeded", *, home: Path | None = None) -> dict:
        self.monkeypatch.setenv("KRELLBOT_RESEARCH_WORKERS", str(workers))
        app = _build_app(home or self.home)
        self.managers.append(app.state.krellbot.jobs)
        key = _run(app, *_bootstrap_session(app), payload, expect=expect)
        view = self.manager.sweep_for(key)["sweep"]
        for row in view["ledger"]:
            assert row.pop("experiment_id") == key
        return view

    def cancel(self) -> None:
        _cancel_every_job(self.manager)


@pytest.fixture
def studies(tmp_path, monkeypatch):
    # The pool's width must not depend on the test machine's processors.
    monkeypatch.setattr(trial_workers.os, "cpu_count", lambda: 4)
    runs = _Studies(tmp_path, monkeypatch)
    yield runs
    for manager in runs.managers:
        manager._stop.set()
        manager._wake.set()
        for worker in manager._workers:
            worker.join(timeout=5)


class _Pool:
    """The trial processes, stood in for in the job's own thread: later trials finish first.

    A trial is scored only when the job waits for its outcome, and every later trial already sent is scored before
    it, newest first. ``sent`` and ``finished`` list trial indices, and ``sizes`` what each trial's work and outcome
    take as bytes between processes. ``refuse``: the trial whose submission fails. ``lose``: the trial whose outcome
    never comes back, as from a process that died. ``on_wait(index)`` runs each time the job waits for a trial,
    ``on_close()`` as the job closes the pool, and ``close_error`` is raised when a failure shuts it early.
    """

    def __init__(self, workers, *, refuse=None, lose=None, on_wait=None, on_close=None, close_error=None) -> None:
        self.workers, self.refuse, self.lose = workers, refuse, lose
        self.on_wait, self.on_close, self.close_error = on_wait, on_close, close_error
        self.sent: list[int] = []
        self.finished: list[int] = []
        self.sizes: list[int] = []
        self.closed = False
        self.in_flight: list[_Outcome] = []

    def submit(self, fn, trial):
        if self.closed:
            raise RuntimeError("cannot schedule new futures after shutdown")
        if trial.index == self.refuse:
            raise RuntimeError("private submission failure")
        self.sent.append(trial.index)
        self.sizes.append(len(pickle.dumps((fn, trial))))
        future = _Outcome(self, fn, trial)
        self.in_flight.append(future)
        return future

    def shutdown(self, wait=True, cancel_futures=False) -> None:
        self.closed = True
        if not wait and self.close_error is not None:
            raise self.close_error
        if wait and self.on_close is not None:
            self.on_close()

    def wait_for(self, future: _Outcome) -> None:
        if self.on_wait is not None:
            self.on_wait(future.trial.index)
        if future.done():
            return
        for outcome in sorted(self.in_flight, key=lambda item: item.trial.index, reverse=True):
            if outcome.trial.index >= future.trial.index:
                outcome.score()


class _Outcome(Future):
    def __init__(self, pool: _Pool, fn, trial) -> None:
        super().__init__()
        self.pool, self.fn, self.trial = pool, fn, trial

    def score(self) -> None:
        self.pool.in_flight.remove(self)
        self.pool.finished.append(self.trial.index)
        if self.trial.index == self.pool.lose:
            self.set_exception(BrokenProcessPool("private process failure"))
            return
        outcome = self.fn(self.trial)
        self.pool.sizes.append(len(pickle.dumps(outcome)))
        self.set_result(outcome)

    def result(self, timeout=None):
        self.pool.wait_for(self)
        return super().result(timeout)


def _stand_in(monkeypatch, **behaviour) -> list[_Pool]:
    """Open a ``_Pool`` wherever the job would start processes; returns the pools it opened."""

    opened: list[_Pool] = []

    def open_pool(stack, workers):
        pool = _Pool(workers, **behaviour)
        opened.append(pool)
        stack.callback(pool.shutdown, wait=True, cancel_futures=True)
        return pool

    monkeypatch.setattr(trial_workers, "open_pool", open_pool)
    return opened


def _apart_from_the_reveal(view: dict) -> tuple[dict, int | None]:
    """``view`` without what each reveal of one lock adds (its running count and time, and their label); the count."""

    view = copy.deepcopy(view)
    holdout = view["holdout"]
    reveal = holdout.pop("reveal")
    if reveal is None:
        return view, None
    holdout.pop("label")
    holdout["run"].pop("holdout_reveal")
    return view, reveal["count"]


def _is_variant(request, stop, account) -> bool:
    pack = request.pack
    return (
        not request.confirmation
        and isinstance(pack, dict)
        and (pack["risk"]["stop"]["pct"], pack["risk"]["max_account_pct"]) == (stop, account)
    )


@pytest.mark.parametrize("grid", ["parameters_and_costs", "parameters", "costs", "tie"])
def test_workers_finishing_out_of_order_leave_the_same_sweep_as_one_worker(tmp_path, monkeypatch, studies, grid):
    csv, pack, stamps = _inputs(tmp_path, TIE if grid == "tie" else None)
    if grid == "costs":
        # The pack itself, which declares no parameters: one variant at three cost scenarios.
        pack = _determinism_inputs(tmp_path)[2]
    payload = _sweep(pack, csv, stamps)
    if grid in {"parameters", "tie"}:
        del payload["cost_scenarios"]
    _lock(tmp_path, stamps[22], stamps[23])
    serial, serial_reveal = _apart_from_the_reveal(studies(1, payload))
    pools = _stand_in(monkeypatch)
    parallel, parallel_reveal = _apart_from_the_reveal(studies(4, payload))
    assert parallel == serial
    # Each sweep scored the holdout once, for the same trial, and recorded one reveal of the lock.
    assert serial["holdout"]["status"] == "scored" and (serial_reveal, parallel_reveal) == (1, 2)
    (pool,) = pools
    count = serial["trial_count"]
    assert pool.workers == min(4, count) and pool.sent == list(range(count))
    assert sorted(pool.finished) == pool.sent and pool.finished != pool.sent
    if grid == "tie":
        # The later of two equal trials finished first; the earlier still wins.
        assert pool.finished == [1, 0] and serial["best"]["trial_id"] == "t01"


def test_a_lock_set_mid_sweep_meets_the_bars_every_worker_scored(tmp_path, monkeypatch, studies):
    real_persist = JobManager._persist_sweep
    bars: dict = {}

    def persist(self, job_id, ledger, results):
        if len(ledger["records"]) == 1:
            # Another run on this home locks the window's last bars once the first trial is on record.
            _lock(self._home, bars["stamps"][20], bars["stamps"][23])
        return real_persist(self, job_id, ledger, results)

    monkeypatch.setattr(JobManager, "_persist_sweep", persist)
    views = []
    for workers in (1, 2):
        home = tmp_path / f"workers-{workers}"
        csv, pack, bars["stamps"] = _inputs(home)
        if workers == 2:
            _stand_in(monkeypatch)
        views.append(studies(workers, _sweep(pack, csv, bars["stamps"], cost_scenarios=None), home=home))
        assert _reveal_count(home) == 0
    serial, parallel = views
    assert parallel["holdout"] == serial["holdout"]
    assert (serial["holdout"]["status"], serial["holdout"]["code"]) == ("refused", "best_trial_scored_holdout")
    # The second trial was sent with the first and read the store before the lock; one worker meets the lock with it.
    assert [t["state"] for t in serial["trials"][:2]] == ["succeeded", "failed"]
    assert [t["state"] for t in parallel["trials"][:2]] == ["succeeded", "succeeded"]


def test_the_bars_of_trials_the_job_scores_itself_after_a_lost_outcome_reach_the_holdout_check(
    tmp_path, monkeypatch, studies
):
    real_persist = JobManager._persist_sweep
    bars: dict = {}

    def persist(self, job_id, ledger, results):
        if len(ledger["records"]) == 1:
            # Another run on this home locks bars t01 scored, once t01 is on record.
            _lock(self._home, bars["stamps"][20], bars["stamps"][23])
        return real_persist(self, job_id, ledger, results)

    monkeypatch.setattr(JobManager, "_persist_sweep", persist)
    views = []
    for workers in (1, 2):
        home = tmp_path / f"workers-{workers}"
        csv, pack, bars["stamps"] = _inputs(home)
        if workers == 2:
            # The pool loses t01's outcome, so the job scores t01 and every later trial itself.
            _stand_in(monkeypatch, lose=0)
        views.append(studies(workers, _sweep(pack, csv, bars["stamps"], cost_scenarios=None), home=home))
        assert _reveal_count(home) == 0
    serial, parallel = views
    assert parallel == serial
    assert [t["state"] for t in serial["trials"]] == ["succeeded"] + ["failed"] * 8
    assert (serial["holdout"]["status"], serial["holdout"]["code"]) == ("refused", "best_trial_scored_holdout")


def test_a_trial_whose_bars_are_unknown_keeps_the_holdout_unscored_with_workers(tmp_path, monkeypatch, studies):
    csv, pack, stamps = _inputs(tmp_path)
    _lock(tmp_path, stamps[22], stamps[23])
    real_run = ResearchService.run

    def run(self, request, **kwargs):
        if _is_variant(request, 50, 25):
            raise RuntimeError("private failure")
        return real_run(self, request, **kwargs)

    monkeypatch.setattr(ResearchService, "run", run)
    payload = _sweep(pack, csv, stamps, cost_scenarios=None)
    serial = studies(1, payload)
    _stand_in(monkeypatch)
    assert studies(2, payload) == serial
    assert serial["trials"][6]["code"] == "job_failed" and serial["best"]["trial_id"] == "t06"
    assert (serial["holdout"]["status"], serial["holdout"]["code"]) == ("refused", "best_trial_scored_holdout")
    assert "private failure" not in json.dumps(serial) and _reveal_count(tmp_path) == 0


@pytest.mark.parametrize("stop", ["cancel", "time_limit"])
def test_a_cancel_or_the_time_limit_after_the_first_trial_leaves_what_one_worker_leaves(
    tmp_path, monkeypatch, studies, stop
):
    csv, pack, stamps = _inputs(tmp_path)
    _lock(tmp_path, stamps[22], stamps[23])
    expired = {"now": False}
    monkeypatch.setattr(jobs_module, "_sweep_clock", lambda: 10**9 if expired["now"] else 0.0)
    real_persist = JobManager._persist_sweep

    def persist(self, job_id, ledger, results):
        if len(ledger["records"]) == 1:
            if stop == "cancel":
                self.cancel(job_id)
            else:
                expired["now"] = True
        return real_persist(self, job_id, ledger, results)

    monkeypatch.setattr(JobManager, "_persist_sweep", persist)
    payload = _sweep(pack, csv, stamps, cost_scenarios=None)
    expect = "cancelled" if stop == "cancel" else "failed"
    serial = studies(1, payload, expect)
    expired["now"] = False
    pools = _stand_in(monkeypatch)
    assert studies(2, payload, expect) == serial
    # The second trial went out with the first and was not kept; nothing went out after.
    assert pools[0].sent == [0, 1]
    assert [t["state"] for t in serial["trials"]] == ["succeeded"] + ["cancelled"] * 8
    assert serial["best"] is None and serial["holdout"]["status"] == "not_scored"
    assert _reveal_count(tmp_path) == 0


@pytest.mark.parametrize("last", ["scored", "lost"])
def test_a_cancel_while_the_job_waits_for_the_last_trial_selects_nothing(tmp_path, monkeypatch, studies, last):
    csv, pack, stamps = _inputs(tmp_path)
    _lock(tmp_path, stamps[22], stamps[23])
    payload = _sweep(pack, csv, stamps, cost_scenarios=None)
    if last == "scored":
        # One worker meets the cancel as it keeps the last trial, once that trial has scored. With workers it comes
        # as the job waits for that trial's outcome.
        real_keep = JobManager._keep_scored_run
        keeps = []

        def keep(self, *args):
            keeps.append(1)
            if len(keeps) == 9:
                _cancel_every_job(self)
            return real_keep(self, *args)

        monkeypatch.setattr(JobManager, "_keep_scored_run", keep)
        serial = studies(1, payload, "cancelled")
        _stand_in(monkeypatch, on_wait=lambda index: index == 8 and studies.cancel())
    else:
        # The cancel comes as the last trial's run starts in the job: on one worker, and once its process is lost.
        real_run = ResearchService.run

        def run(self, request, **kwargs):
            if _is_variant(request, 50, 100):
                studies.cancel()
            return real_run(self, request, **kwargs)

        monkeypatch.setattr(ResearchService, "run", run)
        serial = studies(1, payload, "cancelled")
        _stand_in(monkeypatch, lose=8)
    assert studies(2, payload, "cancelled") == serial
    assert [t["state"] for t in serial["trials"]] == ["succeeded"] * 8 + ["cancelled"]
    assert not serial["complete"] and serial["best"] is None
    assert (serial["holdout"]["status"], serial["holdout"]["code"]) == ("not_scored", "cancelled")
    assert _reveal_count(tmp_path) == 0


@pytest.mark.parametrize("moment", ["pool_close", "selection", "manager_lock"])
def test_a_cancel_once_every_trial_is_recorded_leaves_what_one_worker_leaves(tmp_path, monkeypatch, studies, moment):
    csv, pack, stamps = _inputs(tmp_path)
    _lock(tmp_path, stamps[22], stamps[23])
    payload = _sweep(pack, csv, stamps, cost_scenarios=None)
    if moment == "selection":
        real_select = jobs_module.select

        def select(results):
            chosen = real_select(results)
            studies.cancel()
            return chosen

        monkeypatch.setattr(jobs_module, "select", select)
        serial = studies(1, payload, "cancelled")
        _stand_in(monkeypatch)
    elif moment == "manager_lock":
        # The cancel lands once the sweep has returned, before the job takes the manager's lock to finish.
        real_sweep = JobManager._run_sweep

        def run_sweep(self, *args):
            finished = real_sweep(self, *args)
            studies.cancel()
            return finished

        monkeypatch.setattr(JobManager, "_run_sweep", run_sweep)
        serial = studies(1, payload, "cancelled")
        _stand_in(monkeypatch)
    else:
        # One worker: the cancel comes as the last trial is saved. With workers: as the job closes their pool.
        real_persist = JobManager._persist_sweep

        def persist(self, job_id, ledger, results):
            saved = real_persist(self, job_id, ledger, results)
            if len(ledger["records"]) == 9 and not self._jobs[job_id].cancel_event.is_set():
                self.cancel(job_id)
            return saved

        monkeypatch.setattr(JobManager, "_persist_sweep", persist)
        serial = studies(1, payload, "cancelled")
        monkeypatch.setattr(JobManager, "_persist_sweep", real_persist)
        _stand_in(monkeypatch, on_close=studies.cancel)
    serial, serial_reveal = _apart_from_the_reveal(serial)
    parallel, parallel_reveal = _apart_from_the_reveal(studies(2, payload, "cancelled"))
    assert parallel == serial
    if moment == "manager_lock":
        # Each sweep had scored the holdout, and recorded its one reveal, before the cancel.
        assert serial["holdout"]["status"] == "scored" and (serial_reveal, parallel_reveal) == (1, 2)
    else:
        assert (serial["holdout"]["status"], serial["holdout"]["code"]) == ("not_scored", "cancelled")
        assert serial["holdout"]["run"] is None and _reveal_count(tmp_path) == 0


@pytest.mark.parametrize("failure", ["cannot_start", "submission_refused", "outcome_lost"])
def test_a_pool_that_fails_leaves_the_trials_to_the_job_and_the_same_sweep(tmp_path, monkeypatch, studies, failure):
    import concurrent.futures

    csv, pack, stamps = _inputs(tmp_path)
    _lock(tmp_path, stamps[22], stamps[23])
    payload = _sweep(pack, csv, stamps, cost_scenarios=None)
    in_job: list[int] = []
    real_trial = JobManager._run_sweep_trial

    def run_sweep_trial(self, trial, *args):
        in_job.append(trial.index)
        return real_trial(self, trial, *args)

    monkeypatch.setattr(JobManager, "_run_sweep_trial", run_sweep_trial)
    serial, serial_reveal = _apart_from_the_reveal(studies(1, payload))
    in_job.clear()
    tries: list[int] = []
    pools: list[_Pool] = []
    if failure == "cannot_start":

        def cannot_start(**kwargs):
            # What Python raises on a system with no named semaphores.
            tries.append(kwargs["max_workers"])
            raise NotImplementedError("This Python has no working sem_open")

        monkeypatch.setattr(concurrent.futures, "ProcessPoolExecutor", cannot_start)
    else:
        refused = failure == "submission_refused"
        pools = _stand_in(monkeypatch, refuse=1 if refused else None, lose=None if refused else 1)
    parallel, parallel_reveal = _apart_from_the_reveal(studies(2, payload))
    assert parallel == serial and (serial_reveal, parallel_reveal) == (1, 2)
    if failure == "cannot_start":
        assert tries == [2] and in_job == list(range(9))
    elif failure == "submission_refused":
        # Nothing more is sent, and the job scores every trial, the one already sent included.
        assert pools[0].sent == [0] and in_job == list(range(9))
    else:
        # The job scores the trial whose outcome was lost and every later one; nothing more is sent.
        assert pools[0].sent == [0, 1, 2] and in_job == list(range(1, 9))


def test_a_trial_lost_with_its_pool_keeps_the_holdout_unscored(tmp_path, monkeypatch, studies):
    csv, pack, stamps = _inputs(tmp_path)
    _lock(tmp_path, stamps[22], stamps[23])
    # The pool loses the second trial's outcome and then fails as it is shut, so that trial is never scored again.
    _stand_in(monkeypatch, lose=1, close_error=OSError("private pool failure"))
    study = studies(2, _sweep(pack, csv, stamps, cost_scenarios=None))
    lost = study["trials"][1]
    assert (lost["state"], lost["code"], lost["run"]) == ("failed", "job_failed", None)
    assert [t["state"] for t in study["trials"]] == ["succeeded", "failed"] + ["succeeded"] * 7
    # Which bars it scored cannot be known, so the holdout is not scored after it.
    assert (study["holdout"]["status"], study["holdout"]["code"]) == ("refused", "best_trial_scored_holdout")
    assert "private" not in json.dumps(study) and _reveal_count(tmp_path) == 0


def test_bars_the_job_noted_for_its_own_run_stand_when_keeping_that_run_fails(tmp_path, monkeypatch, studies):
    csv, pack, stamps = _inputs(tmp_path)
    _lock(tmp_path, stamps[22], stamps[23])
    payload = _sweep(pack, csv, stamps, cost_scenarios=None)
    real_keep = JobManager._keep_scored_run
    keeps = []

    def keep(self, *args):
        # The job fails as it keeps t01's run, once that run has scored its bars.
        keeps.append(1)
        if len(keeps) == 1:
            raise RuntimeError("private keep failure")
        return real_keep(self, *args)

    monkeypatch.setattr(JobManager, "_keep_scored_run", keep)
    serial, serial_reveal = _apart_from_the_reveal(studies(1, payload))
    keeps.clear()
    # The pool loses t01's outcome, so the job scores and keeps t01 itself, as one worker does.
    _stand_in(monkeypatch, lose=0)
    parallel, parallel_reveal = _apart_from_the_reveal(studies(2, payload))
    assert parallel == serial and (serial_reveal, parallel_reveal) == (1, 2)
    assert (serial["trials"][0]["state"], serial["trials"][0]["code"]) == ("failed", "job_failed")
    assert serial["holdout"]["status"] == "scored" and "private" not in json.dumps(serial)


def test_a_search_declared_bounds_or_one_trial_never_start_a_pool(tmp_path, monkeypatch, studies):
    csv, pack, stamps = _inputs(tmp_path)
    opened = []
    monkeypatch.setattr(trial_workers, "open_pool", lambda *args: opened.append(args))
    search = studies(4, _sweep(pack, csv, stamps, optimizer={"model": "gp_ucb_v1", "budget": 3}))
    assert len(search["optimizer"]["proposals"]) == 3 and search["complete"]
    declared = studies(4, _sweep(pack, csv, stamps, **_holdout(stamps)))
    assert declared["holdout"]["status"] == "scored" and _reveal_count(tmp_path) == 1
    single = studies(4, _sweep(_determinism_inputs(tmp_path)[2], csv, stamps, cost_scenarios=None))
    assert single["trial_count"] == 1 and single["complete"]
    assert opened == []


def test_the_pool_never_outgrows_the_workers_the_processors_or_the_grid_and_runs_alone(tmp_path, monkeypatch, studies):
    csv, pack, stamps = _inputs(tmp_path)
    costs_only = _sweep(_determinism_inputs(tmp_path)[2], csv, stamps)
    seen = []
    pools = _stand_in(monkeypatch, on_wait=lambda index: index == 0 and seen.append(studies.manager.capacity()))
    nine = _sweep(pack, csv, stamps, cost_scenarios=None)
    for workers, processors, payload in ((4, 2, nine), (4, 8, costs_only), (3, 8, nine)):
        monkeypatch.setattr(trial_workers.os, "cpu_count", lambda processors=processors: processors)
        studies(workers, payload)
    assert [pool.workers for pool in pools] == [2, 3, 3]
    # While trials are in flight the sweep holds the job queue alone, so no other job adds processes.
    assert [(c["running"], c["exclusive"]) for c in seen] == [(1, True)] * 3


def _long_candles(home: Path, count: int) -> tuple[Path, list[int]]:
    """``count`` hourly synthetic candles that climb and fall by turns, so the strategy keeps trading."""

    rows, stamps, close = ["ts_ms,open,high,low,close,volume"], [], 150.0
    for i in range(count):
        stamp = 1772409600000 + i * 3_600_000
        opened, close = close, close + (0.6 if (i // 12) % 2 == 0 else -0.55)
        high, low = max(opened, close) + 0.3, min(opened, close) - 0.3
        rows.append(f"{stamp},{opened:.2f},{high:.2f},{low:.2f},{close:.2f},120")
        stamps.append(stamp)
    path = home / "inputs" / "long.csv"
    # Bytes, so the lines end in LF on every system, as the fixture's do.
    path.write_bytes(("\n".join(rows) + "\n").encode("utf-8"))
    return path, stamps


def test_what_goes_to_a_worker_and_back_does_not_grow_with_the_bars(tmp_path, monkeypatch, studies):
    csv, pack, stamps = _inputs(tmp_path, TIE)
    long_csv, long_stamps = _long_candles(tmp_path, 2000)
    pools = _stand_in(monkeypatch)
    studies(2, _sweep(pack, csv, stamps, cost_scenarios=None))
    window = {"from_ms": long_stamps[0], "to_ms": long_stamps[-1], "cost_scenarios": None}
    long = studies(2, _sweep(pack, long_csv, long_stamps, **window))
    assert long["coverage"]["bar_count"] == 2000 and long["trials"][0]["metrics"]["trade_count"] > 10
    # A worker gets the request and reads the bars itself; it hands back the outcome, never the bars or a trace.
    short_bytes, long_bytes = (max(pool.sizes) for pool in pools)
    assert abs(long_bytes - short_bytes) < 512 and long_bytes * 20 < long_csv.stat().st_size


def _score_and_note(trial, **kwargs):
    """The scorer in a spawned worker: every store writer there raises first, then it notes the trial and process."""

    assert multiprocessing.parent_process() is not None, "a worker's scorer ran in the job's own process"
    wrote: list[str] = []

    def tripwire(name):
        def write(*_args, **_kwargs):
            wrote.append(name)
            raise AssertionError(f"a trial worker called {name}")

        return write

    for module in list(sys.modules.values()):
        if getattr(module, "__name__", "").startswith("krellbot.") and callable(getattr(module, "atomic_write", None)):
            module.atomic_write = tripwire(f"{module.__name__}.atomic_write")
    writers = [(holdout_locks, "record_holdout_lock"), (holdout_locks, "record_holdout_reveal")]
    writers += [(jobs_module, "record_holdout_lock"), (jobs_module, "record_holdout_reveal")]
    writers += [(jobs_module, "record_window_pin"), (JobManager, "_persist_sweep"), (JobManager, "_keep_scored_run")]
    for owner, name in writers:
        setattr(owner, name, tripwire(name))
    outcome = _REAL_SCORE(trial, **kwargs)
    note = {"trial_id": trial.trial_id, "pid": os.getpid(), "wrote": wrote}
    Path(os.environ[_NOTES], f"{trial.trial_id}-{os.getpid()}.json").write_text(json.dumps(note), encoding="utf-8")
    return outcome


def test_spawned_workers_score_every_trial_write_nothing_and_leave_the_same_sweep(tmp_path, monkeypatch, studies):
    csv, pack, stamps = _inputs(tmp_path)
    _lock(tmp_path, stamps[22], stamps[23])
    payload = _sweep(pack, csv, stamps)
    pools = _count_pools(monkeypatch)
    writers: list[int] = []
    real_persist, real_reveal = JobManager._persist_sweep, jobs_module.record_holdout_reveal

    def persist(self, *args):
        writers.append(threading.get_ident())
        return real_persist(self, *args)

    def reveal(*args, **kwargs):
        writers.append(threading.get_ident())
        return real_reveal(*args, **kwargs)

    monkeypatch.setattr(JobManager, "_persist_sweep", persist)
    monkeypatch.setattr(jobs_module, "record_holdout_reveal", reveal)
    serial, serial_reveal = _apart_from_the_reveal(studies(1, payload))
    assert pools == []
    writers.clear()
    folder = tmp_path / "trial-notes"
    folder.mkdir()
    monkeypatch.setenv(_NOTES, str(folder))
    monkeypatch.setattr(trial_workers, "score_with_windows", _score_and_note)
    parallel, parallel_reveal = _apart_from_the_reveal(studies(2, payload))
    assert parallel == serial and (serial_reveal, parallel_reveal) == (1, 2)
    # Spawned, never forked: a fork of a threaded server can copy a lock another thread holds.
    assert pools == [(2, "spawn")]
    notes = [json.loads(path.read_text(encoding="utf-8")) for path in sorted(folder.iterdir())]
    # Two processes scored every trial once each and wrote nothing; the job alone saved and revealed, on one thread.
    assert sorted(note["trial_id"] for note in notes) == sorted(row["trial_id"] for row in serial["ledger"])
    pids = {note["pid"] for note in notes}
    assert os.getpid() not in pids and len(pids) <= 2 and all(note["wrote"] == [] for note in notes)
    assert len(set(writers)) == 1 and threading.get_ident() not in writers
    # The pool shut before the job ended: no worker outlives it.
    assert _running() == []


def _raise_or_hold(trial, **kwargs):
    """The scorer in a spawned worker: t01 raises; t02 waits until the job starts to close the pool, then a moment more."""

    if trial.index == 0:
        raise RuntimeError("private worker failure")
    if trial.index == 1:
        gate, deadline = Path(os.environ[_GATE]), time.monotonic() + 60
        while not gate.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        time.sleep(0.5)
    return _REAL_SCORE(trial, **kwargs)


def test_a_sweep_selects_only_once_every_worker_has_ended_even_after_one_raised(tmp_path, monkeypatch, studies):
    csv, pack, stamps = _inputs(tmp_path)
    _lock(tmp_path, stamps[22], stamps[23])
    payload = _sweep(pack, csv, stamps, cost_scenarios=None)
    alive_at_selection = []
    real_select = jobs_module.select
    # Only processes this test starts count, whatever an earlier test in this process left behind.
    earlier = set(multiprocessing.active_children())

    def select(results):
        alive_at_selection.append(_running(earlier))
        return real_select(results)

    monkeypatch.setattr(jobs_module, "select", select)
    serial, serial_reveal = _apart_from_the_reveal(studies(1, payload))
    gate = tmp_path / "gate"
    monkeypatch.setenv(_GATE, str(gate))
    monkeypatch.setattr(trial_workers, "score_with_windows", _raise_or_hold)
    real_open = trial_workers.open_pool

    def open_pool(stack, workers):
        pool = real_open(stack, workers)
        # Runs first as the job closes the pool: the held worker goes on only then.
        stack.callback(gate.touch)
        return pool

    monkeypatch.setattr(trial_workers, "open_pool", open_pool)
    parallel, parallel_reveal = _apart_from_the_reveal(studies(2, payload))
    # Once t01's worker raised, the job scored every trial itself, while t02's worker was still busy.
    assert parallel == serial and (serial_reveal, parallel_reveal) == (1, 2)
    # Yet it chose the best trial and scored the holdout only once both workers had ended.
    assert alive_at_selection == [[], []]


def test_a_pool_shut_early_refuses_new_trials_and_starts_no_process():
    earlier = set(multiprocessing.active_children())
    with ExitStack() as stack:
        pool = trial_workers.open_pool(stack, 2)
        assert pool is not None
        # A worker raised: ``ordered`` shuts the pool, so the job's later trials and folds send it nothing.
        pool.shutdown(wait=False, cancel_futures=True)
        with pytest.raises(RuntimeError):
            pool.submit(os.getpid)
        assert _running(earlier) == []


def test_a_process_left_once_another_has_ended_is_stopped_before_the_close_returns():
    """Python ends a broken pool's processes itself, unless its own cleanup is stuck: the close does not rely on it."""

    from multiprocessing.connection import wait

    spawn = multiprocessing.get_context("spawn")
    ends, stays = spawn.Process(target=int), spawn.Process(target=time.sleep, args=(600,))
    for process in (ends, stays):
        process.start()
    try:
        trial_workers._end([ends, stays], in_flight=True)
        assert len(wait([ends.sentinel, stays.sentinel], 0)) == 2
    finally:
        for process in (ends, stays):
            if process.is_alive():
                process.kill()
            process.join()


def _close_its_files_then_stay() -> None:
    """A process that closes its files, which readies its sentinel, then goes on running."""

    # Every file but the standard streams, among them the pipe whose other end is the process's sentinel.
    listing = "/proc/self/fd" if os.path.isdir("/proc/self/fd") else "/dev/fd"
    for fd in [int(name) for name in os.listdir(listing)]:
        if fd > 2:
            with suppress(OSError):  # the listing's own, closed already
                os.close(fd)
    time.sleep(60)


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="On Windows a process's sentinel is its handle, which is ready only once the process has ended",
)
@pytest.mark.parametrize("in_flight", [False, True])
def test_a_process_that_closed_its_files_has_ended_before_the_close_returns(monkeypatch, in_flight):
    """A sentinel is ready once its process closes its files, a moment before the process ends, or long before."""

    from multiprocessing.connection import wait

    monkeypatch.setattr(trial_workers, "_GRACE_SECONDS", 0.1)
    process = multiprocessing.get_context("spawn").Process(target=_close_its_files_then_stay)
    process.start()
    try:
        # Its sentinel is ready, yet it is still running.
        assert wait([process.sentinel], 60) and process.exitcode is None
        trial_workers._end([process], in_flight=in_flight)
        # It did not end by itself, so the close stopped it, and returned only once it had ended: no longer a child.
        # On macOS a child too slow to act on the first signal within the grace is ended by the second.
        assert process.exitcode in (-signal.SIGTERM, -signal.SIGKILL)
        assert process not in multiprocessing.active_children()
    finally:
        if process.exitcode is None:
            process.kill()
        process.join()


def test_a_trial_in_flight_at_the_close_hands_back_its_outcome_however_long_it_takes(monkeypatch):
    # Once a process has ended, the others get only a moment; a trial in flight gets as long as it takes.
    monkeypatch.setattr(trial_workers, "_GRACE_SECONDS", 0.1)
    earlier = set(multiprocessing.active_children())
    with ExitStack() as stack:
        pool = trial_workers.open_pool(stack, 2)
        assert pool is not None
        # Ten moments long, and already on its way to a process, so the close cannot cancel it.
        trial = pool.submit(time.sleep, 1.0)
        deadline = time.monotonic() + 60
        while not trial.running():
            assert time.monotonic() < deadline, "the trial never left for a process"
            time.sleep(0.01)
    # It came back (``time.sleep`` gives ``None``) rather than being lost with a stopped process, and nothing is left.
    assert trial.result(timeout=0) is None and _running(earlier) == []


def test_a_process_started_for_a_trial_the_pool_refused_is_stopped_by_the_close(monkeypatch):
    import concurrent.futures

    started: list = []

    class StartsAProcessThenRaises:
        """Python's executor when it cannot start its own thread: submit starts a process for the trial, then raises."""

        def __init__(self, **options):
            self._processes = {}

        def submit(self, fn, *args):
            # Left to itself, it ends only after a minute: long after a close that stops it.
            process = multiprocessing.get_context("spawn").Process(target=time.sleep, args=(60,))
            process.start()
            started.append(process)
            self._processes[process.pid] = process
            raise RuntimeError("can't start new thread")

        def shutdown(self, wait=True, *, cancel_futures=False):
            self._processes = None

    monkeypatch.setattr(concurrent.futures, "ProcessPoolExecutor", StartsAProcessThenRaises)
    monkeypatch.setattr(trial_workers, "_GRACE_SECONDS", 0.1)
    earlier = set(multiprocessing.active_children())
    try:
        with ExitStack() as stack:
            pool = trial_workers.open_pool(stack, 2)
            with pytest.raises(RuntimeError):
                pool.submit(os.getpid)
        assert _running(earlier) == []
        # No trial was in flight, so the close did not wait for the process to end by itself: it stopped it.
        (process,) = started
        process.join()
        assert process.exitcode != 0
    finally:
        for process in started:
            if process.is_alive():
                process.kill()
            process.join()


_WORKER_DIES_WHILE_A_LARGE_TRIAL_IS_ON_ITS_WAY = '''
"""Open a trial pool, let a worker die while a large trial is on its way to the pool, close it, say what is left."""

import os
import sys
import threading
import time
from contextlib import ExitStack
from multiprocessing import active_children
from multiprocessing.connection import wait
from pathlib import Path

from krellbot.api import trial_workers
from krellbot.config import home_file_lock

HELD = ExitStack()


def wait_for(condition, what, seconds=120):
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            raise TimeoutError(what)
        time.sleep(0.05)


def end_when_told(folder):
    # Test cleanup only: whatever the pool does, this process ends once the test says so, or after ten minutes.
    try:
        wait_for((folder / "stop").exists, "stop", seconds=600)
    finally:
        os._exit(0)


def busy(directory, name):
    folder = Path(directory)
    threading.Thread(target=end_when_told, args=(folder,), daemon=True).start()
    # Only the end of this process frees its lock.
    if not HELD.enter_context(home_file_lock(folder, name + ".lock", timeout=60)):
        raise TimeoutError("lock")
    (folder / name).touch()
    if name == "dies":
        wait_for((folder / "die").exists, "die")
        os._exit(1)
    wait_for((folder / "stop").exists, "stop", seconds=600)


def size(trial):
    return len(trial)


if __name__ == "__main__":
    folder, close = Path(sys.argv[1]), sys.argv[2]
    with ExitStack() as stack:
        pool = trial_workers.open_pool(stack, 2)
        pool.submit(busy, str(folder), "dies")
        pool.submit(busy, str(folder), "stays")
        wait_for(lambda: (folder / "dies").exists() and (folder / "stays").exists(), "both workers busy")
        # Far larger than any pipe buffer, and no worker is free to read it: it is still on its way when one dies.
        large = pool.submit(size, b"x" * (4 << 20))
        wait_for(large.running, "the large trial on its way")
        if close == "after_an_early_shut":
            # As after a worker raised: the pool takes no new trials. Otherwise, as after a cancel, the job's close
            # is the pool's first shutdown.
            pool.shutdown(wait=False, cancel_futures=True)
        # A worker dies as the job closes the pool, and nothing ever asked the pool for an outcome.
        stack.callback(threading.Thread(target=(folder / "die").touch).start)
    alive = [child.pid for child in active_children() if not wait([child.sentinel], 0)]
    (folder / "closed.tmp").write_text(repr(alive), encoding="utf-8")
    os.replace(folder / "closed.tmp", folder / "closed")
    # Python 3.10 still joins the executor's stuck thread at exit (gh-94777), so this process ends here.
    os._exit(0)
'''


@pytest.mark.parametrize("close", ["after_an_early_shut", "as_the_first_shutdown"])
def test_a_pool_whose_worker_dies_while_a_large_trial_is_on_its_way_still_closes(tmp_path, close):
    """Python 3.10's own close waits forever then (gh-94777): the pool's close must end, with every process ended."""

    import krellbot

    script = tmp_path / "close_pool.py"
    script.write_text(_WORKER_DIES_WHILE_A_LARGE_TRIAL_IS_ON_ITS_WAY, encoding="utf-8")
    folder = tmp_path / "workers"
    folder.mkdir()
    env = dict(os.environ)
    source = str(Path(krellbot.__file__).resolve().parents[1])
    env["PYTHONPATH"] = os.pathsep.join(path for path in (source, env.get("PYTHONPATH")) if path)
    log = tmp_path / "close_pool.log"
    with log.open("w", encoding="utf-8") as output:
        job = subprocess.Popen(
            [sys.executable, str(script), str(folder), close], stdout=output, stderr=subprocess.STDOUT, env=env
        )
    try:
        deadline = time.monotonic() + 120
        while not (folder / "die").exists():
            assert job.poll() is None, log.read_text(encoding="utf-8")
            assert time.monotonic() < deadline, "the workers never started"
            time.sleep(0.05)
        try:
            job.wait(timeout=60)
        except subprocess.TimeoutExpired:
            pytest.fail("the pool's close did not end within 60 seconds of a worker dying")
        assert (folder / "closed").read_text(encoding="utf-8") == "[]", log.read_text(encoding="utf-8")
        # Both workers ended: neither left its lock held.
        deadline = time.monotonic() + 60
        locks = ("dies.lock", "stays.lock")
        assert [name for name in locks if _still_locked(folder, name, max(0.0, deadline - time.monotonic()))] == []
    finally:
        if job.poll() is None:
            job.kill()
            job.wait(timeout=60)
        # Whatever happened above, no process of this test stays behind.
        (folder / "stop").touch()
        deadline = time.monotonic() + 60
        for lock in folder.glob("*.lock"):
            _still_locked(folder, lock.name, max(0.0, deadline - time.monotonic()))
