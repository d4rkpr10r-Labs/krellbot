"""Workers only score in-sample trials. The parent records them in the planned order (ADR 0711)."""

import json
import os
import sys
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack
from types import SimpleNamespace

from krellbot.api import trial_workers
from tests.test_expanded_walk_forward import FOUR_COSTS
from tests.test_ns06_jobs import _bootstrap_session, _build_app
from tests.test_research_walk_forward import _lock, _reveal_count, _run, _walk_forward, _wf_inputs


def _die_in_worker(*_args, **_kwargs):
    # Stands in for a worker the system kills mid-trial (out of memory, a crash).
    os._exit(1)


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
    pools = []
    real_open = trial_workers.open_pool

    def counted(stack, workers):
        pool = real_open(stack, workers)
        if pool is not None:
            pools.append((workers, type(pool).__name__))
        return pool

    monkeypatch.setattr(trial_workers, "open_pool", counted)
    # The pool's size must not depend on the test machine's processors.
    monkeypatch.setattr(trial_workers.os, "cpu_count", lambda: 4)
    return pools


def test_process_workers_preserve_all_trial_and_out_of_sample_receipts(tmp_path, monkeypatch):
    request, stamps = _expanded_request(tmp_path)
    pools = _count_pools(monkeypatch)
    serial = _study(tmp_path, monkeypatch, 1, request)
    assert pools == []
    assert _study(tmp_path, monkeypatch, 2, request) == serial
    assert pools == [(2, "ProcessPoolExecutor")]
    assert _reveal_count(tmp_path) == 0
    # Declaring holdout bounds scores every trial in the parent, even if the bytes would match.
    request.update(holdout_from_ms=stamps[22], holdout_to_ms=stamps[23])
    _study(tmp_path, monkeypatch, 2, request)
    assert pools == [(2, "ProcessPoolExecutor")]
    assert _reveal_count(tmp_path) == 0


def test_a_worker_that_dies_leaves_the_same_study_as_one_worker(tmp_path, monkeypatch):
    request, _stamps = _expanded_request(tmp_path)
    pools = _count_pools(monkeypatch)
    serial = _study(tmp_path, monkeypatch, 1, request)
    monkeypatch.setattr(trial_workers, "score", _die_in_worker)
    # Every worker dies on its first trial. The parent scores each trial itself; none is recorded failed.
    assert _study(tmp_path, monkeypatch, 2, request) == serial
    assert pools == [(2, "ProcessPoolExecutor")]


def test_a_cancel_with_workers_records_the_same_trials_as_one_worker_and_leaves_no_process(tmp_path, monkeypatch):
    import multiprocessing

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
    assert pools == [(2, "ProcessPoolExecutor")]
    assert views[0] == views[1]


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
            pool, 2, trials, score, here, cancelled.is_set, lambda: False, lambda trial: "stopped"
        )
        assert consume(trials[0]) == 0
        assert sorted(calls) == [0, 1]
        cancelled.set()
        assert consume(trials[1]) == "stopped"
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
                lambda trial: "stopped",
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
