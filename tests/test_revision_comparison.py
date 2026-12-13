"""Only verified development runs on equivalent terms can appear together."""

from tests.test_paper_vs_replay_attribution import _tree
from tests.test_research_run_identity import (
    StrategyDraftService,
    _bootstrap_session,
    _build_app,
    _get,
    _pack,
    _read_headers,
    _request,
    _run,
    _write_csv,
)


def seed(home):
    service = StrategyDraftService(home=home)
    csv = _write_csv(home / "inputs", "candles.csv")
    app = _build_app(home)
    auth = _bootstrap_session(app)

    def submit(stop, **options):
        pack = _pack()
        pack["risk"]["stop"]["pct"] = stop
        revision = service.create(pack)["revision_id"]
        return _run(app, *auth, _request(None, csv, revision_id=revision, **options))

    ids = [submit(stop) for stop in (6, 7, 8, 9, 10)]
    return app, auth, submit, ids


def test_five_saved_revisions_compare_without_writing_or_copying_traces(home, monkeypatch):
    app, auth, submit, ids = seed(home)
    submit(11, starting_cash=50000)
    submit(12, fee_bps=30)
    submit(13, to_ms=4 * 3600000)
    url = f"/api/v1/jobs/{ids[0]}/revision-comparison"
    before = _tree(home)
    assert _get(app, url, _read_headers("", ""))[0] == 403
    monkeypatch.setattr(app.state.krellbot.jobs, "result_for", lambda *_: 1 / 0)
    status, report = _get(app, url, _read_headers(*auth))
    assert status == 200
    assert report["basis"] == "development"
    assert report["terms"]["starting_cash"] == "10000"
    assert report["terms"]["fee_bps"] == 10
    assert len({row["revision_id"] for row in report["revisions"]}) == 5
    assert report["revisions"][0]["job_id"] == ids[0]
    assert {row["job_id"] for row in report["revisions"]} == set(ids)
    assert all("buy_hold_pct" in r and "trade_count" in r for r in report["revisions"])
    assert str(home) not in str(report)
    assert _tree(home) == before


def test_bad_receipts_and_confirmation_runs_are_excluded(home):
    app, auth, _, ids = seed(home)
    jobs = app.state.krellbot.jobs
    jobs._jobs[ids[1]].run["request"]["confirmation"] = True
    jobs._jobs[ids[2]].result["legacy_receipt"]["metrics"]["trade_count"] = 999
    jobs._jobs[ids[3]].run["request"]["revision_id"] = jobs._jobs[ids[4]].run["request"]["revision_id"]

    def get(i):
        return _get(app, f"/api/v1/jobs/{ids[i]}/revision-comparison", _read_headers(*auth))

    assert {r["job_id"] for r in get(0)[1]["revisions"]} == {ids[0], ids[4]}
    for i in (1, 2, 3):
        assert get(i)[0] == 409


def test_later_holdout_lock_hides_the_scored_interval_without_revealing_it(home):
    from krellbot.application.research import holdout_lock_key
    from krellbot.research.holdout_locks import record_holdout_lock

    app, auth, _, ids = seed(home)
    key = holdout_lock_key(_pack(), venue="kraken", pair="SUIUSD", timeframe="1h")
    record_holdout_lock(
        home,
        key,
        holdout_from_ms=3600000,
        holdout_to_ms=2 * 3600000,
        locked_at="2026-11-30T00:00:00Z",
        job_id="source",
        run_id=None,
    )
    before = _tree(home)
    assert _get(app, f"/api/v1/jobs/{ids[0]}/revision-comparison", _read_headers(*auth))[0] == 409
    assert _tree(home) == before
