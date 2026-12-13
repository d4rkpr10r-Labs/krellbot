"""Local Bayesian optimization must never turn a development run into a reveal."""

import pytest

from tests.test_expanded_walk_forward import GRID
from tests.test_ns06_jobs import _bootstrap_session, _build_app, _submit_job
from tests.test_research_sweep_trial_ledger import _inputs, _run, _sweep
from tests.test_research_walk_forward import _lock, _reveal_count

SEARCH = {"model": "gp_ucb_v1", "budget": 4}


def test_posterior_moves_toward_the_better_neighbour_and_preserves_direction():
    from krellbot.application.bayesian_sweep import propose

    candidates = [(i,) for i in range(8)]
    assert propose(candidates, {(0,): 1, (7,): -1}, higher=True)[0] == (1,)
    assert propose(candidates, {(0,): 1, (7,): -1}, higher=False)[0] == (6,)
    assert propose(candidates, {(0,): None}, higher=True)[0] == (1,)


@pytest.mark.parametrize(
    "optimizer",
    [
        True,
        None,
        {},
        {"model": "gp_ucb_v2", "budget": 4},
        {**SEARCH, "budget": True},
        {**SEARCH, "reveal": True},
        {**SEARCH, "budget": 65},
    ],
)
def test_unrecognized_options_cannot_fall_back_to_revealing_sweep(tmp_path, optimizer):
    csv, pack, stamps = _inputs(tmp_path)
    app = _build_app(tmp_path)
    payload = _sweep(pack, csv, stamps)
    payload["optimizer"] = optimizer
    status, body = _submit_job(app, *_bootstrap_session(app), payload)
    assert status == 400 and body["code"] == "invalid_sweep"
    assert not app.state.krellbot.jobs.list_jobs()


def test_budgeted_search_never_scores_or_reveals_the_lock_and_repeats(tmp_path, monkeypatch):
    from krellbot.api.jobs import JobManager
    from krellbot.application.research import ResearchService

    csv, pack, stamps = _inputs(tmp_path, GRID)
    app = _build_app(tmp_path)
    auth = _bootstrap_session(app)
    _lock(tmp_path, stamps[22], stamps[23])
    seen = []
    original = ResearchService._run

    def observe(self, request, *args, **kwargs):
        seen.append((request.from_ms, request.to_ms, request.confirmation))
        return original(self, request, *args, **kwargs)

    monkeypatch.setattr(ResearchService, "_run", observe)
    monkeypatch.setattr(JobManager, "_score_sweep_holdout", lambda *_: pytest.fail("must never attempt a reveal"))
    payload = _sweep(pack, csv, stamps, optimizer=SEARCH)

    def run():
        key = _run(app, *auth, payload)
        result = app.state.krellbot.jobs.sweep_for(key)["sweep"]
        assert result["optimizer"]["budget"] == 4 and result["optimizer"]["candidates"] == 64
        assert len(result["optimizer"]["proposals"]) == 4
        assert result["trial_count"] == len(result["ledger"]) == 12
        assert result["holdout"]["status"] == "not_scored" and result["holdout"]["run"] is None
        assert result["best"] and all(t["state"] == "succeeded" for t in result["trials"])
        assert len({tuple(t["grid_position"]) for t in result["trials"]}) == 4
        return result["trials"], result["optimizer"]

    assert run() == run()
    assert seen == [(stamps[3], stamps[21], False)] * 24
    assert _reveal_count(tmp_path) == 0


def test_overlapping_window_never_reaches_engine(tmp_path, monkeypatch):
    from krellbot.application.research import Backtester

    csv, pack, stamps = _inputs(tmp_path)
    app = _build_app(tmp_path)
    auth = _bootstrap_session(app)
    _lock(tmp_path, stamps[18], stamps[23])
    monkeypatch.setattr(Backtester, "run", lambda *_: pytest.fail("holdout scored"))
    payload = _sweep(pack, csv, stamps, optimizer=SEARCH)
    key = _run(app, *auth, payload)
    result = app.state.krellbot.jobs.sweep_for(key)["sweep"]
    assert result["best"] is None
    assert all(t["code"] == "holdout_overlap" for t in result["trials"])
    assert _reveal_count(tmp_path) == 0
