"""Only parent process may commit results. Workers feed it in declared order."""

import threading

from tests.test_expanded_walk_forward import COSTS
from tests.test_ns06_jobs import _bootstrap_session, _build_app
from tests.test_research_walk_forward import _lock, _reveal_count, _run, _walk_forward, _wf_inputs


def test_process_workers_preserve_all_trial_and_out_of_sample_receipts(tmp_path, monkeypatch):
    from krellbot.api import trial_workers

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
        cost_scenarios=COSTS,
    )
    execution = []

    def run(n):
        monkeypatch.setenv("KRELLBOT_RESEARCH_WORKERS", str(n))
        app = _build_app(tmp_path)
        key = _run(app, *_bootstrap_session(app), request)
        study = app.state.krellbot.jobs.walk_forward_for(key)["walk_forward"]
        assert study["complete"] and all(t["state"] == "succeeded" for t in study["ledger"])
        for row in study["ledger"]:
            assert row.pop("experiment_id") == key
        return study

    real_pool = trial_workers.open_pool

    def counted(stack, workers):
        execution.append(workers)
        return real_pool(stack, workers)

    monkeypatch.setattr(trial_workers, "open_pool", counted)
    serial = run(1)
    assert execution == []
    assert run(2) == serial
    assert execution == [2]
    assert _reveal_count(tmp_path) == 0
    # Declaring a lock requires serialized writes, even if the bytes match.
    request.update(holdout_from_ms=stamps[22], holdout_to_ms=stamps[23])
    run(2)
    assert execution == [2]
    assert _reveal_count(tmp_path) == 0


def test_parallel_lookahead_is_bounded_and_cancel_discards_uncommitted_rows():
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace

    from krellbot.api.trial_workers import ordered

    trials = [SimpleNamespace(index=i) for i in range(5)]
    calls = []
    second = threading.Event()
    cancelled = threading.Event()

    def score(trial):
        calls.append(trial.index)
        if trial.index == 0:
            assert second.wait(3)
        else:
            second.set()
        return trial.index

    with ThreadPoolExecutor(max_workers=2) as pool:
        consume = ordered(pool, 2, trials, score, cancelled.is_set, lambda: False, lambda trial: "stopped")
        assert consume(trials[0]) == 0
        assert sorted(calls) == [0, 1]
        cancelled.set()
        assert consume(trials[1]) == "stopped"
        assert sorted(calls) == [0, 1]


def test_unremoved_partial_block_never_supersedes_a_later_full_save(tmp_path):
    from krellbot.api.fold_progress import checkpoint, recover

    def row(i):
        return {"trial_id": str(i), "state": "succeeded", "index": i, "config_sha256": str(i)}

    def trial(i):
        return {"experiment_id": "exp", "trial_id": str(i), "state": "succeeded", "config_sha256": str(i)}

    ledger = {"records": [trial(0)]}
    sweep = {"coverage": {"count": 1}, "trial_count": 17, "complete": False, "trials": {"0": row(0)}}
    checkpoint(tmp_path, ledger, sweep, 1)
    sweep["coverage"] = {"count": 16}
    sweep["trials"] = {str(i): row(i) for i in range(17)}
    ledger["records"] = [trial(i) for i in range(17)]
    checkpoint(tmp_path, ledger, sweep, 1)
    ledger["records"].pop()
    sweep["trials"]["16"]["state"] = "not_run"
    document = {"job_id": "exp", "folds": [{"fold": 1, "sweep": sweep, "out_of_sample_result": {"status": "not_run"}}]}
    recover(tmp_path, ledger, document)
    assert len(ledger["records"]) == 17
    assert sweep["coverage"] == {"count": 16}
