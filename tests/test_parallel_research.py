"""Research jobs on a bounded pool of workers: the setting, admission, order, exclusive jobs and faults.

Events and barriers order the runner calls, so no test depends on timing.
"""

import json
import threading
from collections import Counter
from unittest.mock import Mock

import pytest

from krellbot.api.jobs import JobManager
from tests.test_int05_job_holdout import _wait_terminal, _write_pack
from tests.test_ns06_api import TEST_PORT, asgi_call
from tests.test_ns06_jobs import (
    _auth_headers,
    _bootstrap_session,
    _build_app,
    _cancel_job,
    _submit_job,
)

CAPACITY = "/api/v1/research/capacity"
LOOPBACK_HOST = f"127.0.0.1:{TEST_PORT}"


def _capacity(app, credentials=(), *, origin=None, host=LOOPBACK_HOST):
    headers = [(name, value) for name, value in _auth_headers(*credentials) if name != "Origin"] if credentials else []
    if origin is not None:
        headers.append(("Origin", origin))
    headers.append(("Host", host))
    status, _, body, _ = asgi_call(app, method="GET", path=CAPACITY, headers=headers)
    return status, json.loads(body)


def _idle(workers):
    return {
        "schema_version": "1",
        "workers": workers,
        "queue_limit": workers * 4,
        "running": 0,
        "queued": 0,
        "exclusive": False,
    }


def _stop(manager):
    manager._stop.set()
    manager._wake.set()
    for worker in manager._workers:
        worker.join(timeout=5)


@pytest.mark.parametrize(
    "value,workers",
    [
        (None, 1),
        ("1", 1),
        ("2", 2),
        ("3", 3),
        ("4", 4),
        ("", 1),
        ("0", 1),
        ("5", 1),
        ("8", 1),
        ("-1", 1),
        ("3.0", 1),
        ("02", 1),
        (" 2", 1),
        ("2 ", 1),
        ("two", 1),
    ],
)
def test_worker_setting_accepts_only_one_to_four(tmp_path, monkeypatch, value, workers):
    if value is None:
        monkeypatch.delenv("KRELLBOT_RESEARCH_WORKERS", raising=False)
    else:
        monkeypatch.setenv("KRELLBOT_RESEARCH_WORKERS", value)
    app = _build_app(tmp_path)
    assert _capacity(app) == (403, {"detail": "session required"})
    assert _capacity(app, _bootstrap_session(app)) == (200, _idle(workers))


def test_capacity_read_keeps_the_loopback_gates_and_changes_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("KRELLBOT_RESEARCH_WORKERS", "2")
    app = _build_app(tmp_path)
    auth = _bootstrap_session(app)
    assert _capacity(app, auth, origin="https://example.com") == (403, {"detail": "origin not loopback"})
    assert _capacity(app, auth, host="example.com") == (403, {"detail": "loopback only"})
    # A same-origin read carries no Origin; a loopback Origin passes too.
    assert _capacity(app, auth) == (200, _idle(2))
    assert _capacity(app, auth, origin=f"http://{LOOPBACK_HOST}") == (200, _idle(2))
    assert app.state.krellbot.jobs.list_jobs() == []
    assert app.state.krellbot.jobs._workers == []
    assert not (tmp_path / "research-jobs").exists()


def test_a_read_only_tailnet_session_reads_capacity_and_cannot_change_it(tmp_path, monkeypatch):
    from tests.test_tailnet_session_read_only_scope import _code, _serve, _tailnet_session

    monkeypatch.setenv("KRELLBOT_RESEARCH_WORKERS", "3")
    with _serve(tmp_path, tmp_path / "home", tailnet=True) as server:
        remote = _tailnet_session(server)
        status, _, body = remote.get(CAPACITY)
        assert (status, json.loads(body)) == (200, _idle(3))
        status, _, body = remote.send("POST", CAPACITY)
        assert (status, _code(body)) == (403, "remote_read_only")
        status, _, body = remote.send("POST", "/api/v1/research/jobs", {"correlation_id": "remote"})
        assert (status, _code(body)) == (403, "remote_read_only")
    assert not (tmp_path / "home" / "research-jobs").exists()


@pytest.fixture
def pool(tmp_path, monkeypatch):
    monkeypatch.setenv("KRELLBOT_RESEARCH_WORKERS", "2")
    started = [threading.Event() for _ in range(12)]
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
    manager = app.state.krellbot.jobs
    crashed = []
    end_crashed = manager._end_crashed

    def record_crash(job_id):
        crashed.append(job_id)
        end_crashed(job_id)

    manager._end_crashed = record_crash
    try:
        yield app, auth, started, release, calls
    finally:
        for event in release:
            event.set()
        _stop(manager)
    # Every job here ends through the runner's own outcome, never a worker fault.
    assert crashed == []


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


EXCLUSIVE = [
    ("research.backtest", {"holdout_from_ms": 1, "holdout_to_ms": 2}),
    ("research.backtest", {"holdout_to_ms": 2}),
    ("research.backtest", {"confirmation": True}),
    ("research.backtest", {"pin_id": "window"}),
    ("research.batch", {}),
    ("research.sweep", {}),
    ("research.walk_forward", {}),
    ("research.portfolio", {}),
    ("data.fetch_history", {}),
]


@pytest.mark.parametrize("kind,writer", EXCLUSIVE)
def test_an_exclusive_job_waits_for_an_empty_pool_and_holds_back_later_jobs(pool, kind, writer):
    app, auth, started, release, calls = pool
    manager = app.state.krellbot.jobs
    plan = [("research.backtest", {}), (kind, writer), ("research.backtest", {}), ("research.backtest", {})]
    for i, (job_kind, request) in enumerate(plan):
        job = manager.submit(kind=job_kind, correlation_id=str(i), request=request)
        # Later plain jobs queue behind the exclusive one although a worker is free.
        assert job.state == ("running" if i == 0 else "queued")
    assert started[0].wait(3)
    assert manager._pick_or_claim() is None
    assert _capacity(app, auth)[1] == {**_idle(2), "running": 1, "queued": 3}
    release[0].set()
    assert started[1].wait(3)
    # The exclusive job runs alone; no stream of plain jobs gets past it.
    assert manager._pick_or_claim() is None
    assert _capacity(app, auth)[1] == {**_idle(2), "running": 1, "queued": 2, "exclusive": True}
    assert calls == [0, 1]
    release[1].set()
    assert started[2].wait(3) and started[3].wait(3)
    assert _capacity(app, auth)[1] == {**_idle(2), "running": 2}


def test_cancelling_a_waiting_exclusive_job_lets_later_jobs_start(pool):
    app, auth, started, release, calls = pool
    manager = app.state.krellbot.jobs
    manager.submit(kind="research.backtest", correlation_id="0")
    writer = manager.submit(kind="research.backtest", correlation_id="1", request={"pin_id": "window"})
    manager.submit(kind="research.backtest", correlation_id="2")
    assert started[0].wait(3)
    assert _cancel_job(app, *auth, writer.id)[1]["state"] == "cancelled"
    # Job 0 still runs; the plain job behind the cancelled one joins it.
    assert started[2].wait(3)
    assert not release[0].is_set()
    assert calls == [0, 2]
    assert _capacity(app, auth)[1] == {**_idle(2), "running": 2}
    release[0].set()
    release[2].set()
    assert manager.get(writer.id).state == "cancelled"
    assert not started[1].is_set()


def test_stopping_lets_running_jobs_finish_and_starts_no_waiting_job(pool):
    app, _auth, started, release, calls = pool
    manager = app.state.krellbot.jobs
    jobs = [manager.submit(kind="research.backtest", correlation_id=str(i)) for i in range(3)]
    assert started[0].wait(3) and started[1].wait(3)
    manager._stop.set()
    manager._wake.set()
    release[0].set()
    release[1].set()
    for worker in manager._workers:
        worker.join(timeout=5)
        assert not worker.is_alive()
    assert [manager.get(job.id).state for job in jobs] == ["succeeded", "succeeded", "queued"]
    assert sorted(calls) == [0, 1]


def test_restart_reads_every_running_and_waiting_job_as_interrupted_and_runs_none(pool, tmp_path):
    app, _auth, started, _release, _calls = pool
    manager = app.state.krellbot.jobs
    jobs = [manager.submit(kind="research.backtest", correlation_id=str(i)) for i in range(3)]
    assert started[0].wait(3) and started[1].wait(3)
    replay = Mock()
    restored = JobManager(home=tmp_path, runner=replay)
    assert [restored.get(job.id).state for job in jobs] == ["interrupted"] * 3
    assert restored.capacity() == _idle(2)
    assert restored._workers == []
    replay.assert_not_called()


@pytest.mark.parametrize("workers", ["1", "2"])
@pytest.mark.parametrize("fault", ["claim write", "final write", "side-car"])
def test_a_job_whose_bookkeeping_raises_frees_its_worker_for_the_next_job(tmp_path, monkeypatch, workers, fault):
    monkeypatch.setenv("KRELLBOT_RESEARCH_WORKERS", workers)
    release = threading.Event()

    def run(request):
        if request["correlation_id"] == "first":
            assert release.wait(10)
        outcome = {"ok": True, "result_ref": request["correlation_id"]}
        if fault == "side-car" and request["correlation_id"] == "broken":
            # Fills that cannot be written as JSON raise inside the worker, after the runner returned.
            outcome["fills"] = {"0": object()}
        return outcome

    manager = JobManager(home=tmp_path, runner=run)
    write = manager._persist_job
    failing_state = {"claim write": "running", "final write": "succeeded"}.get(fault)

    def persist(internal):
        if internal.correlation_id == "broken" and internal.job.state == failing_state:
            raise OSError("disk full")
        write(internal)

    manager._persist_job = persist
    pinned = {"pin_id": "window"}
    try:
        # The exclusive first job makes the broken one wait, so a worker claims it from the queue.
        manager.submit(kind="research.backtest", correlation_id="first", request=pinned)
        broken = manager.submit(kind="research.backtest", correlation_id="broken")
        after = manager.submit(kind="research.backtest", correlation_id="after", request=pinned)
        assert broken.state == "queued"
        release.set()
        # The exclusive job behind it needs the whole pool: it runs only if the broken job let its worker go.
        assert _wait_terminal(manager, after.id, timeout=10)["state"] == "succeeded"
        ended = manager.get(broken.id)
        if fault == "side-car":
            assert (ended.state, ended.error) == ("failed", {"code": "job_failed", "message": "job failed"})
            assert ended.result_ref is None and manager.result_for(broken.id) is None
        else:
            assert ended.state == "succeeded"
        assert manager.capacity() == _idle(int(workers))
        assert all(worker.is_alive() for worker in manager._workers)
    finally:
        release.set()
        _stop(manager)


def test_overlapping_backtests_store_the_same_bytes_as_one_worker(tmp_path, monkeypatch):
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
        if workers == 2:
            # Neither run leaves its data phase until both reach it, so the two runs overlap.
            overlap = threading.Barrier(2, timeout=30)
            report = manager._report_progress
            waited = set()

            def report_together(job_id, done, total, unit, report=report, overlap=overlap, waited=waited):
                if done == 1 and job_id not in waited:
                    waited.add(job_id)
                    overlap.wait()
                return report(job_id, done, total, unit)

            manager._report_progress = report_together
        try:
            jobs = [
                manager.submit(kind="research.backtest", correlation_id=str(i), request=request) for i in range(workers)
            ]
            assert [job.state for job in jobs] == ["running"] * workers
            for job in jobs:
                assert _wait_terminal(manager, job.id, timeout=60)["state"] == "succeeded"
                analytics = manager.analytics_for(job.id)
                assert analytics.pop("job_id") == job.id
                stored = [
                    manager.result_for(job.id),
                    manager.fills_for(job.id),
                    manager.costs_for(job.id),
                    analytics,
                    manager.run_for(job.id),
                    manager.fill_models_for(job.id),
                    manager.get(job.id).progress,
                ]
                assert all(part is not None for part in stored)
                assert any(manager.fills_for(job.id).values())
                observations.append(json.dumps(stored).encode("utf-8"))
        finally:
            _stop(manager)
    assert len(observations) == 3
    assert observations[0] == observations[1] == observations[2]
