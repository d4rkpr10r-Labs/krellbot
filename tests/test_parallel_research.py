"""X-07. Exercise overlapping runner calls with barriers, without timing assumptions."""

import threading
from collections import Counter

import pytest

from tests.test_ns06_api import TEST_PORT, asgi_call
from tests.test_ns06_jobs import (
    _auth_headers,
    _bootstrap_session,
    _build_app,
    _cancel_job,
    _submit_job,
)


def _capacity(app, credentials=()):
    import json

    headers = _auth_headers(*credentials) if credentials else []
    headers.append(("Host", f"127.0.0.1:{TEST_PORT}"))
    status, _, body, _ = asgi_call(app, method="GET", path="/api/v1/research/capacity", headers=headers)
    return status, json.loads(body)


@pytest.mark.parametrize("value,limit", [("1", 1), ("2", 2), ("4", 4), ("0", 1), ("8", 1), ("3.0", 1)])
def test_opt_in_bounds(tmp_path, monkeypatch, value, limit):
    monkeypatch.setenv("KRELLBOT_RESEARCH_WORKERS", value)
    app = _build_app(tmp_path)
    assert _capacity(app)[0] == 403
    assert _capacity(app, _bootstrap_session(app)) == (
        200,
        {
            "schema_version": "1",
            "workers": limit,
            "queue_limit": limit * 4,
            "running": 0,
            "queued": 0,
            "exclusive": False,
        },
    )


@pytest.fixture
def pool(tmp_path, monkeypatch):
    monkeypatch.setenv("KRELLBOT_RESEARCH_WORKERS", "2")
    started = [threading.Event() for _ in range(10)]
    release = [threading.Event() for _ in started]
    calls = []

    def run(request):
        i = int(request["correlation_id"])
        calls.append(i)
        started[i].set()
        assert release[i].wait(10)
        return {"ok": True, "result_ref": str(i)}

    app = _build_app(tmp_path, runner=run)
    auth = _bootstrap_session(app)
    try:
        yield app, auth, started, release, calls
    finally:
        for event in release:
            event.set()
        manager = app.state.krellbot.jobs
        manager._stop.set()
        manager._wake.set()
        for worker in getattr(manager, "_workers", ()):
            worker.join(timeout=5)


def test_two_running_eight_waiting_fifo_cancellation_and_single_claim(pool):
    app, auth, started, release, calls = pool
    jobs = []
    for i in range(10):
        status, job = _submit_job(app, *auth, {"correlation_id": str(i)})
        assert status == 200
        assert job["state"] == ("running" if i < 2 else "queued")
        jobs.append(job)
    assert started[0].wait(3) and started[1].wait(3)
    assert _submit_job(app, *auth)[0] == 429
    assert _capacity(app, auth)[1]["queued"] == 8
    assert _cancel_job(app, *auth, jobs[3]["id"])[1]["state"] == "cancelled"
    for i in (1, 2, 4, 5, 6, 7, 8):
        release[i].set()
        assert started[4 if i == 2 else i + 1].wait(3)
    assert Counter(calls) == Counter(set(range(10)) - {3})
    assert calls[2:] == [2, 4, 5, 6, 7, 8, 9]
    assert _capacity(app, auth)[1]["running"] == 2
    assert _cancel_job(app, *auth, jobs[0]["id"])[0] == 200


@pytest.mark.parametrize(
    "writer", [{"holdout_from_ms": 1, "holdout_to_ms": 2}, {"confirmation": True}, {"pin_id": "window"}]
)
def test_holdout_or_pin_is_an_exclusive_fifo_barrier(pool, writer):
    app, auth, started, release, calls = pool
    manager = app.state.krellbot.jobs
    for i, request in enumerate([{}, writer, {}]):
        job = manager.submit(kind="research.backtest", correlation_id=str(i), request=request)
        assert job.state == ("running" if i == 0 else "queued")
    assert started[0].wait(3)
    release[0].set()
    assert started[1].wait(3)
    assert _capacity(app, auth)[1]["exclusive"] is True
    assert calls == [0, 1]
    release[1].set()
    assert started[2].wait(3)


def test_worker_count_preserves_full_receipt_trace_and_fills(tmp_path, monkeypatch):
    from krellbot.api.jobs import JobManager
    from tests.test_int05_job_holdout import _wait_terminal, _write_pack

    csv = tmp_path / "prices.csv"
    csv.write_text(
        "ts_ms,open,high,low,close,volume\n"
        + "".join(
            f"{i * 3600000},{p},{p + 1},{p - 1},{p},100\n" for i, p in enumerate([10, 9, 11, 13, 10, 9, 11, 12] * 3)
        )
    )
    request = {
        "pack_path": str(_write_pack(tmp_path)),
        "venue": "kraken",
        "pair": "SUIUSD",
        "timeframe": "1h",
        "dataset_csv": str(csv),
    }
    observations = []
    for workers in (1, 2):
        monkeypatch.setenv("KRELLBOT_RESEARCH_WORKERS", str(workers))
        manager = JobManager(home=tmp_path / str(workers))
        try:
            jobs = [
                manager.submit(kind="research.backtest", correlation_id=str(i), request=request) for i in range(workers)
            ]
            for job in jobs:
                assert _wait_terminal(manager, job.id)["state"] == "succeeded"
                result = manager.result_for(job.id)
                fills = manager.fills_for(job.id)
                assert result and fills and any(fills.values())
                observations.append((result, fills))
        finally:
            manager._stop.set()
            manager._wake.set()
            for worker in manager._workers:
                worker.join(timeout=5)
    assert observations[0] == observations[1] == observations[2]
