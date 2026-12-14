"""M35.2 and V-08. Per-bar evidence cannot change a receipt or cross a run boundary."""

import hashlib
from decimal import Decimal

from krellbot.backtest.engine import Backtester
from krellbot.backtest.metrics import buy_and_hold_curve
from tests.test_research_trace_fills import (
    ENTRY_CANDLE_STOP_BARS,
    _bootstrap_session,
    _build_app,
    _candles,
    _get,
    _pack,
    _read_headers,
    _submit_entry_candle_stop_job,
)


def test_timed_equity_matches_each_ledger_mark_and_benchmark_across_restart(home):
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job = _submit_entry_candle_stop_job(home, app, csrf, session)
    path = f"/api/v1/jobs/{job}/equity"
    jobs = app.state.krellbot.jobs
    before = jobs.result_for(job)
    assert set(before) == {"legacy_receipt", "trace"}
    run = jobs.run_for(job)["run"]
    assert _get(app, path, [("Host", _read_headers(session)[0][1])])[0] == 403
    status, headers, body = _get(app, path, _read_headers(session))
    assert status == 200 and headers["cache-control"] == "no-store"
    assert body["run_id"] == run["run_id"]
    assert body["receipt_canonical_sha256"] == run["receipt_canonical_sha256"]
    assert body["basis"] == "backtest"
    records = Backtester(
        _pack(),
        _candles(ENTRY_CANDLE_STOP_BARS),
        starting_cash=Decimal(10000),
        fee_bps=10,
        slippage_bps=20,
        slippage_mult=1.5,
    ).run()
    reference = buy_and_hold_curve(records, Decimal(10000), 10, 20, 1.5)
    assert [(t, Decimal(e), Decimal(b)) for t, e, b, _ in body["rows"]] == [
        (r.ts_ms, r.equity, b) for r, (_, b) in zip(records, reference, strict=True)
    ]
    assert Decimal(body["rows"][-1][3]) > 0
    assert body["months"][0]["partial"] is True
    assert jobs.result_for(job) == before
    restored = _build_app(home)
    _, other = _bootstrap_session(restored)
    assert _get(restored, path, _read_headers(other))[2] == body


def test_equity_absent_corrupt_or_wrong_receipt_is_unavailable(home):
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job = _submit_entry_candle_stop_job(home, app, csrf, session)
    jobs = app.state.krellbot.jobs
    path = f"/api/v1/jobs/{job}/equity"
    data = jobs.equity_for(job)
    run = jobs._jobs[job].run
    sidecar = (
        home
        / "research-equity-v1"
        / run["run_id"]
        / hashlib.sha256(job.encode()).hexdigest()
        / (run["receipt_canonical_sha256"] + ".json")
    )
    assert data and sidecar.is_file()
    run["receipt_canonical_sha256"] = "0" * 64
    assert jobs.equity_for(job) is None
    run["receipt_canonical_sha256"] = data["receipt_canonical_sha256"]
    sidecar.write_bytes(sidecar.read_bytes().replace(b"10000", b"11000"))
    assert _get(app, path, _read_headers(session))[0] == 404
    sidecar.unlink()
    assert jobs.equity_for(job) is None


def test_utc_months_and_gaps_are_explicit():
    from krellbot.application.timed_equity import summarize

    first = 1_706_742_000_000  # 2024-01-31 23:00 UTC
    rows = [[first + n * 3_600_000, e, "100"] for n, e in ((0, "100"), (1, "120"), (2, "90"))]
    report = summarize(rows, "1h")
    assert Decimal(report["rows"][-1][-1]) == Decimal(25)
    assert [month["month"] for month in report["months"]] == ["2024-01", "2024-02"]
    assert Decimal(report["months"][-1]["return_pct"]) == Decimal(-10)
    missing = summarize(rows[::2], "1h")
    assert missing["months"][-1]["return_pct"] is None and missing["months"][-1]["gap"]


def test_full_resolution_series_never_changes_the_compact_receipt(home):
    from krellbot.application.research import ResearchRequest, ResearchService
    from tests.test_research_trace_fills import _write_inputs

    bars = [(i * 3_600_000, *ENTRY_CANDLE_STOP_BARS[i % 4][1:]) for i in range(132)]
    pack_path, data = _write_inputs(home, bars)
    request = ResearchRequest(pack_path=pack_path, dataset_csv=data, venue="kraken", pair="SUIUSD")
    service = ResearchService(home=home)
    control = service.run(request, with_analytics=False)
    result = service.run(request, with_analytics=True)
    assert control.ok and result.ok and control.timed_equity is None
    assert result.legacy_receipt == control.legacy_receipt
    assert len(result.legacy_receipt["equity_curve"]) == 64
    assert result.detail == control.detail
    assert [r[0] for r in result.timed_equity] == [b[0] for b in bars]


def test_equity_write_failure_leaves_the_job_available(home):
    (home / "research-equity-v1").write_text("unavailable")
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job = _submit_entry_candle_stop_job(home, app, csrf, session)
    jobs = app.state.krellbot.jobs
    assert jobs.equity_for(job) is None
    assert jobs.result_for(job)["legacy_receipt"]


def test_identical_receipts_still_keep_their_own_cash_marks(home):
    from tests.test_research_trace_fills import _submit_job, _wait_terminal, _write_inputs

    candles = [(i * 3600000, "100", "100", "100", "100") for i in range(24)]
    pack, csv = _write_inputs(home, candles)
    app = _build_app(home)
    auth = _bootstrap_session(app)
    jobs = app.state.krellbot.jobs

    def submit(cash):
        status, body = _submit_job(
            app,
            *auth,
            {
                "pack_path": str(pack),
                "dataset_csv": str(csv),
                "venue": "kraken",
                "pair": "SUIUSD",
                "fee_bps": 0,
                "slippage_bps": 0,
                "starting_cash": cash,
            },
        )
        assert status == 200
        assert _wait_terminal(app, *auth, body["id"])["state"] == "succeeded"
        return body["id"]

    left, right = submit(10000), submit(50000)
    assert jobs.run_for(left)["run"]["run_id"] == jobs.run_for(right)["run"]["run_id"]
    assert jobs.result_for(left) == jobs.result_for(right)
    for service in (jobs, _build_app(home).state.krellbot.jobs):
        assert Decimal(service.equity_for(left)["rows"][0][1]) == 10000
        assert Decimal(service.equity_for(right)["rows"][0][1]) == 50000
