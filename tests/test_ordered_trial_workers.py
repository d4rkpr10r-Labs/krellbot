"""Workers only score in-sample trials. The parent records them in the planned order (ADR 0711)."""

import json
import multiprocessing
import os
import signal
import subprocess
import sys
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from pathlib import Path
from types import SimpleNamespace

from krellbot.api import trial_workers
from tests.test_expanded_walk_forward import FOUR_COSTS
from tests.test_ns06_jobs import _bootstrap_session, _build_app
from tests.test_research_walk_forward import _lock, _reveal_count, _run, _walk_forward, _wf_inputs

# The folder where a worker notes each trial it scores (``_score_and_note``). Spawned processes inherit it.
_NOTES = "KRELLBOT_TEST_TRIAL_NOTES"
# The real scorer. A test swaps ``trial_workers.score`` in its own process only; a spawned worker imports this.
_REAL_SCORE = trial_workers.score


def _die_in_worker(*_args, **_kwargs):
    # Stands in for a worker the system kills mid-trial (out of memory, a crash).
    os._exit(1)


def _score_and_note(trial, **kwargs):
    # Stands in for the scorer in a worker: it scores the trial, then notes which process did and how it takes Ctrl-C.
    outcome = _REAL_SCORE(trial, **kwargs)
    note = {
        "trial_id": trial.trial_id,
        "pid": os.getpid(),
        "ignores_interrupt": signal.getsignal(signal.SIGINT) == signal.SIG_IGN,
    }
    Path(os.environ[_NOTES], f"{trial.trial_id}-{os.getpid()}.json").write_text(json.dumps(note), encoding="utf-8")
    return outcome


def _note_worker_trials(tmp_path, monkeypatch):
    """Make each trial a worker scores leave a note, and return a reader of the notes."""

    folder = tmp_path / "trial-notes"
    folder.mkdir()
    monkeypatch.setenv(_NOTES, str(folder))
    monkeypatch.setattr(trial_workers, "score", _score_and_note)
    return lambda: [json.loads(path.read_text(encoding="utf-8")) for path in sorted(folder.iterdir())]


@contextmanager
def _interrupt_handled_here():
    # A test run that ignores Ctrl-C passes that on to every process it starts. Handle Ctrl-C here meanwhile, so a
    # worker ignores it only because its pool told it to.
    previous = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, signal.SIG_DFL if previous is None else previous)


def _expanded_request(tmp_path):
    csv, pack, stamps = _wf_inputs(tmp_path)
    _lock(tmp_path, stamps[22], stamps[23])
    request = _walk_forward(
        pack,
        csv,
        stamps,
        profile="expanded_v1",
        to_ms=stamps[13],
        fee_bps=None,
        slippage_bps=None,
        cost_scenarios=FOUR_COSTS,
    )
    return request, stamps


def _study(tmp_path, monkeypatch, workers: int, request: dict) -> dict:
    monkeypatch.setenv("KRELLBOT_RESEARCH_WORKERS", str(workers))
    app = _build_app(tmp_path)
    key = _run(app, *_bootstrap_session(app), request)
    study = app.state.krellbot.jobs.walk_forward_for(key)["walk_forward"]
    assert study["complete"] and all(t["state"] == "succeeded" for t in study["ledger"])
    for row in study["ledger"]:
        assert row.pop("experiment_id") == key
    return study


def _count_pools(monkeypatch) -> list:
    """Record each process pool a job builds: how many processes, and how it starts them."""

    import concurrent.futures

    pools = []
    real_pool = concurrent.futures.ProcessPoolExecutor

    def counted(**kwargs):
        pools.append((kwargs["max_workers"], kwargs["mp_context"].get_start_method()))
        return real_pool(**kwargs)

    monkeypatch.setattr(concurrent.futures, "ProcessPoolExecutor", counted)
    # The pool's size must not depend on the test machine's processors.
    monkeypatch.setattr(trial_workers.os, "cpu_count", lambda: 4)
    return pools


def test_process_workers_preserve_all_trial_and_out_of_sample_receipts(tmp_path, monkeypatch):
    request, stamps = _expanded_request(tmp_path)
    pools = _count_pools(monkeypatch)
    serial = _study(tmp_path, monkeypatch, 1, request)
    assert pools == []
    notes = _note_worker_trials(tmp_path, monkeypatch)
    with _interrupt_handled_here():
        assert _study(tmp_path, monkeypatch, 2, request) == serial
    # Spawned, never forked: a fork of a threaded server can copy a lock another thread holds.
    assert pools == [(2, "spawn")]
    # The workers scored every in-sample trial once each, and the job scored none itself.
    assert sorted(note["trial_id"] for note in notes()) == sorted(row["trial_id"] for row in serial["ledger"])
    pids = {note["pid"] for note in notes()}
    assert os.getpid() not in pids and len(pids) <= 2
    # Ctrl-C reaches every process in the terminal; only the job decides to stop.
    assert all(note["ignores_interrupt"] for note in notes())
    assert _reveal_count(tmp_path) == 0
    # Declaring holdout bounds scores every trial in the parent, even if the bytes would match.
    request.update(holdout_from_ms=stamps[22], holdout_to_ms=stamps[23])
    scored_in_workers = len(notes())
    _study(tmp_path, monkeypatch, 2, request)
    assert pools == [(2, "spawn")] and len(notes()) == scored_in_workers
    assert _reveal_count(tmp_path) == 0


def test_a_worker_that_dies_leaves_the_same_study_as_one_worker(tmp_path, monkeypatch):
    request, _stamps = _expanded_request(tmp_path)
    pools = _count_pools(monkeypatch)
    serial = _study(tmp_path, monkeypatch, 1, request)
    monkeypatch.setattr(trial_workers, "score", _die_in_worker)
    # Every worker dies on its first trial. The parent scores each trial itself; none is recorded failed.
    assert _study(tmp_path, monkeypatch, 2, request) == serial
    assert pools == [(2, "spawn")]


def test_a_pool_that_cannot_start_leaves_the_same_study_as_one_worker(tmp_path, monkeypatch):
    import concurrent.futures

    request, _stamps = _expanded_request(tmp_path)
    serial = _study(tmp_path, monkeypatch, 1, request)
    tries = []

    def cannot_start(**kwargs):
        # What Python raises on a system with no named semaphores.
        tries.append(kwargs["max_workers"])
        raise NotImplementedError("This Python has no working sem_open")

    monkeypatch.setattr(concurrent.futures, "ProcessPoolExecutor", cannot_start)
    monkeypatch.setattr(trial_workers.os, "cpu_count", lambda: 4)
    assert _study(tmp_path, monkeypatch, 2, request) == serial
    assert tries == [2]
    # Any other reason, such as no /dev/shm, leaves the trials to the job too.
    for error in (OSError(38, "Function not implemented"), ImportError("no _multiprocessing")):

        def raises(*, error=error, **_kwargs):
            raise error

        monkeypatch.setattr(concurrent.futures, "ProcessPoolExecutor", raises)
        with ExitStack() as stack:
            assert trial_workers.open_pool(stack, 2) is None


def _cancel_once_the_first_trial_has_scored(monkeypatch) -> dict:
    """Cancel the job once fold 1's first trial has scored, before the job keeps it; returns the target to set.

    One worker meets the cancel as it keeps the trial. With workers the cancel comes as soon as the trial is
    sent, so it is there before the job reads the trial's outcome.
    """

    from krellbot.api.jobs import JobManager

    real_keep = JobManager._keep_scored_run
    real_ordered = trial_workers.ordered
    target: dict = {"manager": None, "done": False}

    def cancel_once() -> None:
        if not target["done"]:
            target["done"] = True
            for job in target["manager"].list_jobs():
                target["manager"].cancel(job.id)

    def keep(self, *args):
        cancel_once()
        return real_keep(self, *args)

    def ordered(pool, *args):
        class CancelOnSend:
            def submit(self, fn, trial):
                future = pool.submit(fn, trial)
                cancel_once()
                return future

            def shutdown(self, **kwargs):
                pool.shutdown(**kwargs)

        return real_ordered(CancelOnSend(), *args)

    monkeypatch.setattr(JobManager, "_keep_scored_run", keep)
    monkeypatch.setattr(trial_workers, "ordered", ordered)
    return target


def test_a_cancel_during_a_trial_keeps_what_one_worker_keeps(tmp_path, monkeypatch):
    request, _stamps = _expanded_request(tmp_path)
    pools = _count_pools(monkeypatch)
    target = _cancel_once_the_first_trial_has_scored(monkeypatch)
    views = []
    for workers in (1, 2):
        monkeypatch.setenv("KRELLBOT_RESEARCH_WORKERS", str(workers))
        app = _build_app(tmp_path)
        manager = app.state.krellbot.jobs
        target.update(manager=manager, done=False)
        key = _run(app, *_bootstrap_session(app), request, expect="cancelled")
        view = manager.walk_forward_for(key)["walk_forward"]
        sweep = view["folds"][0]["sweep"]
        first = sweep["trials"][0]
        # The trial keeps the inputs its receipt states and the bars it scored, but no digest and no result.
        assert first["state"] == "cancelled" and first["metrics"] is None
        assert first["run"]["receipt_canonical_sha256"] is None and first["run"]["inputs"]["data_manifest_sha256"]
        assert sweep["coverage"] is not None
        assert {row["state"] for row in view["ledger"]} == {"cancelled"}
        views.append(json.dumps(view).replace(key, "<job>"))
        assert multiprocessing.active_children() == []
    assert pools == [(2, "spawn")]
    assert views[0] == views[1]


def test_a_time_limit_during_a_trial_keeps_what_one_worker_keeps(tmp_path, monkeypatch):
    from krellbot.api import jobs as jobs_module
    from krellbot.api.jobs import JobManager

    request, _stamps = _expanded_request(tmp_path)
    pools = _count_pools(monkeypatch)
    clock = {"expired": False}
    sent = []
    monkeypatch.setattr(jobs_module, "_sweep_clock", lambda: 10**9 if clock["expired"] else 0.0)
    real_keep = JobManager._keep_scored_run
    real_ordered = trial_workers.ordered

    def keep(self, *args):
        clock["expired"] = True  # One worker: the limit passes while the job keeps the first trial.
        return real_keep(self, *args)

    def ordered(pool, *args):
        class ExpireOnSend:
            def submit(self, fn, trial):
                future = pool.submit(fn, trial)
                sent.append(trial.index)
                clock["expired"] = True  # Workers: the limit passes once the first trial is sent.
                return future

            def shutdown(self, **kwargs):
                pool.shutdown(**kwargs)

        return real_ordered(ExpireOnSend(), *args)

    monkeypatch.setattr(JobManager, "_keep_scored_run", keep)
    monkeypatch.setattr(trial_workers, "ordered", ordered)
    views = []
    for workers in (1, 2):
        monkeypatch.setenv("KRELLBOT_RESEARCH_WORKERS", str(workers))
        clock["expired"] = False
        app = _build_app(tmp_path)
        key = _run(app, *_bootstrap_session(app), request, expect="failed")
        view = app.state.krellbot.jobs.walk_forward_for(key)["walk_forward"]
        first, second = view["folds"][0]["sweep"]["trials"][:2]
        # Unlike a cancel, the limit keeps the trial it passed during. Only later trials are stopped.
        assert first["state"] == "succeeded" and first["metrics"] is not None
        assert (second["state"], second["code"]) == ("cancelled", "sweep_time_limit")
        # Nothing more is sent to the workers once the limit has passed.
        assert sent == ([] if workers == 1 else [0])
        views.append(json.dumps(view).replace(key, "<job>"))
        assert multiprocessing.active_children() == []
    assert pools == [(2, "spawn")]
    assert views[0] == views[1]


def test_a_cancel_with_workers_records_the_same_trials_as_one_worker_and_leaves_no_process(tmp_path, monkeypatch):
    from krellbot.api import fold_progress
    from tests.test_expanded_walk_forward import GRID_40

    csv, pack, stamps = _wf_inputs(tmp_path, GRID_40)
    request = _walk_forward(pack, csv, stamps, profile="expanded_v1", to_ms=stamps[13])
    pools = _count_pools(monkeypatch)
    real_checkpoint = fold_progress.checkpoint
    views = []
    for workers in (1, 2):
        monkeypatch.setenv("KRELLBOT_RESEARCH_WORKERS", str(workers))
        app = _build_app(tmp_path)
        manager = app.state.krellbot.jobs

        def checkpoint(directory, job_id, fold, ledger, results, manager=manager):
            path = real_checkpoint(directory, job_id, fold, ledger, results)
            # The cancel arrives once fold 1's 21st trial is recorded; later trials may already be in a worker.
            if len(ledger["records"]) == 21:
                manager.cancel(job_id)
            return path

        monkeypatch.setattr(fold_progress, "checkpoint", checkpoint)
        key = _run(app, *_bootstrap_session(app), request, expect="cancelled")
        view = manager.walk_forward_for(key)["walk_forward"]
        assert [row["state"] for row in view["ledger"]] == ["succeeded"] * 21 + ["cancelled"] * 59
        views.append(json.dumps(view).replace(key, "<job>"))
        # The job ended only once its pool shut down: no worker outlives it.
        assert multiprocessing.active_children() == []
    assert pools == [(2, "spawn")]
    assert views[0] == views[1]


# A job process with a trial in flight, which the test kills outright (``_still_locked``).
_KILLED_JOB_PROCESS = '''
"""Start a trial pool with a trial in flight, say which workers it has, then wait to be killed."""

import os
import sys
import threading
import time
from contextlib import ExitStack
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


def hold(directory):
    folder = Path(directory)
    threading.Thread(target=end_when_told, args=(folder,), daemon=True).start()
    # Each worker locks a file named after itself. Only the end of the process frees it.
    if not HELD.enter_context(home_file_lock(folder, f"{os.getpid()}.lock", timeout=60)):
        raise TimeoutError("lock")
    # Wait for the other worker, so that each worker takes one of these calls.
    wait_for(lambda: len(list(folder.glob("*.lock"))) >= 2, "the second worker")
    return os.getpid()


def trial(directory):
    (Path(directory) / "busy").touch()
    time.sleep(600)


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    threading.Thread(target=end_when_told, args=(folder,), daemon=True).start()
    with ExitStack() as stack:
        pool = trial_workers.open_pool(stack, 2)
        pids = [future.result() for future in [pool.submit(hold, str(folder)) for _ in range(2)]]
        pool.submit(trial, str(folder))
        wait_for((folder / "busy").exists, "the trial in flight")
        (folder / "pids.tmp").write_text(" ".join(map(str, pids)), encoding="utf-8")
        os.replace(folder / "pids.tmp", folder / "pids")
        time.sleep(600)
'''


def _still_locked(folder: Path, name: str, timeout: float) -> bool:
    """Whether a worker still holds lock ``name`` after up to ``timeout`` seconds. Only its end frees the lock."""

    from krellbot.config import home_file_lock

    with home_file_lock(folder, name, timeout=timeout) as acquired:
        return not acquired


def test_no_worker_outlives_a_job_process_that_is_killed(tmp_path):
    """Killed outright (SIGKILL, the out-of-memory killer, End task), a job never shuts its pool down."""

    import krellbot

    script = tmp_path / "job_process.py"
    script.write_text(_KILLED_JOB_PROCESS, encoding="utf-8")
    folder = tmp_path / "workers"
    folder.mkdir()
    env = dict(os.environ)
    source = str(Path(krellbot.__file__).resolve().parents[1])
    env["PYTHONPATH"] = os.pathsep.join(path for path in (source, env.get("PYTHONPATH")) if path)
    log = tmp_path / "job_process.log"
    with log.open("w", encoding="utf-8") as output:
        job = subprocess.Popen(
            [sys.executable, str(script), str(folder)], stdout=output, stderr=subprocess.STDOUT, env=env
        )
    try:
        deadline = time.monotonic() + 120
        while not (folder / "pids").exists():
            assert job.poll() is None, log.read_text(encoding="utf-8")
            assert time.monotonic() < deadline, "the job process never sent its trial"
            time.sleep(0.05)
        locks = [f"{pid}.lock" for pid in (folder / "pids").read_text(encoding="utf-8").split()]
        assert len(locks) == 2
        job.kill()
        job.wait(timeout=60)
        # The idle worker and the one with a trial in flight both end once their parent is gone.
        deadline = time.monotonic() + 60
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


def test_parallel_lookahead_is_bounded_and_cancel_discards_uncommitted_rows():
    trials = [SimpleNamespace(index=i) for i in range(5)]
    calls = []
    second = threading.Event()
    cancelled = threading.Event()

    def score(trial):
        calls.append(trial.index)
        if trial.index == 0:
            assert second.wait(30)
        else:
            second.set()
        return trial.index

    def here(trial):
        raise AssertionError(f"trial {trial.index} was scored in the parent")

    with ThreadPoolExecutor(max_workers=2) as pool:
        consume = trial_workers.ordered(
            pool, 2, trials, score, here, cancelled.is_set, lambda: False, lambda outcome: ("stopped", outcome)
        )
        assert consume(trials[0]) == 0
        assert sorted(calls) == [0, 1]
        cancelled.set()
        assert consume(trials[1]) == ("stopped", 1)
        assert sorted(calls) == [0, 1]


class _ImmediatePool:
    """A pool that scores on submit, in this thread, and can fail like a broken process pool."""

    def __init__(self, fail_at: int, error: BaseException) -> None:
        self.fail_at, self.error, self.sent, self.shut = fail_at, error, [], False

    def shutdown(self, wait: bool, cancel_futures: bool) -> None:
        self.shut = True

    def submit(self, fn, trial):
        if self.shut:
            raise RuntimeError("cannot schedule new futures after shutdown")
        self.sent.append(trial.index)
        future = Future()
        if trial.index == self.fail_at:
            future.set_exception(self.error)
        else:
            future.set_result(fn(trial))
        return future


def test_a_trial_a_worker_cannot_return_and_every_later_one_are_scored_in_the_parent():
    from concurrent.futures.process import BrokenProcessPool

    for error in (BrokenProcessPool("a worker died"), ImportError("no module")):
        trials = [SimpleNamespace(index=i) for i in range(6)]
        pool = _ImmediatePool(2, error)
        here = []

        def score_here(trial, here=here):
            here.append(trial.index)
            return ("parent", trial.index)

        def fold(pool=pool, trials=trials, score_here=score_here):
            return trial_workers.ordered(
                pool,
                2,
                trials,
                lambda item: ("worker", item.index),
                score_here,
                lambda: False,
                lambda: False,
                lambda outcome: ("stopped", outcome),
            )

        consume = fold()
        outcomes = [consume(trial) for trial in trials]
        assert outcomes == [("worker", 0), ("worker", 1)] + [("parent", i) for i in range(2, 6)]
        assert here == [2, 3, 4, 5]
        # Nothing more is sent to a pool once it failed, in this fold or a later one.
        assert pool.sent == [0, 1, 2, 3] and pool.shut
        later = fold()
        assert [later(trial) for trial in trials] == [("parent", i) for i in range(6)]
        assert pool.sent == [0, 1, 2, 3]


def test_a_trial_not_sent_before_a_cancel_is_scored_by_the_job_as_with_one_worker():
    trials = [SimpleNamespace(index=i) for i in range(3)]
    pool = _ImmediatePool(-1, RuntimeError("never raised"))
    consume = trial_workers.ordered(
        pool,
        2,
        trials,
        lambda item: ("worker", item.index),
        lambda item: ("parent", item.index),
        lambda: True,
        lambda: False,
        lambda outcome: ("stopped", outcome),
    )
    # The job's own run of it meets the cancel at its first step, as one worker's does.
    assert consume(trials[0]) == ("parent", 0)
    assert pool.sent == []


def test_a_frozen_build_or_one_worker_never_starts_a_process(monkeypatch):
    monkeypatch.setattr(trial_workers.os, "cpu_count", lambda: 2)
    assert [trial_workers.width(n) for n in (1, 2, 3, 4)] == [1, 2, 2, 2]
    monkeypatch.setattr(trial_workers.os, "cpu_count", lambda: None)
    assert trial_workers.width(4) == 1
    with ExitStack() as stack:
        assert trial_workers.open_pool(stack, 1) is None
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        assert trial_workers.open_pool(stack, 4) is None


def test_a_stale_partial_block_never_hides_the_next_block(tmp_path):
    from krellbot.api.fold_progress import checkpoint, read_blocks, recover

    planned = ("parameters", "grid_position", "cost_scenario", "fee_bps", "slippage_bps", "pack_sha256")

    def row(i, state="succeeded"):
        return {"trial_id": f"t{i}", "index": i, "config_sha256": f"c{i}", "state": state, **dict.fromkeys(planned)}

    def record(i):
        return {"experiment_id": "exp", "trial_id": f"t{i}", "state": "succeeded", "config_sha256": f"c{i}"}

    results = {"coverage": None, "trials": {f"t{i}": row(i) for i in range(17)}}
    # Trial 0's block stays behind when its delete fails after a full save.
    checkpoint(tmp_path, "exp", 1, {"records": [record(0)]}, results)
    ledger = {"records": [record(i) for i in range(17)]}
    checkpoint(tmp_path, "exp", 1, ledger, results)
    # The last full save holds trials 0 to 15. Trial 16 is only in its progress file.
    ledger["records"].pop()
    results["trials"]["t16"] = row(16, "not_run")
    document = {
        "job_id": "exp",
        "folds": [
            {
                "fold": 1,
                "sweep": {**results, "trial_count": 17, "complete": False},
                "out_of_sample_result": {"status": "not_run"},
            }
        ],
    }
    recover(ledger, document, read_blocks(tmp_path, document))
    assert [r["trial_id"] for r in ledger["records"]] == [f"t{i}" for i in range(17)]
    assert document["folds"][0]["sweep"]["trials"]["t16"]["state"] == "succeeded"
