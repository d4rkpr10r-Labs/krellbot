"""Every research run record reads as development or a recorded confirmation (F20).

``krellbot.research.run_label.run_label`` derives a run record's label from
the record and, for a failed job, its stored error code: ``confirmation —
holdout revealed N times`` whenever M29.6 recorded the run as a reveal with
an integer count N of at least 1, whatever the request echoes; for a run
that asked for confirmation and recorded no reveal, ``confirmation refused``,
``failed`` or ``cancelled — no reveal recorded``; ``development`` for every
other run, batch members included. ``GET /api/v1/jobs/{id}/label`` serves
it. The label is derived on read and never written, so the run record, its
``run_id`` and every pinned digest stay as they were, and records written
before labels existed read the same way.

Every candle is synthetic local data and every number a backtest fixture,
never market performance.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import krellbot.backtest.receipt as receipt_module
import krellbot.research.holdout_locks as holdout_locks_module
from krellbot.api.jobs import RUN_ID_INPUT_KEYS, compute_run_id, receipt_canonical_sha256
from krellbot.application.research import ResearchService
from krellbot.research.run_label import (
    FAILURE_CODES,
    LABEL_CONFIRMATION_CANCELLED,
    LABEL_CONFIRMATION_FAILED,
    LABEL_CONFIRMATION_NOT_RECORDED,
    LABEL_CONFIRMATION_REFUSED,
    LABEL_DEVELOPMENT,
    batch_member_labels,
    confirmation_label,
    recorded_reveal_count,
    run_label,
)
from tests.test_ns06_api import TEST_PORT
from tests.test_ns06_jobs import _bootstrap_session, _build_app, _cancel_job, _submit_job
from tests.test_research_batch_records_every_member import _batch, _batch_body, _member
from tests.test_research_coverage_manifest import (
    PINNED_ENGINE_VERSION,
    _determinism_inputs,
    _get,
    _job_file,
    _read_headers,
    _run,
    _wait_terminal,
)
from tests.test_research_locked_holdout_reveal import (
    DEV_FROM_MS,
    DEV_TO_MS,
    HOLDOUT_FROM_MS,
    HOLDOUT_TO_MS,
    _bounds,
    _failed,
    _over_holdout,
    _payload,
    _setup,
)
from tests.test_research_run_identity import RUN_RECORD_KEYS, _block_runs_for
from tests.test_research_trade_uncertainty_reference import PINNED_RUN_IDS, PINNED_RUN_RECORD_DIGESTS

LABEL_BODY_KEYS = {"schema_version", "job_id", "label", "members"}
CONFIRMATION_RECORD_KEYS = RUN_RECORD_KEYS | {"holdout_reveal"}
# Run id of the second fixture confirmation run below (engine version pinned),
# computed on main's code before labels existed.
PINNED_CONFIRMATION_RUN_ID = "56bdf3d0b17e3aef2b44b8cd31253ad311c279c99c166573ca053514b83424f8"


def _record(*, state: str = "succeeded", confirmation: bool | None = None, reveal: dict | None = None) -> dict:
    """A run record as M29.1 and M29.6 write it."""
    request: dict = {"revision_id": None, "strategy_id": "label-strategy"}
    if confirmation is not None:
        request["confirmation"] = confirmation
    record = {
        "schema_version": "1",
        "run_id": None,
        "inputs": {key: None for key in RUN_ID_INPUT_KEYS},
        "receipt_canonical_sha256": None,
        "request": request,
        "state": state,
    }
    if reveal is not None:
        record["holdout_reveal"] = reveal
    return record


def _reveal(count, *, recorded: bool = True) -> dict:
    return {"recorded": recorded, "count": count, "revealed_at": "2026-11-30T00:00:00Z", "tf": "1h"}


UNRECORDED = {"recorded": False, "count": None, "revealed_at": None, "tf": None}


def _label(app, csrf: str, session: str, job_id: str) -> dict:
    status, body = _get(app, f"/api/v1/jobs/{job_id}/label", _read_headers(csrf, session))
    assert status == 200, body
    assert set(body) == LABEL_BODY_KEYS, body
    assert body["schema_version"] == "1" and body["job_id"] == job_id
    return body


# ---------------------------------------------------------------------------
# 1. The rule, on the record alone
# ---------------------------------------------------------------------------


def test_a_run_that_asked_for_no_confirmation_is_development() -> None:
    assert run_label(_record()) == "development" == LABEL_DEVELOPMENT
    for state in ("succeeded", "failed", "cancelled", "interrupted"):
        assert run_label(_record(state=state)) == "development"
    # confirmation: false, or a reveal marked not recorded, is no confirmation.
    assert run_label(_record(confirmation=False)) == "development"
    assert run_label({**_record(), "holdout_reveal": UNRECORDED}) == "development"


def test_a_recorded_reveal_is_never_hidden_whatever_the_request_echoes() -> None:
    # M29.6 always echoes confirmation beside a reveal, but a later writer (a
    # sweep scoring its best trial's holdout, M29.9) may not: a reveal on
    # record still reads as a confirmation, with its count.
    assert run_label({**_record(), "holdout_reveal": _reveal(3)}) == "confirmation — holdout revealed 3 times"
    assert run_label(_record(confirmation=False, reveal=_reveal(1))) == "confirmation — holdout revealed 1 time"
    assert run_label(_record(confirmation="true", reveal=_reveal(2))) == confirmation_label(2)
    assert run_label(_record(state="cancelled", reveal=_reveal(5))) == confirmation_label(5)
    assert recorded_reveal_count({**_record(), "holdout_reveal": _reveal(3)}) == 3


def test_a_recorded_reveal_labels_a_confirmation_with_its_count() -> None:
    assert run_label(_record(confirmation=True, reveal=_reveal(1))) == "confirmation — holdout revealed 1 time"
    assert run_label(_record(confirmation=True, reveal=_reveal(2))) == "confirmation — holdout revealed 2 times"
    assert run_label(_record(confirmation=True, reveal=_reveal(17))) == "confirmation — holdout revealed 17 times"
    assert confirmation_label(5) == "confirmation — holdout revealed 5 times"
    # The reveal on record is what counts, whatever state the job then ended in.
    assert run_label(_record(state="failed", confirmation=True, reveal=_reveal(4))) == confirmation_label(4)


def test_a_refused_failed_or_cancelled_confirmation_recorded_no_reveal_and_is_not_labelled_one() -> None:
    failed_record = _record(state="failed", confirmation=True, reveal=UNRECORDED)
    refused = run_label(failed_record, error_code="holdout_not_locked")
    failed = run_label(failed_record, error_code="job_failed")
    cancelled = run_label(_record(state="cancelled", confirmation=True, reveal=UNRECORDED))
    other = run_label(_record(state="succeeded", confirmation=True, reveal=UNRECORDED))
    assert refused == LABEL_CONFIRMATION_REFUSED == "confirmation refused — no reveal recorded"
    assert failed == LABEL_CONFIRMATION_FAILED == "confirmation failed — no reveal recorded"
    assert cancelled == LABEL_CONFIRMATION_CANCELLED == "confirmation cancelled — no reveal recorded"
    assert other == LABEL_CONFIRMATION_NOT_RECORDED == "confirmation not recorded — no reveal recorded"
    for label in (refused, failed, cancelled, other):
        assert "revealed" not in label and label != "development"


@pytest.mark.parametrize(
    "code",
    ["holdout_not_locked", "confirmation_outside_holdout", "holdout_overlap", "holdout_lock_changed", "window_changed"],
)
def test_a_failed_confirmation_with_a_refusal_code_reads_refused(code: str) -> None:
    record = _record(state="failed", confirmation=True, reveal=UNRECORDED)
    assert run_label(record, error_code=code) == LABEL_CONFIRMATION_REFUSED


@pytest.mark.parametrize("code", ["job_failed", "missing_result_ref", "holdout_lock_not_saved", None, "", 7])
def test_a_failed_confirmation_that_was_not_refused_reads_failed(code) -> None:
    # The runner raised or returned no result, the reveal could not be saved, or no code is known.
    record = _record(state="failed", confirmation=True, reveal=UNRECORDED)
    assert run_label(record, error_code=code) == LABEL_CONFIRMATION_FAILED


def test_the_failure_codes_are_the_job_layers_own() -> None:
    from krellbot.api.jobs import JOB_ERROR_JOB_FAILED, JOB_ERROR_MISSING_RESULT_REF
    from krellbot.research.holdout_locks import CODE_HOLDOUT_LOCK_NOT_SAVED

    assert FAILURE_CODES == {JOB_ERROR_JOB_FAILED, JOB_ERROR_MISSING_RESULT_REF, CODE_HOLDOUT_LOCK_NOT_SAVED}


@pytest.mark.parametrize("count", [0, -1, None, True, "1", 1.0, [1]])
def test_a_reveal_count_that_is_not_a_whole_number_of_at_least_one_is_no_reveal(count) -> None:
    record = _record(state="failed", confirmation=True, reveal=_reveal(count))
    assert run_label(record, error_code="confirmation_outside_holdout") == LABEL_CONFIRMATION_REFUSED
    # Without a confirmation echo, such a reveal is no reveal and the run is development.
    assert run_label({**_record(), "holdout_reveal": _reveal(count)}) == "development"


def test_a_reveal_marked_not_recorded_is_no_reveal_whatever_its_count() -> None:
    record = _record(state="cancelled", confirmation=True, reveal=_reveal(2, recorded=False))
    assert run_label(record) == LABEL_CONFIRMATION_CANCELLED
    # Only the literal True asks for confirmation, as M29.6 echoes it: a
    # truthy echo with no reveal on record is a development run.
    unrecorded = _record(state="failed", confirmation="true", reveal=UNRECORDED)
    assert run_label(unrecorded, error_code="holdout_not_locked") == "development"


def test_no_record_has_no_label() -> None:
    for value in (None, [], "development", 3):
        assert run_label(value) is None


def test_batch_member_labels_follow_each_members_own_record() -> None:
    document = {
        "members": [
            {"index": 0, "status": "ok", "run": _record()},
            {"index": 1, "status": "refused", "run": _record(state="failed")},
            {"index": 2, "status": "not_run", "run": None},
        ]
    }
    assert batch_member_labels(document) == [
        {"index": 0, "label": "development"},
        {"index": 1, "label": "development"},
        {"index": 2, "label": None},
    ]
    assert batch_member_labels({"members": "nope"}) is None
    assert batch_member_labels(None) is None


def test_the_label_derivation_reads_no_clock_and_no_file() -> None:
    import ast
    import inspect

    import krellbot.research.run_label as module

    tree = ast.parse(inspect.getsource(module))
    imported = {
        alias.name if isinstance(node, ast.Import) else node.module
        for node in ast.walk(tree)
        if isinstance(node, ast.Import | ast.ImportFrom)
        for alias in node.names
    }
    # Only typing helpers: no clock, no filesystem, no job store.
    assert imported <= {"__future__", "typing"}, imported
    calls = {node.func.id for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
    assert not calls & {"open", "print", "eval", "exec"}


# ---------------------------------------------------------------------------
# 2. Through the job route
# ---------------------------------------------------------------------------


def test_a_development_run_reads_development_and_its_record_and_run_id_are_mains(home: Path, monkeypatch) -> None:
    monkeypatch.setattr(receipt_module, "ENGINE_VERSION", PINNED_ENGINE_VERSION)
    csv_path, _messy, pack_path = _determinism_inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    payload = {
        "kind": "research.backtest",
        "correlation_id": "label",
        "pack_path": str(pack_path),
        "dataset_csv": str(csv_path),
        "venue": "kraken",
        "fee_bps": 10,
        "slippage_bps": 20,
    }
    job_id = _run(app, csrf, session, payload)
    job_path = home / "research-jobs" / f"{job_id}.json"
    before = job_path.read_bytes()

    body = _label(app, csrf, session, job_id)
    assert body["label"] == "development" and body["members"] is None

    # Reading the label wrote nothing: the job file, its run record and the
    # run id are exactly what main's code writes for this fixture.
    assert job_path.read_bytes() == before
    record = _job_file(home, job_id)["run"]
    assert set(record) == RUN_RECORD_KEYS and "label" not in json.dumps(record)
    assert record["run_id"] == PINNED_RUN_IDS["full"] == compute_run_id(**record["inputs"])
    assert receipt_canonical_sha256(record) == PINNED_RUN_RECORD_DIGESTS["full"]
    status, run = _get(app, f"/api/v1/jobs/{job_id}/run", _read_headers(csrf, session))
    assert status == 200 and set(run) == {"schema_version", "job_id", "run", "variants_tried"}
    assert run["run"] == record

    # The same inputs again: the same run id and the same label.
    again = _run(app, csrf, session, payload)
    assert _job_file(home, again)["run"]["run_id"] == record["run_id"]
    assert _label(app, csrf, session, again)["label"] == "development"


def test_confirmation_runs_read_their_recorded_reveal_count(home: Path, monkeypatch) -> None:
    monkeypatch.setattr(receipt_module, "ENGINE_VERSION", PINNED_ENGINE_VERSION)
    pack_path, csv_path, app, csrf, session = _setup(home)
    locking = _run(app, csrf, session, _payload(pack_path, csv_path, **_bounds()))
    first = _run(app, csrf, session, _payload(pack_path, csv_path, confirmation=True, **_over_holdout()))
    second = _run(app, csrf, session, _payload(pack_path, csv_path, confirmation=True, **_over_holdout(), **_bounds()))

    assert _label(app, csrf, session, locking)["label"] == "development"
    assert _label(app, csrf, session, first)["label"] == "confirmation — holdout revealed 1 time"
    assert _label(app, csrf, session, second)["label"] == "confirmation — holdout revealed 2 times"

    for job_id, count in ((first, 1), (second, 2)):
        record = _job_file(home, job_id)["run"]
        # The record keeps M29.6's shape; the label comes from its own reveal count.
        assert set(record) == CONFIRMATION_RECORD_KEYS
        assert record["request"]["confirmation"] is True
        assert record["holdout_reveal"]["recorded"] is True and record["holdout_reveal"]["count"] == count
        # run_id hashes the 13 inputs only: no label among them.
        assert "label" not in RUN_ID_INPUT_KEYS and len(RUN_ID_INPUT_KEYS) == 13
        assert record["run_id"] == compute_run_id(**record["inputs"])
    assert _job_file(home, second)["run"]["run_id"] == PINNED_CONFIRMATION_RUN_ID


def test_a_refused_confirmation_run_reads_refused_not_confirmation(home: Path) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    # No lock yet: nothing to confirm.
    unlocked = _failed(app, csrf, session, _payload(pack_path, csv_path, confirmation=True, **_over_holdout()))
    assert unlocked["code"] == "holdout_not_locked"
    assert _label(app, csrf, session, unlocked["id"])["label"] == "confirmation refused — no reveal recorded"
    # The refusal code lives in the job file beside the record; the record itself is M29.6's.
    assert _job_file(home, unlocked["id"])["job"]["error"]["code"] == "holdout_not_locked"

    _run(app, csrf, session, _payload(pack_path, csv_path, **_bounds()))
    # A confirmation run whose window misses the locked holdout is refused.
    missed = _failed(app, csrf, session, _payload(pack_path, csv_path, confirmation=True))
    assert missed["code"] == "confirmation_outside_holdout"
    record = _job_file(home, missed["id"])["run"]
    assert record["holdout_reveal"]["recorded"] is False
    assert _label(app, csrf, session, missed["id"])["label"] == LABEL_CONFIRMATION_REFUSED


def test_a_confirmation_run_that_failed_rather_than_was_refused_reads_failed(home: Path, monkeypatch) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    _run(app, csrf, session, _payload(pack_path, csv_path, **_bounds()))

    # The runner raises: a failure, not a refusal.
    original = ResearchService.run_with_cost_reruns

    def raising(self, request):
        if request.confirmation:
            raise RuntimeError("synthetic runner failure")
        return original(self, request)

    monkeypatch.setattr(ResearchService, "run_with_cost_reruns", raising)
    crashed = _failed(app, csrf, session, _payload(pack_path, csv_path, confirmation=True, **_over_holdout()))
    assert crashed["code"] == "job_failed"
    assert _job_file(home, crashed["id"])["run"]["holdout_reveal"]["recorded"] is False
    body = _label(app, csrf, session, crashed["id"])
    assert body["label"] == "confirmation failed — no reveal recorded"
    assert "synthetic" not in json.dumps(body)
    monkeypatch.setattr(ResearchService, "run_with_cost_reruns", original)

    # The reveal could not be saved: also a failure, not a refusal.
    def refuse_write(path, data, mode=0o600):
        raise OSError("disk full")

    monkeypatch.setattr(holdout_locks_module, "atomic_write", refuse_write)
    unsaved = _failed(app, csrf, session, _payload(pack_path, csv_path, confirmation=True, **_over_holdout()))
    assert unsaved["code"] == "holdout_lock_not_saved"
    assert _label(app, csrf, session, unsaved["id"])["label"] == LABEL_CONFIRMATION_FAILED


def test_a_cancelled_confirmation_run_reads_cancelled_not_confirmation(home: Path, monkeypatch) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    _run(app, csrf, session, _payload(pack_path, csv_path, **_bounds()))
    entered, release = _block_runs_for(monkeypatch, pack_path)
    status, held = _submit_job(app, csrf, session, _payload(pack_path, csv_path, confirmation=True, **_over_holdout()))
    assert status == 200 and entered.wait(5)
    _cancel_job(app, csrf, session, held["id"])
    release.set()
    assert _wait_terminal(app, csrf, session, held["id"])["state"] == "cancelled"
    assert _job_file(home, held["id"])["run"]["holdout_reveal"]["recorded"] is False
    assert _label(app, csrf, session, held["id"])["label"] == "confirmation cancelled — no reveal recorded"


def test_batch_members_are_development_and_a_batch_cannot_confirm(home: Path) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    _run(app, csrf, session, _payload(pack_path, csv_path, **_bounds()))
    members = [
        _member(csv_path, DEV_FROM_MS, DEV_TO_MS),
        # Overlaps the locked holdout: the member is refused, still development.
        _member(csv_path, HOLDOUT_FROM_MS, HOLDOUT_TO_MS),
    ]
    batch_id = _run(app, csrf, session, _batch(pack_path, members))
    batch = _batch_body(app, csrf, session, batch_id)["batch"]
    assert [member["status"] for member in batch["members"]] == ["ok", "refused"]
    assert batch["members"][1]["code"] == "holdout_overlap"

    body = _label(app, csrf, session, batch_id)
    assert body["label"] == "development"
    assert body["members"] == [{"index": 0, "label": "development"}, {"index": 1, "label": "development"}]

    # A batch refuses confirmation before any job exists, so no member can be one.
    status, refused = _submit_job(app, csrf, session, _batch(pack_path, members, confirmation=True))
    assert status == 400, refused


# ---------------------------------------------------------------------------
# 3. Records written before labels existed
# ---------------------------------------------------------------------------


def _job(job_id: str, state: str, error: dict | None = None) -> dict:
    return {
        "schema_version": "1",
        "id": job_id,
        "kind": "research.backtest",
        "state": state,
        "created_at": "2026-11-01T00:00:00Z",
        "started_at": "2026-11-01T00:00:01Z",
        "finished_at": None if state == "running" else "2026-11-01T00:00:02Z",
        "progress": None,
        "result_ref": None,
        "error": error,
        "correlation_id": "older",
    }


def _write_job_file(home: Path, job_id: str, payload: dict) -> Path:
    directory = home / "research-jobs"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{job_id}.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_records_written_before_labels_existed_load_and_read_the_same_label(home: Path) -> None:
    unrecorded_failure = _record(state="failed", confirmation=True, reveal=UNRECORDED)
    files = {
        # M29.1: no confirmation echo, no reveal.
        "older-development": (_record(), "development", None),
        # M29.6: a confirmation recorded as the holdout's second reveal.
        "older-confirmation": (
            _record(confirmation=True, reveal=_reveal(2)),
            "confirmation — holdout revealed 2 times",
            None,
        ),
        # M29.6: refused, failed and cancelled confirmation runs recorded no
        # reveal; the job's stored error code tells refused from failed.
        "older-refused": (
            unrecorded_failure,
            LABEL_CONFIRMATION_REFUSED,
            {"code": "holdout_not_locked", "message": "There is no locked holdout to confirm."},
        ),
        "older-failed": (
            unrecorded_failure,
            LABEL_CONFIRMATION_FAILED,
            {"code": "job_failed", "message": "job failed"},
        ),
        "older-cancelled": (
            _record(state="cancelled", confirmation=True, reveal=UNRECORDED),
            LABEL_CONFIRMATION_CANCELLED,
            None,
        ),
    }
    paths = {}
    for job_id, (record, _expected, error) in files.items():
        paths[job_id] = _write_job_file(
            home,
            job_id,
            {"job": _job(job_id, record["state"], error), "result": None, "run": record, "coverage": None},
        )
    # Before M29.1: no run record at all.
    paths["older-no-record"] = _write_job_file(
        home, "older-no-record", {"job": _job("older-no-record", "succeeded"), "result": None}
    )
    # A job a restart interrupted keeps no request, so its new record names no confirmation.
    _write_job_file(home, "older-running", {"job": _job("older-running", "running"), "result": None})
    before = {job_id: path.read_bytes() for job_id, path in paths.items()}

    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    for job_id, (_record_value, expected, _error) in files.items():
        body = _label(app, csrf, session, job_id)
        assert body["label"] == expected, job_id
        assert body["members"] is None
    status, body = _get(app, "/api/v1/jobs/older-no-record/label", _read_headers(csrf, session))
    assert status == 404 and body == {
        "code": "label_unavailable",
        "message": "This job has no run record to label yet.",
    }
    assert _label(app, csrf, session, "older-running")["label"] == "development"

    # Reading labels rewrote no older file: no label key was added anywhere.
    for job_id, path in paths.items():
        assert path.read_bytes() == before[job_id], job_id
    assert "label" not in json.dumps(_job_file(home, "older-running")["run"])


# ---------------------------------------------------------------------------
# 4. The route keeps the gate and says nothing it should not
# ---------------------------------------------------------------------------


def test_the_label_route_keeps_the_session_and_origin_gate(home: Path) -> None:
    app = _build_app(home, runner=lambda _request: {"ok": True, "result_ref": "r", "legacy_receipt": {}, "trace": []})
    csrf, session = _bootstrap_session(app)
    _s, job = _submit_job(app, csrf, session, {"correlation_id": "gate"})
    _wait_terminal(app, csrf, session, job["id"])
    path = f"/api/v1/jobs/{job['id']}/label"

    no_session = [("Host", f"127.0.0.1:{TEST_PORT}"), ("Origin", f"http://127.0.0.1:{TEST_PORT}")]
    assert _get(app, path, no_session)[0] == 403
    assert _get(app, path, no_session + [("Cookie", "krellbot_session=invented")])[0] == 403
    foreign_origin = [
        ("Host", f"127.0.0.1:{TEST_PORT}"),
        ("Origin", "http://evil.example"),
        ("Cookie", f"krellbot_session={session}"),
    ]
    assert _get(app, path, foreign_origin)[0] == 403
    assert _get(app, path, [("Host", "evil.example"), ("Cookie", f"krellbot_session={session}")])[0] == 403
    # With the session: an injected runner's job still has a run record, and it is development.
    assert _label(app, csrf, session, job["id"])["label"] == "development"


def test_the_label_route_refuses_unknown_and_unfinished_jobs_in_fixed_words(home: Path, monkeypatch) -> None:
    pack_path, csv_path, app, csrf, session = _setup(home)
    headers = _read_headers(csrf, session)
    status, body = _get(app, "/api/v1/jobs/no-such-job/label", headers)
    assert status == 404 and body["code"] == "not_found"

    entered, release = _block_runs_for(monkeypatch, pack_path)
    status, held = _submit_job(app, csrf, session, _payload(pack_path, csv_path))
    assert status == 200 and entered.wait(5)
    try:
        status, body = _get(app, f"/api/v1/jobs/{held['id']}/label", headers)
        assert status == 404 and body["code"] == "label_unavailable"
        # No path, no exception text: the home and the inputs are never named.
        text = json.dumps(body)
        assert str(home) not in text and "Traceback" not in text and ".json" not in text
    finally:
        release.set()
    assert _wait_terminal(app, csrf, session, held["id"])["state"] == "succeeded"
    assert _label(app, csrf, session, held["id"])["label"] == "development"


def test_the_service_has_no_label_and_its_receipt_names_none(home: Path) -> None:
    pack_path, csv_path, _app, _csrf, _session = _setup(home)
    from krellbot.application.research import ResearchRequest

    result = ResearchService(home).run(
        ResearchRequest(pack_path=pack_path, dataset_csv=csv_path, venue="kraken", fee_bps=10, slippage_bps=20)
    )
    assert result.ok, result.refusal
    for block in (result.legacy_receipt, result.detail):
        assert "label" not in block
