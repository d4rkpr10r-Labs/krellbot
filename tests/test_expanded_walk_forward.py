"""An opt-in grid crosses bounded declarative variants and unique cost scenarios."""

import json

from tests.test_ns06_jobs import _bootstrap_session, _build_app, _submit_job
from tests.test_research_walk_forward import _lock, _reveal_count, _run, _walk_forward, _wf_inputs

GRID = [
    {"path": "risk.max_account_pct", "type": "integer", "values": [10, 20, 30, 40, 50, 60, 80, 100]},
    {"path": "risk.stop.pct", "type": "number", "values": [2, 3, 4, 5, 10, 20, 30, 50]},
]
COSTS = [{"fee_bps": i, "slippage_bps": 5} for i in range(4)]


def test_expanded_16_by_256_preflight_keeps_original_bounds_and_holdout(tmp_path):
    csv, pack, stamps = _wf_inputs(tmp_path, GRID)
    app = _build_app(tmp_path, runner=lambda payload: {"ok": True, "result_ref": "fixture"})
    auth = _bootstrap_session(app)
    payload = _walk_forward(
        pack, csv, stamps, out_of_sample_bars=1, fee_bps=None, slippage_bps=None, cost_scenarios=COSTS
    )

    def submit(**kwargs):
        return _submit_job(app, *auth, {**payload, **kwargs})

    assert submit()[1]["code"] == "walk_forward_too_large"
    assert submit(profile=True)[1]["code"] == "invalid_walk_forward"
    payload["profile"] = "expanded_v1"
    assert submit(cost_scenarios=COSTS + [{"fee_bps": 5, "slippage_bps": 5}])[1]["code"] == "walk_forward_too_large"
    status, body = submit(to_ms=stamps[22])
    assert status == 400 and "16 folds" in body["message"]
    assert submit()[0] == 200
    _lock(tmp_path, stamps[21], stamps[23])
    status, body = submit()
    assert status == 400 and "holdout" in body["code"]
    assert _reveal_count(tmp_path) == 0


def test_sixteen_folds_score_in_sequence_and_restart(tmp_path):
    csv, pack, stamps = _wf_inputs(tmp_path, [{"path": "risk.stop.pct", "type": "number", "values": [2, 4]}])
    app = _build_app(tmp_path)
    auth = _bootstrap_session(app)
    _lock(tmp_path, stamps[22], stamps[23])
    payload = _walk_forward(pack, csv, stamps, profile="expanded_v1", out_of_sample_bars=1)
    key = _run(app, *auth, payload)
    view = app.state.krellbot.jobs.walk_forward_for(key)
    result = view["walk_forward"]
    assert result["profile"] == "expanded_v1"
    assert result["trial_count"] == len(result["ledger"]) == 32
    assert [f["fold"] for f in result["folds"]] == list(range(1, 17))
    assert all(f["out_of_sample_result"]["status"] == "scored" for f in result["folds"])
    assert _reveal_count(tmp_path) == 0
    assert _build_app(tmp_path).state.krellbot.jobs.walk_forward_for(key) == view


def test_expanded_in_flight_recovery_and_corrupt_progress(tmp_path, monkeypatch):
    from krellbot.api.jobs import JobManager

    csv, pack, stamps = _wf_inputs(tmp_path, GRID)
    app = _build_app(tmp_path)
    auth = _bootstrap_session(app)
    payload = _walk_forward(
        pack,
        csv,
        stamps,
        profile="expanded_v1",
        to_ms=stamps[9],
        fee_bps=None,
        slippage_bps=None,
        cost_scenarios=COSTS[:2],
    )
    original = JobManager._run_sweep_trial
    snapshots = []
    from krellbot.api import fold_progress

    checkpoint = fold_progress.checkpoint

    def interrupted(directory, ledger, results, fold):
        if len(ledger["records"]) == 30:
            raise OSError("simulated block write failure")
        return checkpoint(directory, ledger, results, fold)

    monkeypatch.setattr(fold_progress, "checkpoint", interrupted)

    def check(self, *args, **kwargs):
        if len(snapshots) == 0 and args[0].index == 17:
            key = self._running_id
            snapshots.append(self.walk_forward_for(key)["walk_forward"])
            folder = tmp_path / "research-sweeps" / key
            partial = next(folder.glob("progress-*.json"))
            before = partial.read_bytes()
            partial.write_text(json.dumps({"job_id": "different"}))
            snapshots.append(self.walk_forward_for(key))
            partial.write_bytes(before)
        if args[0].index == 34:
            snapshots.append(self.walk_forward_for(self._running_id)["walk_forward"])
        return original(self, *args, **kwargs)

    monkeypatch.setattr(JobManager, "_run_sweep_trial", check)
    key = _run(app, *auth, payload)
    result = app.state.krellbot.jobs.walk_forward_for(key)["walk_forward"]
    assert len(snapshots[0]["ledger"]) == 17 and snapshots[1] is None
    assert len(snapshots[2]["ledger"]) == 34
    assert len(result["ledger"]) == 128 and result["complete"]
    assert not list((tmp_path / "research-sweeps" / key).glob("progress-*.json"))
