"""Exercise the authenticated study route with real successful local backtests."""

import hashlib
import json

import pytest

from tests.test_int05_job_holdout import _wait_terminal, _write_pack
from tests.test_ns06_api import TEST_PORT, asgi_call
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session, _build_app, _submit_job

UNAVAILABLE = (404, {"code": "statistics_unavailable"})


def _completed(home):
    csv = home / "prices.csv"
    csv.write_text(
        "ts_ms,open,high,low,close,volume\n"
        + "".join(
            f"{i * 3600000},{p},{p + 1},{p - 1},{p + (i % 2)},100\n"
            for i, p in enumerate([10, 8, 11, 13, 10, 9, 11, 12] * 9)
        )
    )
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


@pytest.mark.parametrize("size", [0, 512, 1025])
def test_ordered_study_digest_remains_byte_identical_across_large_windows(size):
    from krellbot.application.research_resampling import resample

    row = {"warmup": True, "target": {"reason": "entry"}, "label": "Δ", "input": {"open": 2.3}}
    trades = [{"net_pnl": "0", "return_pct": "0"}]
    trace = [{**row, "bar_ts": n} for n in range(size)]
    canonical = json.dumps([trades, trace], sort_keys=True, separators=(",", ":"), allow_nan=False)
    assert resample(trades, trace, 123)["inputs_sha256"] == hashlib.sha256(canonical.encode()).hexdigest()
