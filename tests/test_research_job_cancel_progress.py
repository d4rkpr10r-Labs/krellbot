"""Research jobs stop cooperatively when cancelled and report honest progress.

The default runner gets the job's cancel flag and a progress reporter
(``JobControl``); a runner a test injects is still called with the request
alone. The runner checks the flag between phases: once it has resolved its
inputs, and at each phase boundary the research service reaches (data
resolved, backtest run, receipt built, each cost rerun). A phase in flight
always finishes: a ``Backtester.run()`` is never interrupted.

Progress lives in the existing JobV1 ``progress`` key as
``{"done", "total", "unit"}``. It never runs backward, never changes its
unit or total, never advances once a cancel is requested, and reaches
``done == total`` only when the result is stored.

A cancelled job stores no result, no fills or costs side-car and no window
pin. Its run record names what the run resolved before it stopped, and its
job file still loads on restart.

Every candle below is synthetic local data, never market data, and every
number is a backtest fixture, never market performance.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import replace
from pathlib import Path

import pytest

from krellbot.api import jobs as jobs_module
from krellbot.api.jobs import (
    JOB_KIND_RESEARCH_BACKTEST,
    JobCancelled,
    JobControl,
    JobManager,
    compute_run_id,
    receipt_canonical_sha256,
)
from krellbot.application import research as research_module
from krellbot.application.research import RUN_PHASES, ResearchService
from krellbot.backtest import receipt as receipt_module
from krellbot.backtest.engine import Backtester
from krellbot.research.window_pins import window_pins_path
from tests.test_ns06_jobs import _bootstrap_session, _build_app, _cancel_job, _get_job, _submit_job
from tests.test_research_coverage_manifest import (
    PINNED_ENGINE_VERSION,
    PINNED_RECEIPT_DIGESTS,
    _determinism_cases,
    _determinism_inputs,
)
from tests.test_research_run_identity import (
    RUN_INPUT_KEYS,
    _get,
    _job_file,
    _pack,
    _read_headers,
    _request,
    _wait_state,
    _wait_terminal,
    _write_csv,
    _write_pack,
)

JOBV1_KEYS = {
    "schema_version",
    "id",
    "kind",
    "state",
    "created_at",
    "started_at",
    "finished_at",
    "progress",
    "result_ref",
    "error",
    "correlation_id",
}
PIN = "cancel-progress-window"


def _phase(done: int) -> dict:
    """A research.backtest job's progress after ``done`` of its six phases."""

    return {"done": done, "total": 6, "unit": "phase"}


# ---------------------------------------------------------------------------
# Instruments
# ---------------------------------------------------------------------------


class _EngineGate:
    """Count backtest engine runs, and hold the ``hold_at``-th one until released.

    A held run waits before the engine starts, then runs to its end: the
    cancel arrives while that backtest is in flight.
    """

    def __init__(self, monkeypatch, *, hold_at: int | None = None) -> None:
        self.started = 0
        self.finished = 0
        self.entered = threading.Event()
        self.release = threading.Event()
        gate = self

        class _Held(Backtester):
            def run(self):
                gate.started += 1
                if gate.started == hold_at:
                    gate.entered.set()
                    assert gate.release.wait(10), "test never released the held backtest"
                records = super().run()
                gate.finished += 1
                return records

        monkeypatch.setattr(research_module, "Backtester", _Held)


def _count_receipts(monkeypatch) -> list[int]:
    calls: list[int] = []
    real = research_module.build_receipt

    def counting(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(research_module, "build_receipt", counting)
    return calls


def _record_job_writes(monkeypatch) -> list[tuple[str, str, dict | None, bool]]:
    """Every job file the manager writes: ``(id, state, progress, result stored)``."""

    writes: list[tuple[str, str, dict | None, bool]] = []
    real = jobs_module.atomic_write

    def spy(path, data, *args, **kwargs):
        if Path(path).parent.name == "research-jobs":
            payload = json.loads(data)
            job = payload["job"]
            writes.append((job["id"], job["state"], job["progress"], payload["result"] is not None))
        return real(path, data, *args, **kwargs)

    monkeypatch.setattr(jobs_module, "atomic_write", spy)
    return writes


def _inputs(home: Path) -> tuple[Path, Path]:
    inputs = home / "inputs"
    return _write_pack(inputs, "pack.json", _pack()), _write_csv(inputs, "candles.csv")


def _side_cars(home: Path, job_id: str) -> list[Path]:
    """The job's side-car files that exist, outside ``research-jobs/``."""

    names = ("research-fills", "research-costs", "research-analytics")
    return [home / name / f"{job_id}.json" for name in names if (home / name / f"{job_id}.json").exists()]


def _progress(app, csrf: str, session: str, job_id: str) -> dict | None:
    status, snap = _get_job(app, csrf, session, job_id)
    assert status == 200, snap
    assert set(snap) == JOBV1_KEYS, sorted(snap)
    return snap["progress"]


def _run_record(app, csrf: str, session: str, job_id: str) -> dict:
    status, body = _get(app, f"/api/v1/jobs/{job_id}/run", _read_headers(csrf, session))
    assert status == 200, body
    return body["run"]


def _assert_cancelled_with_nothing_stored(app, csrf: str, session: str, home: Path, job_id: str) -> dict:
    final = _wait_terminal(app, csrf, session, job_id)
    assert final["state"] == "cancelled", final
    assert final["result_ref"] is None and final["error"] is None, final
    status, body = _get(app, f"/api/v1/jobs/{job_id}/result", _read_headers(csrf, session))
    assert status == 404 and body == {"code": "result_unavailable"}
    assert _job_file(home, job_id)["result"] is None
    assert _side_cars(home, job_id) == []
    assert not window_pins_path(home).exists()
    record = _run_record(app, csrf, session, job_id)
    assert record["state"] == "cancelled"
    assert record["receipt_canonical_sha256"] is None
    return final


def _assert_restart_loads(home: Path, job_id: str, *, progress: dict | None) -> None:
    """A fresh manager reads the cancelled job file as it was left."""

    before = _job_file(home, job_id)
    restored = JobManager(home=home, runner=lambda _req: pytest.fail("a restored job must not run"))
    snap = restored.get(job_id)
    assert snap is not None
    assert snap.to_dict() == before["job"]
    assert snap.state == "cancelled"
    assert snap.progress == progress
    assert restored.result_for(job_id) is None
    assert restored.run_for(job_id)["run"] == before["run"]
    assert restored._worker is None


# ---------------------------------------------------------------------------
# 1. Progress for a research.backtest job
# ---------------------------------------------------------------------------


def test_a_backtest_job_reports_each_phase_in_order_and_finishes_only_once_its_result_is_stored(
    home: Path, monkeypatch
) -> None:
    pack_path, csv_path = _inputs(home)
    writes = _record_job_writes(monkeypatch)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)

    status, job = _submit_job(app, csrf, session, _request(pack_path, csv_path))
    assert status == 200, job
    final = _wait_terminal(app, csrf, session, job["id"])
    assert final["state"] == "succeeded", final
    assert set(final) == JOBV1_KEYS
    assert final["progress"] == _phase(6)

    # Every job file the run wrote, in order: the progress only ever moves
    # forward, and it reads six of six only in the write that stores the result.
    assert [w[1:] for w in writes if w[0] == job["id"]] == [
        ("running", None, False),
        ("running", _phase(0), False),
        ("running", _phase(1), False),
        ("running", _phase(2), False),
        ("running", _phase(3), False),
        ("running", _phase(4), False),
        ("running", _phase(5), False),
        ("succeeded", _phase(6), True),
    ]
    assert _job_file(home, job["id"])["job"]["progress"] == _phase(6)


def test_the_progress_shows_the_phase_a_held_backtest_is_in(home: Path, monkeypatch) -> None:
    pack_path, csv_path = _inputs(home)
    gate = _EngineGate(monkeypatch, hold_at=1)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)

    status, job = _submit_job(app, csrf, session, _request(pack_path, csv_path))
    assert status == 200, job
    assert gate.entered.wait(10)
    # The data is resolved; the backtest has not returned.
    assert _progress(app, csrf, session, job["id"]) == _phase(1)
    gate.release.set()
    assert _wait_terminal(app, csrf, session, job["id"])["state"] == "succeeded"
    assert _progress(app, csrf, session, job["id"]) == _phase(6)
    # The nominal run and the two cost reruns.
    assert (gate.started, gate.finished) == (3, 3)


# ---------------------------------------------------------------------------
# 2. Cooperative cancel between phases
# ---------------------------------------------------------------------------


def test_cancel_during_the_backtest_lets_it_finish_then_stops_before_the_receipt(home: Path, monkeypatch) -> None:
    pack_path, csv_path = _inputs(home)
    gate = _EngineGate(monkeypatch, hold_at=1)
    receipts = _count_receipts(monkeypatch)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)

    status, job = _submit_job(app, csrf, session, _request(pack_path, csv_path, pin_id=PIN))
    assert status == 200, job
    assert gate.entered.wait(10)
    assert _progress(app, csrf, session, job["id"]) == _phase(1)

    status, snap = _cancel_job(app, csrf, session, job["id"])
    assert status == 200 and snap["state"] == "cancelling", snap
    assert snap["progress"] == _phase(1)
    gate.release.set()
    _assert_cancelled_with_nothing_stored(app, csrf, session, home, job["id"])

    # The backtest in flight ran to its end; nothing after it ran.
    assert (gate.started, gate.finished) == (1, 1)
    assert receipts == []
    # Progress never moved once the cancel was asked for.
    assert _progress(app, csrf, session, job["id"]) == _phase(1)

    # The record names the run it stopped: every input was resolved before
    # the backtest, and a cancelled run pins nothing.
    record = _run_record(app, csrf, session, job["id"])
    assert all(record["inputs"][key] is not None for key in RUN_INPUT_KEYS if "holdout" not in key)
    assert record["inputs"]["fee_bps"] == 10 and record["inputs"]["slippage_mult"] == 1.0
    assert record["run_id"] == compute_run_id(**record["inputs"])
    assert record["request"]["pin_id"] == PIN
    assert record["window_pin"] == {"recorded": False, "note": None}
    # The window it resolved keeps its coverage.
    status, body = _get(app, f"/api/v1/jobs/{job['id']}/coverage", _read_headers(csrf, session))
    assert status == 200, body
    assert body["coverage"]["data_manifest_sha256"] == record["inputs"]["data_manifest_sha256"]
    _assert_restart_loads(home, job["id"], progress=_phase(1))


def test_cancel_during_a_cost_rerun_stops_before_the_next_rerun(home: Path, monkeypatch) -> None:
    pack_path, csv_path = _inputs(home)
    gate = _EngineGate(monkeypatch, hold_at=2)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)

    status, job = _submit_job(app, csrf, session, _request(pack_path, csv_path))
    assert status == 200, job
    assert gate.entered.wait(10)
    # Data, backtest and receipt are done; the zero-cost rerun is in flight.
    assert _progress(app, csrf, session, job["id"]) == _phase(3)

    status, snap = _cancel_job(app, csrf, session, job["id"])
    assert status == 200 and snap["state"] == "cancelling", snap
    gate.release.set()
    _assert_cancelled_with_nothing_stored(app, csrf, session, home, job["id"])

    # The stressed rerun never started.
    assert (gate.started, gate.finished) == (2, 2)
    assert _progress(app, csrf, session, job["id"]) == _phase(3)
    # The record names the job's own run, at its nominal costs, never the
    # zero-cost rerun that was in flight.
    record = _run_record(app, csrf, session, job["id"])
    assert record["inputs"]["fee_bps"] == 10 and record["inputs"]["slippage_bps"] == 20
    assert record["run_id"] == compute_run_id(**record["inputs"])
    _assert_restart_loads(home, job["id"], progress=_phase(3))


def test_cancel_while_the_job_resolves_its_inputs_never_starts_the_research_run(home: Path, monkeypatch) -> None:
    pack_path, csv_path = _inputs(home)
    entered = threading.Event()
    release = threading.Event()
    real_identity = jobs_module._dataset_identity

    def held_identity(path):
        identity = real_identity(path)
        entered.set()
        assert release.wait(10), "test never released the held resolution"
        return identity

    monkeypatch.setattr(jobs_module, "_dataset_identity", held_identity)
    service_runs: list[int] = []
    real_run = ResearchService.run_with_cost_reruns

    def counting_run(self, request):
        service_runs.append(1)
        return real_run(self, request)

    monkeypatch.setattr(ResearchService, "run_with_cost_reruns", counting_run)
    gate = _EngineGate(monkeypatch)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)

    status, job = _submit_job(app, csrf, session, _request(pack_path, csv_path))
    assert status == 200, job
    assert entered.wait(10)
    assert _progress(app, csrf, session, job["id"]) == _phase(0)
    status, snap = _cancel_job(app, csrf, session, job["id"])
    assert status == 200 and snap["state"] == "cancelling", snap
    release.set()
    _assert_cancelled_with_nothing_stored(app, csrf, session, home, job["id"])

    assert service_runs == []
    assert gate.started == 0
    assert _progress(app, csrf, session, job["id"]) == _phase(0)
    # The job layer resolved the pack and the data; the run resolved nothing.
    record = _run_record(app, csrf, session, job["id"])
    assert record["inputs"]["pack_sha256"] is not None
    assert record["inputs"]["data_manifest_sha256"] is not None
    assert record["inputs"]["pair"] is None and record["inputs"]["tf"] is None
    assert record["run_id"] is None
    status, body = _get(app, f"/api/v1/jobs/{job['id']}/coverage", _read_headers(csrf, session))
    assert status == 404 and body == {"code": "coverage_unavailable"}
    _assert_restart_loads(home, job["id"], progress=_phase(0))


# ---------------------------------------------------------------------------
# 3. The research service's checkpoint
# ---------------------------------------------------------------------------


class _Stop(Exception):
    pass


@pytest.mark.parametrize(
    ("stop_at", "engine_runs", "receipts_built"),
    [
        ("data", 0, 0),
        ("backtest", 1, 0),
        ("receipt", 1, 1),
        ("gross_rerun", 2, 2),
        ("stressed_rerun", 3, 3),
    ],
)
def test_a_checkpoint_that_raises_stops_the_run_at_that_phase_boundary(
    home: Path, monkeypatch, stop_at: str, engine_runs: int, receipts_built: int
) -> None:
    gate = _EngineGate(monkeypatch)
    receipts = _count_receipts(monkeypatch)
    seen: list[tuple[str, dict]] = []

    def checkpoint(phase: str, resolved: dict) -> None:
        seen.append((phase, resolved))
        if phase == stop_at:
            raise _Stop(phase)

    request = _determinism_cases(home)["full"]
    with pytest.raises(_Stop):
        ResearchService(home, checkpoint=checkpoint).run_with_cost_reruns(request)

    assert [phase for phase, _resolved in seen] == list(RUN_PHASES[: RUN_PHASES.index(stop_at) + 1])
    assert (gate.started, gate.finished) == (engine_runs, engine_runs)
    assert len(receipts) == receipts_built
    # Every phase names what the nominal run resolved before its backtest.
    for _phase_name, resolved in seen:
        assert resolved["run_inputs"] == {
            "pair": "SUIUSD",
            "tf": "1h",
            "fee_bps": 10,
            "slippage_bps": 20,
            "slippage_mult": 1.0,
        }
        assert resolved["coverage"]["pair"] == "SUIUSD"


def test_a_run_refused_before_its_backtest_reaches_no_checkpoint(home: Path) -> None:
    seen: list[str] = []
    request = _determinism_cases(home)["full"]
    first_bar = int(request.dataset_csv.read_text(encoding="utf-8").splitlines()[1].split(",")[0])
    overlapping = replace(request, holdout_from_ms=first_bar, holdout_to_ms=first_bar)

    result = ResearchService(home, checkpoint=lambda phase, _resolved: seen.append(phase)).run_with_cost_reruns(
        overlapping
    )
    assert not result.ok and result.refusal["code"] == "holdout_overlap"
    assert seen == []


# ---------------------------------------------------------------------------
# 4. Receipts stay byte-identical
# ---------------------------------------------------------------------------


def test_checkpoints_change_no_receipt_byte(home: Path, monkeypatch) -> None:
    monkeypatch.setattr(receipt_module, "ENGINE_VERSION", PINNED_ENGINE_VERSION)
    plain = ResearchService(home)
    for name, request in _determinism_cases(home).items():
        phases: list[str] = []
        watched = ResearchService(home, checkpoint=lambda phase, _resolved, phases=phases: phases.append(phase))
        with_checkpoint = watched.run_with_cost_reruns(request)
        without = plain.run_with_cost_reruns(request)
        assert phases == list(RUN_PHASES), name
        assert receipt_canonical_sha256(with_checkpoint.legacy_receipt) == PINNED_RECEIPT_DIGESTS[name], name
        assert with_checkpoint == without, name


def test_a_web_job_with_progress_stores_the_pinned_receipt_digest(home: Path, monkeypatch) -> None:
    monkeypatch.setattr(receipt_module, "ENGINE_VERSION", PINNED_ENGINE_VERSION)
    csv_path, _messy, pack_path = _determinism_inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    status, job = _submit_job(
        app,
        csrf,
        session,
        {
            "kind": "research.backtest",
            "correlation_id": "determinism",
            "pack_path": str(pack_path),
            "dataset_csv": str(csv_path),
            "venue": "kraken",
            "fee_bps": 10,
            "slippage_bps": 20,
        },
    )
    assert status == 200, job
    final = _wait_terminal(app, csrf, session, job["id"])
    assert final["state"] == "succeeded" and final["progress"] == _phase(6), final
    stored = _job_file(home, job["id"])
    assert stored["run"]["receipt_canonical_sha256"] == PINNED_RECEIPT_DIGESTS["full"]
    assert receipt_canonical_sha256(stored["result"]["legacy_receipt"]) == PINNED_RECEIPT_DIGESTS["full"]
    assert set(stored["result"]) == {"legacy_receipt", "trace"}


# ---------------------------------------------------------------------------
# 5. The progress reporter's rules, for any runner of the job's own kind
# ---------------------------------------------------------------------------


def _submit(manager: JobManager) -> str:
    return manager.submit(kind=JOB_KIND_RESEARCH_BACKTEST, correlation_id="cancel-progress").id


def _wait_manager_terminal(manager: JobManager, job_id: str) -> None:
    deadline = time.monotonic() + 5
    while manager.get(job_id).state not in {"succeeded", "failed", "cancelled", "interrupted"}:
        assert time.monotonic() < deadline, manager.get(job_id)
        time.sleep(0.005)


def _stop_worker(manager: JobManager) -> None:
    manager._stop.set()
    manager._wake.set()
    if manager._worker:
        manager._worker.join(timeout=3)


def test_progress_never_runs_backward_never_changes_its_unit_or_total_and_never_finishes_a_job(home: Path) -> None:
    release = threading.Event()
    manager = JobManager(home=home, runner=lambda _req: release.wait(10) and {"ok": True, "result_ref": "members"})
    try:
        job_id = _submit(manager)
        control = JobControl(manager, job_id)
        assert control.report(0, 4, "member") is True
        assert manager.get(job_id).progress == {"done": 0, "total": 4, "unit": "member"}
        assert control.report(2, 4, "member") is True

        refused = [
            (1, 4, "member"),  # backward
            (2, 4, "member"),  # no change
            (4, 4, "member"),  # only a stored result finishes a job
            (3, 5, "member"),  # another total
            (3, 4, "trial"),  # another unit
            (True, 4, "member"),
            (2.5, 4, "member"),
            (-1, 4, "member"),
            (3, 0, "member"),
            (3, 4, ""),
        ]
        for done, total, unit in refused:
            assert control.report(done, total, unit) is False, (done, total, unit)
            assert manager.get(job_id).progress == {"done": 2, "total": 4, "unit": "member"}

        assert control.cancel_requested() is False
        control.stop_if_cancelled()
        assert manager.cancel(job_id).state == "cancelling"
        assert control.cancel_requested() is True
        with pytest.raises(JobCancelled):
            control.stop_if_cancelled()
        # A job asked to stop reports no more progress, even a step forward.
        assert control.report(3, 4, "member") is False
        release.set()
        _wait_manager_terminal(manager, job_id)
        snap = manager.get(job_id)
        assert snap.state == "cancelled"
        assert snap.progress == {"done": 2, "total": 4, "unit": "member"}
        assert manager.result_for(job_id) is None
        # A finished job's progress is final.
        assert control.report(3, 4, "member") is False
        assert JobControl(manager, "no-such-job").report(0, 4, "member") is False
    finally:
        release.set()
        _stop_worker(manager)
    _assert_restart_loads(home, job_id, progress={"done": 2, "total": 4, "unit": "member"})


def test_a_job_that_reported_progress_finishes_it_when_its_result_is_stored(home: Path) -> None:
    manager: JobManager | None = None
    observed: list[dict | None] = []

    def members_runner(request: dict) -> dict:
        assert manager is not None
        control = JobControl(manager, request["id"])
        for done in range(3):
            assert control.report(done, 3, "member") is True
            observed.append(manager.get(request["id"]).progress)
        # The last member is done, but no result is stored yet.
        assert control.report(3, 3, "member") is False
        observed.append(manager.get(request["id"]).progress)
        return {"ok": True, "result_ref": "members"}

    manager = JobManager(home=home, runner=members_runner)
    try:
        job_id = _submit(manager)
        _wait_manager_terminal(manager, job_id)
    finally:
        _stop_worker(manager)
    assert observed == [
        {"done": 0, "total": 3, "unit": "member"},
        {"done": 1, "total": 3, "unit": "member"},
        {"done": 2, "total": 3, "unit": "member"},
        {"done": 2, "total": 3, "unit": "member"},
    ]
    snap = manager.get(job_id)
    assert snap.state == "succeeded"
    assert snap.progress == {"done": 3, "total": 3, "unit": "member"}
    assert _job_file(home, job_id)["job"]["progress"] == {"done": 3, "total": 3, "unit": "member"}


def test_a_job_that_fails_keeps_the_progress_it_reached(home: Path) -> None:
    manager: JobManager | None = None

    def failing_runner(request: dict) -> dict:
        assert manager is not None
        JobControl(manager, request["id"]).report(1, 3, "member")
        return {"ok": False, "code": "synthetic_refusal", "message": "fixture refused"}

    manager = JobManager(home=home, runner=failing_runner)
    try:
        job_id = _submit(manager)
        _wait_manager_terminal(manager, job_id)
    finally:
        _stop_worker(manager)
    snap = manager.get(job_id)
    assert snap.state == "failed"
    assert snap.progress == {"done": 1, "total": 3, "unit": "member"}


# ---------------------------------------------------------------------------
# 6. Injected runners keep their one-argument call
# ---------------------------------------------------------------------------


def test_an_injected_runner_is_still_called_with_the_request_alone_and_reports_no_progress(home: Path) -> None:
    calls: list[tuple[tuple, dict]] = []

    def runner(*args, **kwargs):
        calls.append((args, kwargs))
        return {"ok": True, "result_ref": "injected"}

    app = _build_app(home, runner=runner)
    csrf, session = _bootstrap_session(app)
    status, job = _submit_job(app, csrf, session, {"correlation_id": "injected"})
    assert status == 200, job
    final = _wait_terminal(app, csrf, session, job["id"])
    assert final["state"] == "succeeded", final
    assert final["progress"] is None
    assert len(calls) == 1
    args, kwargs = calls[0]
    assert kwargs == {}
    assert len(args) == 1 and isinstance(args[0], dict) and args[0]["id"] == job["id"]

    # The lambda form the job tests inject still runs.
    lambda_home = home / "lambda"
    lambda_home.mkdir()
    lambda_app = _build_app(lambda_home, runner=lambda _req: {"ok": True, "result_ref": "r1"})
    csrf, session = _bootstrap_session(lambda_app)
    status, job = _submit_job(lambda_app, csrf, session, {"correlation_id": "lambda"})
    assert status == 200, job
    assert _wait_state(lambda_app, csrf, session, job["id"], "succeeded")["progress"] is None
