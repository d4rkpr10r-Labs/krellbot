"""Seeded X-06 projections over a real local receipt and its trade sidecar."""

import json

from tests.test_int05_job_holdout import _wait_terminal, _write_pack
from tests.test_ns06_api import TEST_PORT, asgi_call
from tests.test_ns06_jobs import _auth_headers, _bootstrap_session, _build_app, _submit_job


def test_study_bound_to_a_succeeded_local_receipt_and_seed(tmp_path):
    csv = tmp_path / "prices.csv"
    csv.write_text(
        "ts_ms,open,high,low,close,volume\n"
        + "".join(
            f"{i * 3600000},{p},{p + 1},{p - 1},{p + (i % 2)},{100}\n"
            for i, p in enumerate([10, 8, 11, 13, 10, 9, 11, 12] * 9)
        )
    )
    app = _build_app(tmp_path)
    auth = _bootstrap_session(app)
    manager = app.state.krellbot.jobs
    _, job = _submit_job(
        app,
        *auth,
        {
            "pack_path": str(_write_pack(tmp_path)),
            "venue": "kraken",
            "pair": "SUIUSD",
            "timeframe": "1h",
            "dataset_csv": str(csv),
        },
    )
    job_id = job["id"]
    assert _wait_terminal(manager, job_id)["state"] == "succeeded"
    receipt = manager.result_for(job_id)

    def get(seed, authenticated=True):
        headers = [("Host", f"127.0.0.1:{TEST_PORT}")]
        if authenticated:
            headers.extend(_auth_headers(*auth))
        status, _, body, _ = asgi_call(
            app, method="GET", path=f"/api/v1/jobs/{job_id}/statistics/{seed}", headers=headers
        )
        return status, json.loads(body)

    assert get("123", False)[0] == 403
    assert get("-1")[0] == 400
    assert get("4294967296")[0] == 400
    first = get("123")
    assert first[0] == 200
    assert first == get("123")
    report = first[1]
    assert report["receipt_canonical_sha256"] == manager.run_for(job_id)["run"]["receipt_canonical_sha256"]
    assert report["seed"] == 123 and report["draws"] == 1024
    assert report["trade_count"] >= 2
    assert report["entry_rule"]["events"] > 0
    assert report["monte_carlo"] and report["bootstrap"]
    assert get("124")[1]["seed"] == 124
    assert manager.result_for(job_id) == receipt
    path = manager._analytics_path(job_id)
    analytics = json.loads(path.read_text())
    analytics["receipt_canonical_sha256"] = "f" * 64
    path.write_text(json.dumps(analytics))
    assert get("123")[0] == 404


def test_constant_returns_and_perfect_circular_alignment():
    from krellbot.application.research_resampling import resample

    trades = [{"net_pnl": "-1", "return_pct": "-2"}] * 6
    trace = [
        {
            "warmup": False,
            "target": {"reason": "entry" if i < 3 else "flat"},
            "input": {"open": 10, "close": 11 if 1 <= i <= 3 else 9},
        }
        for i in range(7)
    ]
    report = resample(trades, trace, 7)
    assert report["bootstrap"] == {"lower_pct": "-2", "upper_pct": "-2"}
    assert report["monte_carlo"] == {"observed_loss": "6", "p95_loss": "6"}
    rule = report["entry_rule"]
    assert rule["events"] == 3 and rule["observations"] == 6
    assert rule["hits"] == 3 and rule["extreme"] == 1 and rule["shifts"] == 6
    empty = resample([], trace[:1], 7)
    assert empty["entry_rule"] is empty["bootstrap"] is empty["monte_carlo"] is None


def test_seeded_draws_above_exhaustive_limit_and_fixed_decimal_precision():
    from decimal import localcontext

    from krellbot.application.research_resampling import resample

    trades = [{"net_pnl": str(i), "return_pct": str(i)} for i in range(-6, 7)]
    trace = [
        {
            "warmup": False,
            "target": {"reason": "entry" if i % 7 == 0 else "flat"},
            "input": {"open": 3, "close": 1 + i % 5},
        }
        for i in range(2000)
    ]
    with localcontext() as ctx:
        ctx.prec = 3
        report = resample(trades, trace, 123)
    assert report == resample(trades, trace, 123)
    assert report["bootstrap"] == {"lower_pct": "-2.076923076923076923076923077", "upper_pct": "2"}
    assert report["monte_carlo"] == {"observed_loss": "21", "p95_loss": "18"}
    assert report["entry_rule"]["extreme"] == 969
    assert report["entry_rule"]["shifts"] == 1024
    assert report["bootstrap"] != resample(trades, trace, 124)["bootstrap"]
