"""Research jobs run only kinds that have a handler.

``POST /api/v1/research/jobs`` accepts ``research.backtest`` (also when the
request names no kind), ``research.batch``, ``research.sweep``, ``research.walk_forward`` and ``research.portfolio``. Any other kind is refused
with 400 ``unsupported_kind`` in the house error shape, in fixed words,
before a job exists: no job, no job file, no event, no queue slot.
``export.reproducibility`` stays declared and is refused until it has a
handler. The default runner dispatches on kind, so a job of another kind
that reaches it never runs a backtest.

Every runner below is a synthetic stand-in; nothing here is market data.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

from krellbot.api import jobs as jobs_module
from krellbot.api.jobs import (
    JOB_KIND_EXPORT_REPRODUCIBILITY,
    JOB_KIND_RESEARCH_BACKTEST,
    JOB_KIND_RESEARCH_BATCH,
    MAX_QUEUED_JOBS,
    SUPPORTED_JOB_KINDS,
    UNSUPPORTED_KIND_MESSAGE,
    JobManager,
)
from krellbot.application.research import ResearchService
from tests.test_ns06_api import TEST_PORT, asgi_call
from tests.test_ns06_jobs import _bootstrap_session, _build_app, _get_job, _submit_job

UNSUPPORTED = {
    "schema_version": "1",
    "code": "unsupported_kind",
    "message": UNSUPPORTED_KIND_MESSAGE,
}

REFUSED_KINDS = [
    JOB_KIND_EXPORT_REPRODUCIBILITY,
    "research.not_a_kind",
    "Research.Backtest",
    "research.backtest ",
    "",
    "<script>alert(1)</script>",
    "../research-jobs/escape",
]

A_BATCH_MEMBER = {
    "dataset_csv": "fixtures/never-read.csv",
    "from_ms": 0,
    "to_ms": 3_600_000,
    "venue": "kraken",
    "pair": "SUIUSD",
    "timeframe": "1h",
}


def _read_headers(csrf: str, session: str) -> list[tuple[str, str]]:
    return [
        ("Host", f"127.0.0.1:{TEST_PORT}"),
        ("Origin", f"http://127.0.0.1:{TEST_PORT}"),
        ("X-Krellbot-CSRF", csrf),
        ("Cookie", f"krellbot_session={session}"),
    ]


def _list_jobs(app, csrf: str, session: str) -> list[dict]:
    import json

    status, _hdrs, body, _cookies = asgi_call(
        app, method="GET", path="/api/v1/jobs", headers=_read_headers(csrf, session)
    )
    assert status == 200, body
    return json.loads(body)["jobs"]


def _wait_terminal(app, csrf: str, session: str, job_id: str) -> dict:
    deadline = time.monotonic() + 10
    snap: dict | None = None
    while time.monotonic() < deadline:
        _status, snap = _get_job(app, csrf, session, job_id)
        if snap["state"] in {"succeeded", "failed", "cancelled", "interrupted"}:
            return snap
        time.sleep(0.01)
    raise AssertionError(f"job {job_id} never finished: {snap}")


def _never_runs(_request: dict) -> dict:
    raise AssertionError("a refused kind must never reach a runner")


# ---------------------------------------------------------------------------
# 1. The API refuses a kind with no handler before a job exists
# ---------------------------------------------------------------------------


def test_only_the_kinds_with_a_handler_are_supported() -> None:
    assert SUPPORTED_JOB_KINDS == {
        "research.backtest",
        "research.batch",
        "research.sweep",
        "research.walk_forward",
        "research.portfolio",
    }
    # Declared, and still refused until it has a handler.
    assert JOB_KIND_EXPORT_REPRODUCIBILITY == "export.reproducibility"
    assert JOB_KIND_EXPORT_REPRODUCIBILITY not in SUPPORTED_JOB_KINDS


@pytest.mark.parametrize("kind", REFUSED_KINDS)
def test_a_kind_without_a_handler_is_refused_with_400_before_any_job_exists(home: Path, kind: str) -> None:
    app = _build_app(home, runner=_never_runs)
    csrf, session = _bootstrap_session(app)
    events_before = app.state.krellbot.jobs.event_buffer().replay(None)

    status, body = _submit_job(app, csrf, session, {"kind": kind, "correlation_id": "refused-kind"})

    assert status == 400, body
    # Fixed words for every kind: the refused kind is never echoed back.
    assert body == UNSUPPORTED
    assert "<script>" not in str(body) and "escape" not in str(body)
    assert _list_jobs(app, csrf, session) == []
    assert not (home / "research-jobs").exists() or list((home / "research-jobs").iterdir()) == []
    assert not (home / "research-batches").exists()
    assert app.state.krellbot.jobs.event_buffer().replay(None) == events_before


def test_export_reproducibility_is_refused_even_with_a_full_research_request(home: Path) -> None:
    app = _build_app(home, runner=_never_runs)
    csrf, session = _bootstrap_session(app)
    payload = {
        "kind": JOB_KIND_EXPORT_REPRODUCIBILITY,
        "correlation_id": "export",
        "pack_path": str(home / "pack.json"),
        "dataset_csv": str(home / "candles.csv"),
        "venue": "kraken",
        "fee_bps": 10,
    }
    status, body = _submit_job(app, csrf, session, payload)
    assert (status, body) == (400, UNSUPPORTED)
    # The refusal names no path the request sent.
    assert str(home) not in str(body)
    assert _list_jobs(app, csrf, session) == []


@pytest.mark.parametrize("kind", [None, JOB_KIND_RESEARCH_BACKTEST, JOB_KIND_RESEARCH_BATCH])
def test_the_supported_kinds_and_a_request_that_names_none_are_accepted(home: Path, kind: str | None) -> None:
    seen: list[str] = []

    def runner(request: dict) -> dict:
        seen.append(request["kind"])
        return {"ok": True, "result_ref": "synthetic"}

    app = _build_app(home, runner=runner)
    csrf, session = _bootstrap_session(app)
    payload: dict = {"correlation_id": "accepted"}
    if kind is not None:
        payload["kind"] = kind
    if kind == JOB_KIND_RESEARCH_BATCH:
        payload["pack_path"] = "fixtures/never-read.json"
        payload["members"] = [A_BATCH_MEMBER]

    status, job = _submit_job(app, csrf, session, payload)

    assert status == 200, job
    expected = kind or JOB_KIND_RESEARCH_BACKTEST
    assert job["kind"] == expected
    assert _wait_terminal(app, csrf, session, job["id"])["state"] == "succeeded"
    assert seen == [expected]


@pytest.mark.parametrize("kind", [123, None, ["research.backtest"], {"k": "v"}, True])
def test_a_kind_that_is_not_text_keeps_its_invalid_body_refusal(home: Path, kind) -> None:
    app = _build_app(home, runner=_never_runs)
    csrf, session = _bootstrap_session(app)
    status, body = _submit_job(app, csrf, session, {"kind": kind, "correlation_id": "not-text"})
    # A null kind is not text either: never the backtest default.
    assert (status, body) == (400, {"detail": "invalid body"})
    assert _list_jobs(app, csrf, session) == []


def test_a_refused_kind_takes_no_queue_slot_and_the_queue_limits_hold(home: Path) -> None:
    release = threading.Event()
    started = threading.Event()

    def runner(_request: dict) -> dict:
        started.set()
        release.wait(10)
        return {"ok": True, "result_ref": "synthetic"}

    app = _build_app(home, runner=runner)
    csrf, session = _bootstrap_session(app)
    try:
        status, first = _submit_job(app, csrf, session, {"correlation_id": "running"})
        assert status == 200 and started.wait(5), first
        for n in range(MAX_QUEUED_JOBS - 1):
            status, queued = _submit_job(app, csrf, session, {"correlation_id": f"queued-{n}"})
            assert status == 200 and queued["state"] == "queued", queued
        # A refused kind is a 400, not a queue slot: the last slot is still free.
        status, body = _submit_job(app, csrf, session, {"kind": JOB_KIND_EXPORT_REPRODUCIBILITY})
        assert (status, body) == (400, UNSUPPORTED)
        status, last = _submit_job(app, csrf, session, {"correlation_id": "last-slot"})
        assert status == 200 and last["state"] == "queued", last
        status, full = _submit_job(app, csrf, session, {"correlation_id": "one-too-many"})
        assert status == 429 and full["code"] == "queue_full", full
        # A full queue still answers a refused kind with its own 400.
        status, body = _submit_job(app, csrf, session, {"kind": "research.not_a_kind"})
        assert (status, body) == (400, UNSUPPORTED)
        assert len(_list_jobs(app, csrf, session)) == 1 + MAX_QUEUED_JOBS
    finally:
        release.set()


# ---------------------------------------------------------------------------
# 2. The default runner dispatches on kind
# ---------------------------------------------------------------------------


def test_the_default_runner_refuses_a_kind_it_has_no_handler_for_without_running_a_backtest(
    home: Path, monkeypatch
) -> None:
    def no_research(*_args, **_kwargs):
        raise AssertionError("an unsupported kind must never run a backtest")

    monkeypatch.setattr(ResearchService, "run", no_research)
    monkeypatch.setattr(ResearchService, "run_with_cost_reruns", no_research)
    manager = JobManager(home=home)
    request = {"pack_path": str(home / "pack.json"), "dataset_csv": str(home / "candles.csv"), "venue": "kraken"}

    for kind in (JOB_KIND_EXPORT_REPRODUCIBILITY, "research.not_a_kind"):
        outcome = manager._default_runner({**request, "kind": kind})
        assert outcome["ok"] is False, outcome
        assert outcome["code"] == "unsupported_kind"
        assert outcome["message"] == UNSUPPORTED_KIND_MESSAGE
        assert outcome["run_identity"] == {}


def test_a_job_of_an_unsupported_kind_that_reaches_the_worker_fails_closed(home: Path, monkeypatch) -> None:
    """``JobManager.submit`` itself takes any kind; the default runner still never runs it."""

    def no_research(*_args, **_kwargs):
        raise AssertionError("an unsupported kind must never run a backtest")

    monkeypatch.setattr(ResearchService, "run_with_cost_reruns", no_research)
    manager = JobManager(home=home)
    try:
        job = manager.submit(kind=JOB_KIND_EXPORT_REPRODUCIBILITY, correlation_id="direct", request={})
        deadline = time.monotonic() + 5
        while manager.get(job.id).state not in jobs_module.JOB_STATES_TERMINAL:
            assert time.monotonic() < deadline
            time.sleep(0.01)
        snap = manager.get(job.id)
        assert snap.state == "failed"
        assert snap.error == {"code": "unsupported_kind", "message": UNSUPPORTED_KIND_MESSAGE}
        assert manager.result_for(job.id) is None
        assert not (home / "research-batches").exists()
    finally:
        manager._stop.set()
        manager._wake.set()
        if manager._worker is not None:
            manager._worker.join(timeout=3)


def test_a_request_that_names_no_kind_still_runs_as_a_backtest_in_the_default_runner(home: Path, monkeypatch) -> None:
    calls: list[object] = []

    def counting(self, request):
        calls.append(request)
        return ResearchService.run(self, request)

    monkeypatch.setattr(ResearchService, "run_with_cost_reruns", counting)
    manager = JobManager(home=home)
    outcome = manager._default_runner({"pack_path": str(home / "missing.json"), "venue": "kraken"})
    # The backtest path ran (and refused the missing dataset itself).
    assert len(calls) == 1
    assert outcome["ok"] is False and outcome["code"] == "no_dataset_and_no_fetch", outcome
