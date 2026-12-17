"""Model proposals must not inherit process-wide decimal defaults."""

from decimal import ROUND_DOWN, DefaultContext, Inexact

from krellbot.application.bayesian_sweep import propose


def test_proposal_and_posterior_ignore_default_context(monkeypatch):
    candidates = [(i,) for i in range(8)]
    seen = {(0,): 1, (7,): -1}
    expected = propose(candidates, seen, higher=True)
    assert expected[0] == (1,)
    monkeypatch.setattr(DefaultContext, "rounding", ROUND_DOWN)
    monkeypatch.setitem(DefaultContext.traps, Inexact, True)
    assert repr(propose(candidates, seen, higher=True)) == repr(expected)


def test_ordered_development_receipts_ignore_default_rounding(tmp_path, monkeypatch):
    from tests.test_bayesian_sweep import SEARCH
    from tests.test_expanded_walk_forward import GRID
    from tests.test_ns06_jobs import _bootstrap_session, _build_app
    from tests.test_research_sweep_trial_ledger import _inputs, _run, _sweep
    from tests.test_research_walk_forward import _lock, _reveal_count

    csv, pack, stamps = _inputs(tmp_path, GRID)
    app = _build_app(tmp_path)
    auth = _bootstrap_session(app)
    _lock(tmp_path, stamps[22], stamps[23])
    payload = _sweep(pack, csv, stamps, optimizer=SEARCH)

    def receipts():
        key = _run(app, *auth, payload)
        result = app.state.krellbot.jobs.sweep_for(key)["sweep"]
        assert len(result["optimizer"]["proposals"]) == 4
        assert len(result["trials"]) == 12
        assert all(t["state"] == "succeeded" for t in result["trials"])
        assert result["holdout"]["status"] == "not_scored"
        return result["optimizer"], result["trials"]

    baseline = receipts()
    monkeypatch.setattr(DefaultContext, "rounding", ROUND_DOWN)
    assert receipts() == baseline
    assert _reveal_count(tmp_path) == 0
