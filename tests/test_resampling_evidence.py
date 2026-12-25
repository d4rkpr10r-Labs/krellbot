"""Exercise the authenticated study route with real successful local backtests."""

import hashlib
import json

import pytest

from tests.test_int05_job_holdout import _wait_terminal, _write_pack
from tests.test_ns06_api import TEST_PORT, asgi_call
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session, _build_app, _submit_job

UNAVAILABLE = (404, {"code": "statistics_unavailable"})


def _completed(home, app=None):
    csv = home / "prices.csv"
    csv.write_text(
        "ts_ms,open,high,low,close,volume\n"
        + "".join(
            f"{i * 3600000},{p},{p + 1},{p - 1},{p + (i % 2)},100\n"
            for i, p in enumerate([10, 8, 11, 13, 10, 9, 11, 12] * 9)
        )
    )
    if app is None:
        app = _build_app(home)
    auth = _bootstrap_session(app)
    _, job = _submit_job(
        app,
        *auth,
        {
            "pack_path": str(_write_pack(home)),
            "venue": "kraken",
            "pair": "SUIUSD",
            "timeframe": "1h",
            "dataset_csv": str(csv),
        },
    )
    assert _wait_terminal(app.state.krellbot.jobs, job["id"])["state"] == "succeeded"
    return app, auth, job["id"]


def _read(app, auth, job_id):
    status, _, body, _ = asgi_call(
        app,
        method="GET",
        path=f"/api/v1/jobs/{job_id}/statistics/123",
        headers=[("Host", f"127.0.0.1:{TEST_PORT}"), *_auth_headers(*auth)],
    )
    return status, json.loads(body)


def _reopen(home, job_id):
    app = _build_app(home)
    return _read(app, _bootstrap_session(app), job_id)


@pytest.mark.parametrize("change", ["amounts", "order", "missing"])
def test_matching_job_receipt_and_counts_cannot_authorize_replaced_trades(tmp_path, change):
    app, auth, job_id = _completed(tmp_path)
    jobs = app.state.krellbot.jobs
    before = jobs.result_for(job_id)
    status, report = _read(app, auth, job_id)
    assert status == 200 and report["trade_count"] == 17
    analytics = jobs.analytics_for(job_id)
    if change == "amounts":
        analytics["trades"][0].update(net_pnl="-900", return_pct="-90")
    elif change == "order":
        analytics["trades"].reverse()
    else:
        analytics["trades"] = analytics["risk"]["trade_count"] = None
    jobs._analytics_path(job_id).write_text(json.dumps(analytics))
    assert _read(app, auth, job_id) == UNAVAILABLE
    assert _reopen(tmp_path, job_id) == UNAVAILABLE
    assert jobs.result_for(job_id) == before


@pytest.mark.parametrize("field", ["target", "input", "warmup", "order"])
def test_changed_trace_after_restart_cannot_supply_entry_rule_evidence(tmp_path, field):
    app, auth, job_id = _completed(tmp_path)
    assert _read(app, auth, job_id)[0] == 200
    path = tmp_path / "research-jobs" / f"{job_id}.json"
    payload = json.loads(path.read_text())
    trace = payload["result"]["trace"]
    assert trace[10]["target"]["reason"] == "entry"
    if field == "target":
        trace[10]["target"]["reason"] = "flat"
    elif field == "input":
        trace[11]["input"]["close"] = trace[11]["input"]["open"]
    elif field == "warmup":
        trace[10]["warmup"] = True
    else:
        trace[10], trace[11] = trace[11], trace[10]
    path.write_text(json.dumps(payload))
    assert _reopen(tmp_path, job_id) == UNAVAILABLE


def test_valid_restart_reproduces_original_hash_without_sources_and_legacy_jobs_stay_readable(tmp_path):
    app, auth, job_id = _completed(tmp_path)
    jobs = app.state.krellbot.jobs
    result = jobs.result_for(job_id)
    analytics = jobs.analytics_for(job_id)
    canonical = json.dumps(
        [analytics["trades"], result["trace"]], sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    status, report = _read(app, auth, job_id)
    assert status == 200 and report["inputs_sha256"] == hashlib.sha256(canonical.encode()).hexdigest()
    (tmp_path / "prices.csv").unlink()
    assert _reopen(tmp_path, job_id) == (status, report)
    proof = tmp_path / "research-statistics" / f"{job_id}.sha256"
    proof.write_bytes(b"f" * 64)
    assert _read(app, auth, job_id) == UNAVAILABLE
    proof.unlink()
    assert _reopen(tmp_path, job_id) == UNAVAILABLE
    restored = _build_app(tmp_path).state.krellbot.jobs
    assert restored.result_for(job_id) == result
    assert restored.analytics_for(job_id) == analytics
    assert not proof.exists()


def test_study_evidence_write_failure_preserves_the_receipt_and_analytics(tmp_path):
    (tmp_path / "research-statistics").write_text("occupied")
    app, auth, job_id = _completed(tmp_path)
    jobs = app.state.krellbot.jobs
    assert jobs.result_for(job_id)["legacy_receipt"]
    assert jobs.analytics_for(job_id)["trades"]
    assert _read(app, auth, job_id) == UNAVAILABLE


def test_hashing_failure_keeps_the_completed_backtest_and_withholds_its_study(tmp_path, monkeypatch):
    from krellbot.application import research_resampling

    def exhausted(trades, trace):
        raise MemoryError

    monkeypatch.setattr(research_resampling, "inputs_sha256", exhausted)
    app, auth, job_id = _completed(tmp_path)
    jobs = app.state.krellbot.jobs
    assert jobs.result_for(job_id)["legacy_receipt"]
    assert jobs.analytics_for(job_id)["trades"]
    assert not (tmp_path / "research-statistics").exists()
    monkeypatch.undo()
    assert _read(app, auth, job_id) == UNAVAILABLE


def test_study_inputs_are_hashed_outside_the_job_lock_and_the_event_loop(tmp_path, monkeypatch):
    import asyncio

    from krellbot.application import research_resampling

    app = _build_app(tmp_path)
    lock = app.state.krellbot.jobs._lock
    original = research_resampling.inputs_sha256
    seen = []

    def watched(trades, trace):
        # The lock is not reentrant: a thread that already holds it waits out the timeout.
        free = lock.acquire(timeout=2)
        if free:
            lock.release()
        try:
            asyncio.get_running_loop()
            on_loop = True
        except RuntimeError:
            on_loop = False
        seen.append((free, on_loop))
        return original(trades, trace)

    monkeypatch.setattr(research_resampling, "inputs_sha256", watched)
    app, auth, job_id = _completed(tmp_path, app)
    assert _read(app, auth, job_id)[0] == 200
    # Once when the job completes and once for the study request.
    assert seen == [(True, False), (True, False)]


def test_a_restored_home_backup_keeps_the_same_study(tmp_path):
    from krellbot.storage import home_backup

    home = tmp_path / "home"
    home.mkdir()
    app, auth, job_id = _completed(home)
    expected = _read(app, auth, job_id)
    assert expected[0] == 200
    archive = tmp_path / "home.tar.gz"
    home_backup.create(home, archive, now=1_700_000_000)
    restored = tmp_path / "restored"
    home_backup.restore(archive, restored)
    proof = f"research-statistics/{job_id}.sha256"
    assert (restored / proof).read_bytes() == (home / proof).read_bytes()
    assert _reopen(restored, job_id) == expected


def test_another_job_with_identical_inputs_cannot_supply_missing_evidence(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    app, auth, job_id = _completed(first)
    other_app, other_auth, other_id = _completed(second)
    _, report = _read(app, auth, job_id)
    _, other = _read(other_app, other_auth, other_id)
    assert report["receipt_canonical_sha256"] == other["receipt_canonical_sha256"]
    assert report["inputs_sha256"] == other["inputs_sha256"]
    proof = first / "research-statistics" / f"{job_id}.sha256"
    proof.write_bytes((second / "research-statistics" / f"{other_id}.sha256").read_bytes())
    assert _read(app, auth, job_id) == UNAVAILABLE


@pytest.mark.parametrize("trade_count", [None, 1, 513])
@pytest.mark.parametrize("size", [0, 512, 1025])
def test_ordered_study_digest_remains_byte_identical_across_large_windows(size, trade_count):
    from krellbot.application.research_resampling import inputs_sha256, resample

    row = {"warmup": True, "target": {"reason": "entry"}, "label": "Δ", "input": {"open": 2.3}}
    trades = (
        None if trade_count is None else [{"net_pnl": f"-{n}.000000001", "return_pct": "0"} for n in range(trade_count)]
    )
    trace = [{**row, "bar_ts": n} for n in range(size)]
    canonical = json.dumps([trades, trace], sort_keys=True, separators=(",", ":"), allow_nan=False)
    expected = hashlib.sha256(canonical.encode()).hexdigest()
    assert inputs_sha256(trades, trace) == expected
    if trade_count is None or trade_count < 2:
        # The study response carries the same digest. Longer trade lists only cost draws here.
        assert resample(trades, trace, 123)["inputs_sha256"] == expected
