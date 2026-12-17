"""Standalone parameter and cost sweeps. All data are local synthetic bars."""

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from krellbot.api import jobs, trial_workers
from krellbot.application.research import ResearchService
from tests.test_ns06_jobs import _bootstrap_session, _build_app
from tests.test_research_coverage_manifest import _determinism_inputs
from tests.test_research_sweep_trial_ledger import (
    _holdout,
    _inputs,
    _run,
    _sweep,
)
from tests.test_research_walk_forward import _lock, _reveal_count


@pytest.fixture
def launch(tmp_path, monkeypatch):
    managers = []

    def start(workers=2):
        monkeypatch.setenv("KRELLBOT_RESEARCH_WORKERS", str(workers))
        app = _build_app(tmp_path)
        auth = _bootstrap_session(app)
        manager = app.state.krellbot.jobs
        managers.append(manager)

        def run(payload, expect="succeeded"):
            key = _run(app, *auth, payload, expect=expect)
            study = manager.sweep_for(key)["sweep"]
            for row in study["ledger"]:
                assert row.pop("experiment_id") == key
            return study

        return manager, run

    yield start
    for manager in managers:
        manager._stop.set()
        manager._wake.set()
        for worker in manager._workers:
            worker.join(timeout=5)


def test_spawned_grid_preserves_receipt_ids_ties_costs_and_order(tmp_path, monkeypatch, launch):
    csv, pack, stamps = _inputs(tmp_path)
    payload = _sweep(pack, csv, stamps)
    pools = []
    real = trial_workers.open_pool

    def counted(stack, workers):
        pools.append(workers)
        return real(stack, workers)

    monkeypatch.setattr(trial_workers, "open_pool", counted)
    _, serial = launch(1)
    reference = serial(payload)
    assert pools == []
    assert reference["best"]["trial_id"] == "t16"
    assert len(reference["ledger"]) == 27
    assert all(row["state"] == "succeeded" for row in reference["ledger"])
    _, parallel = launch()
    assert parallel(payload) == reference
    assert pools == [2]


def test_writers_adaptive_search_and_single_trial_never_speculate(tmp_path, monkeypatch, launch):
    csv, pack, stamps = _inputs(tmp_path)
    _, run = launch()
    pools = []
    monkeypatch.setattr(trial_workers, "open_pool", lambda *_: pools.append("opened"))
    adaptive = run(_sweep(pack, csv, stamps, optimizer={"model": "gp_ucb_v1", "budget": 3}))
    assert len(adaptive["optimizer"]["proposals"]) == 3
    assert adaptive["holdout"]["status"] == "not_scored"
    declared = run(_sweep(pack, csv, stamps, **_holdout(stamps)))
    assert declared["holdout"]["status"] == "scored" and _reveal_count(tmp_path) == 1
    csv, _, pack = _determinism_inputs(tmp_path)
    single = run(_sweep(pack, csv, stamps, cost_scenarios=None))
    assert single["trial_count"] == 1 and single["complete"]
    assert pools == []


@pytest.mark.parametrize("action", ["complete", "cancel", "deadline", "late_lock"])
def test_out_of_order_grid_has_one_writer_and_discards_uncommitted_work(tmp_path, monkeypatch, launch, action):
    csv, pack, stamps = _inputs(tmp_path)
    if action != "late_lock":
        _lock(tmp_path, stamps[22], stamps[23])
    manager, run = launch()
    submissions, writers, reveals = [], set(), []
    second_finished = threading.Event()
    elapsed = [0]
    monkeypatch.setattr(jobs, "_sweep_clock", lambda: elapsed[0])
    persist = manager._persist_sweep
    reveal = jobs.record_holdout_reveal

    def save(key, ledger, results):
        writers.add(threading.get_ident())
        saved = persist(key, ledger, results)
        if len(ledger["records"]) == 1:
            if action == "cancel":
                manager.cancel(key)
            elif action == "deadline":
                elapsed[0] = jobs.SWEEP_WALL_TIME_LIMIT_S
            elif action == "late_lock":
                _lock(tmp_path, stamps[20], stamps[23])
        return saved

    def record(*args, **kwargs):
        reveals.append(threading.get_ident())
        return reveal(*args, **kwargs)

    class Reversed(ThreadPoolExecutor):
        def submit(self, evaluate, trial):
            submissions.append(trial.index)

            def overlap():
                result = evaluate(trial)
                if trial.index == 0:
                    assert second_finished.wait(5)
                elif trial.index == 1:
                    second_finished.set()
                return result

            return super().submit(overlap)

    monkeypatch.setattr(manager, "_persist_sweep", save)
    monkeypatch.setattr(jobs, "record_holdout_reveal", record)
    monkeypatch.setattr(trial_workers, "open_pool", lambda stack, n: stack.enter_context(Reversed(n)))
    state = {"cancel": "cancelled", "deadline": "failed"}.get(action, "succeeded")
    study = run(_sweep(pack, csv, stamps, cost_scenarios=None), expect=state)
    assert second_finished.is_set()
    assert len(writers) == 1
    assert [row["trial_id"] for row in study["ledger"]] == [f"t{i:02}" for i in range(1, 10)]
    assert study["trials"][0]["state"] == "succeeded"
    if action in {"cancel", "deadline"}:
        assert submissions == [0, 1]
        assert not study["complete"]
        assert all(row["state"] == "cancelled" for row in study["ledger"][1:])
        assert study["holdout"]["code"] == ("cancelled" if action == "cancel" else "sweep_time_limit")
    elif action == "late_lock":
        assert study["holdout"]["code"] == "best_trial_scored_holdout"
    else:
        assert submissions == list(range(9))
        assert study["complete"] and study["holdout"]["status"] == "scored"
        assert reveals == list(writers)
    assert _reveal_count(tmp_path) == (1 if action == "complete" else 0)


@pytest.mark.parametrize("failure", ["score", "future", "submit"])
def test_unknown_worker_window_never_confirms_a_successful_neighbour(tmp_path, monkeypatch, launch, failure):
    csv, pack, stamps = _inputs(tmp_path)
    _lock(tmp_path, stamps[22], stamps[23])
    _, run = launch()
    dispatched = []
    service_run = ResearchService.run

    def score(self, request, **kwargs):
        if failure == "score" and not request.confirmation and request.pack["risk"]["stop"]["pct"] == 50:
            raise RuntimeError("private failure")
        return service_run(self, request, **kwargs)

    class Fault(ThreadPoolExecutor):
        def submit(self, evaluate, trial):
            dispatched.append(trial.index)
            if trial.index == 1:
                if failure == "submit":
                    raise RuntimeError("private failure")
                if failure == "future":
                    return super().submit(int, "private failure")
            return super().submit(evaluate, trial)

    monkeypatch.setattr(ResearchService, "run", score)
    monkeypatch.setattr(trial_workers, "open_pool", lambda stack, n: stack.enter_context(Fault(n)))
    study = run(_sweep(pack, csv, stamps, cost_scenarios=None))
    assert dispatched == list(range(9))
    assert study["best"] and study["complete"]
    assert study["holdout"]["code"] == "best_trial_scored_holdout"
    assert any(row["state"] == "failed" for row in study["ledger"])
    assert "private failure" not in str(study)
    assert _reveal_count(tmp_path) == 0


def test_locked_window_is_refused_before_worker_backtests(tmp_path, monkeypatch, launch):
    from krellbot.application.research import Backtester

    csv, pack, stamps = _inputs(tmp_path)
    _lock(tmp_path, stamps[18], stamps[23])
    _, run = launch()
    scored = []
    monkeypatch.setattr(Backtester, "run", lambda *_: scored.append("unexpected"))
    monkeypatch.setattr(trial_workers, "open_pool", lambda stack, n: stack.enter_context(ThreadPoolExecutor(n)))
    study = run(_sweep(pack, csv, stamps))
    assert not scored and not study["best"]
    assert all(row["code"] == "holdout_overlap" for row in study["trials"])
    assert _reveal_count(tmp_path) == 0


def test_cancelling_during_lost_final_score_cannot_publish_a_winner(tmp_path, monkeypatch, launch):
    from concurrent.futures import Future

    csv, pack, stamps = _inputs(tmp_path)
    _lock(tmp_path, stamps[22], stamps[23])
    manager, run = launch()
    active = []
    persist = manager._persist_sweep

    def save(key, ledger, results):
        active.append(key)
        return persist(key, ledger, results)

    class Lost(Future):
        def result(self, timeout=None):
            manager.cancel(active[-1])
            raise RuntimeError("private failure")

    class BrokenFinal(ThreadPoolExecutor):
        def submit(self, evaluate, trial):
            if trial.index == 8:
                return Lost()
            return super().submit(evaluate, trial)

    monkeypatch.setattr(manager, "_persist_sweep", save)
    monkeypatch.setattr(trial_workers, "open_pool", lambda stack, n: stack.enter_context(BrokenFinal(n)))
    study = run(_sweep(pack, csv, stamps, cost_scenarios=None), expect="cancelled")
    assert not study["complete"] and study["best"] is None
    assert [row["state"] for row in study["ledger"]] == ["succeeded"] * 8 + ["cancelled"]
    assert study["holdout"]["code"] == "cancelled" and _reveal_count(tmp_path) == 0


@pytest.mark.parametrize("locked", [False, True])
def test_cancellation_during_grid_shutdown_keeps_trials_without_selecting(tmp_path, monkeypatch, launch, locked):
    csv, pack, stamps = _inputs(tmp_path)
    if locked:
        _lock(tmp_path, stamps[22], stamps[23])
    manager, run = launch()
    active = []
    persist = manager._persist_sweep

    def save(key, ledger, results):
        active.append(key)
        return persist(key, ledger, results)

    class StopOnExit(ThreadPoolExecutor):
        def __exit__(self, *args):
            result = super().__exit__(*args)
            manager.cancel(active[-1])
            return result

    monkeypatch.setattr(manager, "_persist_sweep", save)
    monkeypatch.setattr(trial_workers, "open_pool", lambda stack, n: stack.enter_context(StopOnExit(n)))
    study = run(_sweep(pack, csv, stamps, cost_scenarios=None), expect="cancelled")
    assert [row["state"] for row in study["ledger"]] == ["succeeded"] * 9
    assert not study["complete"] and study["best"] is None
    assert not study["neighbours"] and not study["best_by_cost_scenario"]
    assert study["holdout"]["code"] == "cancelled" and _reveal_count(tmp_path) == 0


def test_pool_open_failure_records_the_whole_grid_without_retry_or_reveal(tmp_path, monkeypatch, launch):
    csv, pack, stamps = _inputs(tmp_path)
    _lock(tmp_path, stamps[22], stamps[23])
    _, run = launch()
    attempts = []

    def unavailable(stack, width):
        attempts.append(width)
        raise OSError("private host detail")

    monkeypatch.setattr(trial_workers, "open_pool", unavailable)
    study = run(_sweep(pack, csv, stamps, cost_scenarios=None), expect="failed")
    assert attempts == [2]
    assert [row["state"] for row in study["ledger"]] == ["failed"] * 9
    assert all(t["code"] == "job_failed" and t["run"]["state"] == "failed" for t in study["trials"])
    assert not study["complete"] and study["best"] is None
    assert study["holdout"]["status"] == "not_scored" and _reveal_count(tmp_path) == 0
    assert "private host detail" not in str(study)


def test_cancel_during_grid_selection_drops_unpublished_rankings(tmp_path, monkeypatch, launch):
    csv, pack, stamps = _inputs(tmp_path)
    manager, run = launch()
    choose = jobs.select

    def select_and_cancel(results):
        choice = choose(results)
        manager.cancel(results["job_id"])
        return choice

    monkeypatch.setattr(jobs, "select", select_and_cancel)
    monkeypatch.setattr(trial_workers, "open_pool", lambda stack, n: stack.enter_context(ThreadPoolExecutor(n)))
    study = run(_sweep(pack, csv, stamps, cost_scenarios=None), expect="cancelled")
    assert [row["state"] for row in study["ledger"]] == ["succeeded"] * 9
    assert not study["complete"] and study["best"] is None
    assert not study["neighbours"] and not study["best_by_cost_scenario"]
    assert study["holdout"]["code"] == "cancelled"


@pytest.mark.parametrize("stage", ["submit", "result"])
def test_lazy_process_startup_failure_cannot_complete_the_grid(tmp_path, monkeypatch, launch, stage):
    from concurrent.futures import Future
    from concurrent.futures.process import BrokenProcessPool

    csv, pack, stamps = _inputs(tmp_path)
    _lock(tmp_path, stamps[22], stamps[23])
    _, run = launch()
    submitted = []

    class Unavailable:
        def submit(self, evaluate, trial):
            submitted.append(trial.index)
            if stage == "submit":
                raise OSError("private process failure")
            future = Future()
            future.set_exception(BrokenProcessPool("private process failure"))
            return future

    monkeypatch.setattr(trial_workers, "open_pool", lambda *_: Unavailable())
    study = run(_sweep(pack, csv, stamps, cost_scenarios=None), expect="failed")
    assert submitted == list(range(9))
    assert [row["state"] for row in study["ledger"]] == ["failed"] * 9
    assert not study["complete"] and study["best"] is None
    assert study["holdout"]["status"] == "not_scored" and _reveal_count(tmp_path) == 0
    assert "private process failure" not in str(study)
