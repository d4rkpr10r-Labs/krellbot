"""A research batch runs one strategy over fixed dates and records every member (F21).

A ``research.batch`` job runs one pack or revision over 1 to 8 members, each
``{dataset_csv | dataset_id, from_ms, to_ms, venue, pair, timeframe}``, in
order, through the same research path a single backtest takes. Every member
is recorded in ``<home>/research-batches/<job_id>.json``: ``ok`` with its
receipt, ``refused`` with its refusal code, or ``not_run``; one that ran
carries its run record (M29.1) and its window's coverage (M29.2). A member
that refuses never stops the others. The cancel check and progress run
between members (M29.4): a cancel stops before the next member and keeps
the members done, and the job then ends ``cancelled`` with no success.
``GET /api/v1/jobs/{id}/batch`` serves the file read-only behind the read
gate, with the job's own state. A malformed batch is refused with 400
before any job exists. A single research.backtest is byte-identical to
main's.

Every candle below is synthetic local data, never market data, and every
number is a backtest fixture, never market performance.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from pathlib import Path

import pytest

import krellbot.backtest.receipt as receipt_module
from krellbot.api import jobs as jobs_module
from krellbot.api.jobs import (
    MAX_QUEUED_JOBS,
    JobManager,
    compute_run_id,
    receipt_canonical_sha256,
)
from krellbot.application import research_batch
from krellbot.application.research import ResearchService
from krellbot.application.research_batch import (
    MAX_BATCH_MEMBERS,
    MemberOutcome,
    member_message,
    run_batch,
)
from krellbot.application.strategy import StrategyDraftService
from krellbot.backtest.engine import Backtester
from krellbot.research import holdout_locks as holdout_locks_module
from krellbot.research.holdout_locks import holdout_locks_for_strategy, holdout_locks_path
from tests.test_ns06_api import TEST_PORT, asgi_call
from tests.test_ns06_jobs import _bootstrap_session, _build_app, _cancel_job, _get_job, _submit_job
from tests.test_research_coverage_manifest import (
    COVERAGE_KEYS,
    PINNED_ENGINE_VERSION,
    PINNED_RECEIPT_DIGESTS,
    RECEIPT_KEYS,
    _assert_pinned_receipts,
    _determinism_cases,
    _determinism_inputs,
)
from tests.test_research_locked_holdout_reveal import _let_go, _store_held_elsewhere
from tests.test_research_run_identity import RUN_RECORD_KEYS, _pack, _write_csv

HOUR_MS = 3_600_000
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
JOB_FILE_KEYS = {"job", "result", "run", "coverage"}
BATCH_BODY_KEYS = {"schema_version", "job_id", "state", "batch"}
BATCH_KEYS = {"schema_version", "job_id", "basis", "labels", "member_count", "members"}
MEMBER_KEYS = {
    "index",
    "dataset_id",
    "venue",
    "pair",
    "timeframe",
    "from_ms",
    "to_ms",
    "status",
    "code",
    "message",
    "receipt",
    "run",
    "coverage",
}
SHA256 = re.compile(r"[0-9a-f]{64}")


# ---------------------------------------------------------------------------
# Inputs and API helpers
# ---------------------------------------------------------------------------


def _inputs(home: Path) -> tuple[Path, Path, Path, list[int]]:
    """The determinism fixture (24 synthetic hourly bars), its messy copy, the pack, and the bar stamps."""

    csv_path, messy, pack_path = _determinism_inputs(home)
    stamps = [int(line.split(",")[0]) for line in csv_path.read_text(encoding="utf-8").splitlines()[1:]]
    return csv_path, messy, pack_path, stamps


def _member(csv_path: Path, from_ms: int, to_ms: int, **overrides) -> dict:
    member = {
        "dataset_csv": str(csv_path),
        "from_ms": from_ms,
        "to_ms": to_ms,
        "venue": "kraken",
        "pair": "SUIUSD",
        "timeframe": "1h",
    }
    member.update(overrides)
    return member


def _batch(pack_path: Path | None, members: list[dict], **overrides) -> dict:
    payload: dict = {
        "kind": "research.batch",
        "correlation_id": "batch",
        "fee_bps": 10,
        "slippage_bps": 20,
        "members": members,
    }
    if pack_path is not None:
        payload["pack_path"] = str(pack_path)
    payload.update(overrides)
    return payload


def _single(pack_path: Path, member: dict) -> dict:
    """The research.backtest request a member's own inputs make."""

    return {
        "kind": "research.backtest",
        "correlation_id": "single",
        "pack_path": str(pack_path),
        "dataset_csv": member["dataset_csv"],
        "venue": member["venue"],
        "pair": member["pair"],
        "timeframe": member["timeframe"],
        "fee_bps": 10,
        "slippage_bps": 20,
        "from_ms": member["from_ms"],
        "to_ms": member["to_ms"],
    }


def _read_headers(csrf: str, session: str) -> list[tuple[str, str]]:
    return [
        ("Host", f"127.0.0.1:{TEST_PORT}"),
        ("Origin", f"http://127.0.0.1:{TEST_PORT}"),
        ("X-Krellbot-CSRF", csrf),
        ("Cookie", f"krellbot_session={session}"),
    ]


def _get(app, path: str, headers: list[tuple[str, str]]) -> tuple[int, dict | None]:
    status, _hdrs, body, _cookies = asgi_call(app, method="GET", path=path, headers=headers)
    return status, (json.loads(body) if body else None)


def _get_text(app, path: str, csrf: str, session: str) -> str:
    _status, _hdrs, body, _cookies = asgi_call(app, method="GET", path=path, headers=_read_headers(csrf, session))
    return body.decode("utf-8") if isinstance(body, bytes) else str(body)


def _wait(app, csrf: str, session: str, job_id: str, states: set[str], timeout: float = 20.0) -> dict:
    deadline = time.monotonic() + timeout
    snap: dict | None = None
    while time.monotonic() < deadline:
        _status, snap = _get_job(app, csrf, session, job_id)
        if snap["state"] in states:
            return snap
        time.sleep(0.005)
    raise AssertionError(f"job {job_id} never reached {states}: {snap}")


def _wait_terminal(app, csrf: str, session: str, job_id: str) -> dict:
    return _wait(app, csrf, session, job_id, {"succeeded", "failed", "cancelled", "interrupted"})


def _run(app, csrf: str, session: str, payload: dict, *, expect: str = "succeeded") -> str:
    status, job = _submit_job(app, csrf, session, payload)
    assert status == 200, job
    final = _wait_terminal(app, csrf, session, job["id"])
    assert final["state"] == expect, final
    return job["id"]


def _batch_body(app, csrf: str, session: str, job_id: str) -> dict:
    status, body = _get(app, f"/api/v1/jobs/{job_id}/batch", _read_headers(csrf, session))
    assert status == 200, body
    assert set(body) == BATCH_BODY_KEYS, body
    assert body["schema_version"] == "1" and body["job_id"] == job_id
    batch = body["batch"]
    assert set(batch) == BATCH_KEYS, sorted(batch)
    assert batch["job_id"] == job_id
    assert batch["basis"] == "backtest" and batch["labels"] == ["simulated"]
    assert batch["member_count"] == len(batch["members"])
    for index, member in enumerate(batch["members"]):
        assert set(member) == MEMBER_KEYS, sorted(member)
        assert member["index"] == index
    return body


def _statuses(batch: dict) -> list[str]:
    return [member["status"] for member in batch["members"]]


def _batch_file(home: Path, job_id: str) -> dict:
    return json.loads((home / "research-batches" / f"{job_id}.json").read_text(encoding="utf-8"))


def _job_file(home: Path, job_id: str) -> dict:
    return json.loads((home / "research-jobs" / f"{job_id}.json").read_text(encoding="utf-8"))


def _run_record(app, csrf: str, session: str, job_id: str) -> dict:
    status, body = _get(app, f"/api/v1/jobs/{job_id}/run", _read_headers(csrf, session))
    assert status == 200, body
    return body


def _hold_member(monkeypatch, from_ms: int) -> tuple[threading.Event, threading.Event, list[int]]:
    """Hold the research run of the member whose window starts at ``from_ms``; count every run."""

    entered = threading.Event()
    release = threading.Event()
    started: list[int] = []
    original = ResearchService.run

    def run(self, request, **kwargs):
        started.append(request.from_ms)
        if request.from_ms == from_ms:
            entered.set()
            assert release.wait(20), "test never released the held member"
        return original(self, request, **kwargs)

    monkeypatch.setattr(ResearchService, "run", run)
    return entered, release, started


def _assert_scored(member: dict, csv_path: Path) -> None:
    """An ``ok`` member: its receipt, its run record and its window's coverage, each its own."""

    assert member["status"] == "ok" and member["code"] is None and member["message"] is None
    receipt = member["receipt"]
    assert set(receipt) == RECEIPT_KEYS
    run = member["run"]
    assert set(run) == RUN_RECORD_KEYS
    assert run["state"] == "succeeded"
    assert SHA256.fullmatch(run["run_id"]), run
    assert run["run_id"] == compute_run_id(**run["inputs"])
    assert run["receipt_canonical_sha256"] == receipt_canonical_sha256(receipt)
    assert (run["inputs"]["from_ms"], run["inputs"]["to_ms"]) == (member["from_ms"], member["to_ms"])
    assert run["inputs"]["data_manifest_sha256"] == hashlib.sha256(csv_path.read_bytes()).hexdigest()
    assert run["inputs"]["data_manifest_sha256"] == receipt["data_manifest_sha256"]
    coverage = member["coverage"]
    assert set(coverage) == COVERAGE_KEYS
    assert coverage["first_bar_ms"] >= member["from_ms"] and coverage["last_bar_ms"] <= member["to_ms"]
    assert coverage["data_manifest_sha256"] == run["inputs"]["data_manifest_sha256"]


# ---------------------------------------------------------------------------
# 1. Every member is recorded; a refusal never stops the others
# ---------------------------------------------------------------------------


def test_every_member_is_recorded_and_a_refusing_member_does_not_stop_the_others(home: Path) -> None:
    csv_path, _messy, pack_path, stamps = _inputs(home)
    members = [
        _member(csv_path, stamps[0], stamps[-1]),
        # After the last bar: no candle falls inside this window.
        _member(csv_path, stamps[-1] + HOUR_MS, stamps[-1] + 2 * HOUR_MS),
        _member(csv_path, stamps[3], stamps[-3]),
    ]
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _batch(pack_path, members))

    body = _batch_body(app, csrf, session, job_id)
    batch = body["batch"]
    assert body["state"] == "succeeded"
    assert _statuses(batch) == ["ok", "refused", "ok"]
    _assert_scored(batch["members"][0], csv_path)
    _assert_scored(batch["members"][2], csv_path)

    refused = batch["members"][1]
    assert refused["code"] == "empty_dataset"
    assert refused["message"] == member_message("empty_dataset") == "No candles fall inside this window."
    assert refused["receipt"] is None and refused["coverage"] is None
    # Its run record names what it resolved: its own window and dataset, nothing guessed.
    assert refused["run"]["state"] == "failed" and refused["run"]["run_id"] is None
    assert refused["run"]["receipt_canonical_sha256"] is None
    assert (refused["run"]["inputs"]["from_ms"], refused["run"]["inputs"]["to_ms"]) == (
        members[1]["from_ms"],
        members[1]["to_ms"],
    )
    # Each member echoes its window and market, never its dataset path.
    for echoed, sent in zip(batch["members"], members, strict=True):
        assert {key: echoed[key] for key in ("venue", "pair", "timeframe", "from_ms", "to_ms")} == {
            key: sent[key] for key in ("venue", "pair", "timeframe", "from_ms", "to_ms")
        }
        assert echoed["dataset_id"] is None

    # The job: one job, finished progress, no single stored result.
    _s, snap = _get_job(app, csrf, session, job_id)
    assert set(snap) == JOBV1_KEYS
    assert snap["kind"] == "research.batch" and snap["error"] is None
    assert snap["progress"] == {"done": 3, "total": 3, "unit": "member"}
    assert snap["result_ref"] == f"batch:batch:{job_id}"
    status, result = _get(app, f"/api/v1/jobs/{job_id}/result", _read_headers(csrf, session))
    assert (status, result) == (404, {"code": "result_unavailable"})

    # The batch file is the route's batch, outside research-jobs/.
    assert _batch_file(home, job_id) == batch
    assert sorted(p.name for p in (home / "research-jobs").iterdir()) == [f"{job_id}.json"]
    job_file = _job_file(home, job_id)
    assert set(job_file) == JOB_FILE_KEYS and job_file["result"] is None and job_file["coverage"] is None
    for side_car in ("research-fills", "research-costs", "research-analytics"):
        assert not (home / side_car / f"{job_id}.json").exists()


def test_member_run_records_name_their_own_inputs_and_match_a_single_backtest_of_them(home: Path) -> None:
    csv_path, messy, pack_path, stamps = _inputs(home)
    members = [
        _member(csv_path, stamps[0], stamps[11]),
        _member(messy, stamps[0], stamps[-1]),
        _member(csv_path, stamps[6], stamps[-1]),
    ]
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    batch = _batch_body(app, csrf, session, _run(app, csrf, session, _batch(pack_path, members)))["batch"]
    assert _statuses(batch) == ["ok", "ok", "ok"]

    run_ids = []
    for member, sent in zip(batch["members"], members, strict=True):
        _assert_scored(member, Path(sent["dataset_csv"]))
        # The same inputs as a single backtest name the same run and the same receipt.
        single_id = _run(app, csrf, session, _single(pack_path, sent))
        single = _run_record(app, csrf, session, single_id)["run"]
        assert member["run"] == single
        _s, stored = _get(app, f"/api/v1/jobs/{single_id}/result", _read_headers(csrf, session))
        assert member["receipt"] == stored["legacy_receipt"]
        run_ids.append(member["run"]["run_id"])
    assert len(set(run_ids)) == len(members)


def test_a_revision_batch_echoes_the_revision_in_every_member(home: Path) -> None:
    pack = _pack(strategy_id="synthetic-batch-revision")
    revision_id = StrategyDraftService(home=home).create(pack)["revision_id"]
    csv_path = _write_csv(home / "inputs", "candles.csv")
    members = [_member(csv_path, 0, 5 * HOUR_MS), _member(csv_path, HOUR_MS, 4 * HOUR_MS)]
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _batch(None, members, revision_id=revision_id))

    batch = _batch_body(app, csrf, session, job_id)["batch"]
    assert _statuses(batch) == ["ok", "ok"]
    for member in batch["members"]:
        assert member["run"]["request"] == {"revision_id": revision_id, "strategy_id": "synthetic-batch-revision"}
        assert member["run"]["inputs"]["pack_sha256"] == member["receipt"]["pack_sha256"]
    # The batch job's own record names no single run.
    record = _run_record(app, csrf, session, job_id)["run"]
    assert record["request"]["revision_id"] == revision_id and record["run_id"] is None


def test_the_batch_holdout_reaches_every_member_and_a_late_refusal_keeps_its_coverage(home: Path) -> None:
    csv_path, _messy, pack_path, stamps = _inputs(home)
    members = [_member(csv_path, stamps[0], stamps[10]), _member(csv_path, stamps[15], stamps[22])]
    payload = _batch(pack_path, members, holdout_from_ms=stamps[20], holdout_to_ms=stamps[23])
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    batch = _batch_body(app, csrf, session, _run(app, csrf, session, payload))["batch"]

    assert _statuses(batch) == ["ok", "refused"]
    refused = batch["members"][1]
    assert refused["code"] == "holdout_overlap"
    assert refused["message"] == "This window overlaps the holdout."
    # It refused after its window resolved, so its coverage is kept.
    assert set(refused["coverage"]) == COVERAGE_KEYS
    assert (refused["coverage"]["first_bar_ms"], refused["coverage"]["last_bar_ms"]) == (stamps[15], stamps[22])
    for member in batch["members"]:
        inputs = member["run"]["inputs"]
        assert (inputs["holdout_from_ms"], inputs["holdout_to_ms"]) == (stamps[20], stamps[23])


def test_batch_members_count_toward_variants_tried(home: Path) -> None:
    csv_path, _messy, pack_path, stamps = _inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    _run(app, csrf, session, _batch(pack_path, [_member(csv_path, stamps[0], stamps[-1])]))

    # Another variant of the same strategy, alone, on the same data.
    variant = json.loads(pack_path.read_text(encoding="utf-8"))
    variant["indicators"]["sma2"]["len"] = 3
    variant_path = pack_path.with_name("sma_cross_len3.json")
    variant_path.write_text(json.dumps(variant), encoding="utf-8")
    single_id = _run(app, csrf, session, _single(variant_path, _member(csv_path, stamps[0], stamps[-1])))

    assert _run_record(app, csrf, session, single_id)["variants_tried"] == 2
    # A restart reads the batch's members back from its file.
    assert JobManager(home=home).run_for(single_id)["variants_tried"] == 2


# ---------------------------------------------------------------------------
# 2. Determinism: a single backtest is byte-identical to main's
# ---------------------------------------------------------------------------


# Canonical sha256 (sorted keys, no spaces) of a single research.backtest's
# ``ResearchResult.detail`` and of its stored job result ``{legacy_receipt,
# trace}``, for the fixture cases of ``tests/test_research_coverage_manifest``
# (fee 10 bps, slippage 20 bps, engine version pinned). Computed by running
# main's code, before batches existed, and this code on the same inputs: the
# two agreed byte for byte, as did the receipt digests pinned there.
PINNED_DETAIL_DIGESTS = {
    "full": "a2f43456fe533555f997694937b77cf240ee4986af2fc0177e5f9499b9dfd22f",
    "window": "e6c4bada9c3b93ecf972ae80a0045b805ecaecb6d0edf433e1b7ed9cda96faa9",
    "messy": "70e2bf990edf23540113565222e145da08569af84b1c418ff63340b22e6af227",
}
PINNED_STORED_RESULT_DIGESTS = {
    "full": "ca3eeb8d23efb8eb3e8f14d9688190f5ca87b530ce340e7485c2faf382d0b8b6",
    "window": "ad9f328eb95e6186f791348cc8837ba75f203ba8ee6d822e7fe531097c07dc40",
    "messy": "f8f8989a187683d559ce3b809d29378d145dcfa6e88c6843eb56547621da5ab1",
}


def test_single_backtests_stay_byte_identical_and_batch_members_score_the_same_bytes(home: Path, monkeypatch) -> None:
    monkeypatch.setattr(receipt_module, "ENGINE_VERSION", PINNED_ENGINE_VERSION)
    # The service path: the receipt and detail shapes and the receipt digests computed on main.
    _assert_pinned_receipts(home)
    cases = _determinism_cases(home)
    service = ResearchService(home)
    for name, request in cases.items():
        assert receipt_canonical_sha256(service.run(request).detail) == PINNED_DETAIL_DIGESTS[name], name

    csv_path, messy, pack_path, stamps = _inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)

    # The web research.backtest path: the job, its stored result and its job file, as on main.
    for name, request in cases.items():
        single = {
            "kind": "research.backtest",
            "correlation_id": "determinism",
            "pack_path": str(request.pack_path),
            "dataset_csv": str(request.dataset_csv),
            "venue": "kraken",
            "fee_bps": 10,
            "slippage_bps": 20,
        }
        if request.from_ms is not None:
            single.update(from_ms=request.from_ms, to_ms=request.to_ms)
        single_id = _run(app, csrf, session, single)
        _s, snap = _get_job(app, csrf, session, single_id)
        assert set(snap) == JOBV1_KEYS
        assert snap["kind"] == "research.backtest" and snap["result_ref"] == f"backtest:determinism:{single_id}"
        assert snap["progress"] == {"done": 6, "total": 6, "unit": "phase"}
        status, stored = _get(app, f"/api/v1/jobs/{single_id}/result", _read_headers(csrf, session))
        assert status == 200 and set(stored) == {"legacy_receipt", "trace"}
        assert set(stored["legacy_receipt"]) == RECEIPT_KEYS
        assert receipt_canonical_sha256(stored["legacy_receipt"]) == PINNED_RECEIPT_DIGESTS[name], name
        assert receipt_canonical_sha256(stored) == PINNED_STORED_RESULT_DIGESTS[name], name
        job_file = _job_file(home, single_id)
        assert set(job_file) == JOB_FILE_KEYS and job_file["result"] == stored
        assert job_file["run"]["receipt_canonical_sha256"] == PINNED_RECEIPT_DIGESTS[name], name
    assert not (home / "research-batches").exists()

    # A batch member over the same window scores the same bytes.
    members = [
        _member(csv_path, stamps[0], stamps[-1]),
        _member(csv_path, stamps[3], stamps[-3]),
        _member(messy, stamps[0], stamps[-1]),
    ]
    batch = _batch_body(app, csrf, session, _run(app, csrf, session, _batch(pack_path, members)))["batch"]
    digests = [receipt_canonical_sha256(member["receipt"]) for member in batch["members"]]
    assert digests == [PINNED_RECEIPT_DIGESTS[name] for name in ("full", "window", "messy")]
    assert [member["run"]["receipt_canonical_sha256"] for member in batch["members"]] == digests


# ---------------------------------------------------------------------------
# 3. Cancel and progress between members
# ---------------------------------------------------------------------------


def test_a_cancel_stops_before_the_next_member_and_keeps_the_members_done(home: Path, monkeypatch) -> None:
    csv_path, _messy, pack_path, stamps = _inputs(home)
    members = [
        _member(csv_path, stamps[0], stamps[7]),
        _member(csv_path, stamps[8], stamps[15]),
        _member(csv_path, stamps[16], stamps[23]),
    ]
    entered, release, started = _hold_member(monkeypatch, stamps[8])
    backtests: list[int] = []
    real_backtest = Backtester.run

    def counting_backtest(self, *args, **kwargs):
        backtests.append(1)
        return real_backtest(self, *args, **kwargs)

    monkeypatch.setattr(Backtester, "run", counting_backtest)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    try:
        status, job = _submit_job(app, csrf, session, _batch(pack_path, members))
        assert status == 200, job
        job_id = job["id"]
        assert entered.wait(10)
        backtests_before_cancel = len(backtests)

        # Mid-batch: the first member is on record, the one in flight is not yet.
        body = _batch_body(app, csrf, session, job_id)
        assert body["state"] == "running"
        assert _statuses(body["batch"]) == ["ok", "not_run", "not_run"]
        assert _get_job(app, csrf, session, job_id)[1]["progress"] == {"done": 1, "total": 3, "unit": "member"}

        status, cancelling = _cancel_job(app, csrf, session, job_id)
        assert status == 200 and cancelling["state"] == "cancelling", cancelling
    finally:
        release.set()
    final = _wait_terminal(app, csrf, session, job_id)

    # The member in flight stopped at its next phase boundary (M29.4's
    # checkpoint), before its backtest ran; the next one never started.
    assert started == [stamps[0], stamps[8]]
    assert backtests_before_cancel > 0 and len(backtests) == backtests_before_cancel
    assert final["state"] == "cancelled"
    assert final["result_ref"] is None and final["error"] is None
    # Progress stopped where the cancel found it.
    assert final["progress"] == {"done": 1, "total": 3, "unit": "member"}
    status, result = _get(app, f"/api/v1/jobs/{job_id}/result", _read_headers(csrf, session))
    assert (status, result) == (404, {"code": "result_unavailable"})

    body = _batch_body(app, csrf, session, job_id)
    assert body["state"] == "cancelled"
    assert _statuses(body["batch"]) == ["ok", "refused", "not_run"]
    # The member done before the cancel stays on record.
    _assert_scored(body["batch"]["members"][0], csv_path)
    # The member in flight keeps no result, as a single cancelled job keeps none,
    # but stays on record with what it resolved and its window's coverage.
    cut = body["batch"]["members"][1]
    assert (cut["code"], cut["message"], cut["receipt"]) == (
        "cancelled",
        "The batch was cancelled before this member's result was kept.",
        None,
    )
    assert cut["run"]["state"] == "cancelled" and cut["run"]["receipt_canonical_sha256"] is None
    assert SHA256.fullmatch(cut["run"]["run_id"]), cut["run"]
    assert (cut["run"]["inputs"]["from_ms"], cut["run"]["inputs"]["to_ms"]) == (stamps[8], stamps[15])
    assert set(cut["coverage"]) == COVERAGE_KEYS
    unrun = body["batch"]["members"][2]
    assert (unrun["code"], unrun["message"], unrun["receipt"], unrun["run"], unrun["coverage"]) == (
        None,
        None,
        None,
        None,
        None,
    )
    assert _run_record(app, csrf, session, job_id)["run"]["state"] == "cancelled"


def test_a_batch_cancelled_while_queued_lists_every_member_as_not_run(home: Path, monkeypatch) -> None:
    csv_path, _messy, pack_path, stamps = _inputs(home)
    entered, release, _started = _hold_member(monkeypatch, stamps[1])
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    try:
        # A single backtest whose window starts at stamps[1] holds the worker.
        status, first = _submit_job(app, csrf, session, _single(pack_path, _member(csv_path, stamps[1], stamps[-1])))
        assert status == 200 and entered.wait(10), first
        members = [_member(csv_path, stamps[0], stamps[5]), _member(csv_path, stamps[6], stamps[11])]
        status, queued = _submit_job(app, csrf, session, _batch(pack_path, members))
        assert status == 200 and queued["state"] == "queued", queued
        assert _batch_body(app, csrf, session, queued["id"])["state"] == "queued"
        status, cancelled = _cancel_job(app, csrf, session, queued["id"])
        assert status == 200 and cancelled["state"] == "cancelled", cancelled
    finally:
        release.set()
    _wait_terminal(app, csrf, session, first["id"])

    body = _batch_body(app, csrf, session, queued["id"])
    assert body["state"] == "cancelled"
    assert _statuses(body["batch"]) == ["not_run", "not_run"]
    assert [(m["from_ms"], m["to_ms"]) for m in body["batch"]["members"]] == [
        (stamps[0], stamps[5]),
        (stamps[6], stamps[11]),
    ]


def test_progress_counts_members_never_runs_backward_and_finishes_when_the_batch_is_stored(
    home: Path, monkeypatch
) -> None:
    csv_path, _messy, pack_path, stamps = _inputs(home)
    events: list[tuple] = []
    real = jobs_module.atomic_write

    def spy(path, data, *args, **kwargs):
        parent = Path(path).parent.name
        if parent == "research-jobs":
            job = json.loads(data)["job"]
            events.append(("job", job["state"], job["progress"]))
        elif parent == "research-batches":
            events.append(("batch", [m["status"] for m in json.loads(data)["members"]]))
        return real(path, data, *args, **kwargs)

    monkeypatch.setattr(jobs_module, "atomic_write", spy)
    members = [_member(csv_path, stamps[0], stamps[7]), _member(csv_path, stamps[8], stamps[15])]
    members.append(_member(csv_path, stamps[-1] + HOUR_MS, stamps[-1] + 2 * HOUR_MS))
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    _run(app, csrf, session, _batch(pack_path, members))

    def member(done: int) -> dict:
        return {"done": done, "total": 3, "unit": "member"}

    assert events == [
        ("job", "running", None),
        # Every member is listed from the submit on.
        ("batch", ["not_run", "not_run", "not_run"]),
        ("job", "running", member(0)),
        ("batch", ["ok", "not_run", "not_run"]),
        ("job", "running", member(1)),
        ("batch", ["ok", "ok", "not_run"]),
        ("job", "running", member(2)),
        # The refusing member is recorded before the job reads succeeded.
        ("batch", ["ok", "ok", "refused"]),
        ("job", "succeeded", member(3)),
    ]


def test_a_restart_mid_batch_loads_the_members_done_and_reads_interrupted(home: Path, monkeypatch) -> None:
    csv_path, _messy, pack_path, stamps = _inputs(home)
    members = [
        _member(csv_path, stamps[0], stamps[7]),
        _member(csv_path, stamps[8], stamps[15]),
        _member(csv_path, stamps[16], stamps[23]),
    ]
    entered, release, _started = _hold_member(monkeypatch, stamps[8])
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    original = app.state.krellbot.jobs
    try:
        status, job = _submit_job(app, csrf, session, _batch(pack_path, members))
        assert status == 200 and entered.wait(10), job
        job_id = job["id"]

        # The workstation restarts while the second member is in flight.
        restored = JobManager(home=home, runner=lambda _req: pytest.fail("a restored job must never run"))
        snap = restored.get(job_id)
        assert snap.state == "interrupted"
        assert snap.error["code"] == "interrupted"
        assert snap.progress == {"done": 1, "total": 3, "unit": "member"}
        assert restored.result_for(job_id) is None
        assert restored._worker is None

        loaded = restored.batch_for(job_id)
        assert loaded["state"] == "interrupted"
        assert _statuses(loaded["batch"]) == ["ok", "not_run", "not_run"]
        _assert_scored(loaded["batch"]["members"][0], csv_path)
        assert restored._jobs[job_id].member_runs == [loaded["batch"]["members"][0]["run"]]

        # A restarted app serves the same batch through the route.
        again = _build_app(home)
        csrf2, session2 = _bootstrap_session(again)
        body = _batch_body(again, csrf2, session2, job_id)
        assert body["state"] == "interrupted"
        assert body["batch"] == loaded["batch"]
        # Stop the first workstation's run before its next member.
        original.cancel(job_id)
    finally:
        release.set()
    deadline = time.monotonic() + 10
    while original.get(job_id).state not in jobs_module.JOB_STATES_TERMINAL:
        assert time.monotonic() < deadline
        time.sleep(0.01)


# ---------------------------------------------------------------------------
# 3b. The holdout lock (M29.6): every member meets it, and locks it, as a single run does
# ---------------------------------------------------------------------------

SMA_CROSS_KEY = ("sma-cross", "kraken", "SUIUSD", "1h")


def _locks(home: Path) -> list:
    return holdout_locks_for_strategy(home, "sma-cross")


def test_batch_members_lock_their_holdout_and_meet_the_lock_as_single_runs_do(home: Path) -> None:
    csv_path, _messy, pack_path, stamps = _inputs(home)
    holdout = {"holdout_from_ms": stamps[20], "holdout_to_ms": stamps[23]}
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)

    # A member that scores with holdout bounds locks its key, as a single job does.
    first_id = _run(app, csrf, session, _batch(pack_path, [_member(csv_path, stamps[0], stamps[10])], **holdout))
    first = _batch_body(app, csrf, session, first_id)["batch"]["members"][0]
    assert first["status"] == "ok"
    [lock] = _locks(home)
    assert (lock.key.strategy_id, lock.key.venue, lock.key.pair, lock.key.tf) == SMA_CROSS_KEY
    assert (lock.holdout_from_ms, lock.holdout_to_ms) == (stamps[20], stamps[23])
    assert (lock.locked_by_job_id, lock.locked_by_run_id) == (first_id, first["run"]["run_id"])
    assert lock.reveal_count == 0
    status, served = _get(app, "/api/v1/research/holdout-locks/sma-cross", _read_headers(csrf, session))
    assert status == 200 and [row["locked_by_job_id"] for row in served["locks"]] == [first_id]

    # A later batch that sends no holdout still meets the lock, member by member.
    members = [_member(csv_path, stamps[0], stamps[10]), _member(csv_path, stamps[15], stamps[22])]
    later = _batch_body(app, csrf, session, _run(app, csrf, session, _batch(pack_path, members)))["batch"]
    assert _statuses(later) == ["ok", "refused"]
    assert later["members"][1]["code"] == "holdout_overlap"
    assert later["members"][1]["message"] == member_message("holdout_overlap")
    # A single backtest of that window is refused with the same code.
    single_id = _run(app, csrf, session, _single(pack_path, members[1]), expect="failed")
    assert _get_job(app, csrf, session, single_id)[1]["error"]["code"] == "holdout_overlap"

    # Other declared bounds refuse the member, and the stored lock is unchanged.
    moved = _batch(
        pack_path,
        [_member(csv_path, stamps[0], stamps[5])],
        holdout_from_ms=stamps[18],
        holdout_to_ms=stamps[23],
    )
    changed = _batch_body(app, csrf, session, _run(app, csrf, session, moved))["batch"]["members"][0]
    assert (changed["status"], changed["code"]) == ("refused", "holdout_lock_changed")
    assert changed["message"] == member_message("holdout_lock_changed")
    assert [stored.lock_sha256 for stored in _locks(home)] == [lock.lock_sha256]


def test_a_member_whose_holdout_lock_cannot_be_saved_keeps_no_result_and_the_next_member_runs(
    home: Path, monkeypatch
) -> None:
    csv_path, _messy, pack_path, stamps = _inputs(home)

    def unwritable(*_args, **_kwargs):
        raise OSError("disk full under /secret/home")

    monkeypatch.setattr(jobs_module, "record_holdout_lock", unwritable)
    members = [_member(csv_path, stamps[0], stamps[10]), _member(csv_path, stamps[0], stamps[5])]
    payload = _batch(pack_path, members, holdout_from_ms=stamps[20], holdout_to_ms=stamps[23])
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, payload)

    batch = _batch_body(app, csrf, session, job_id)["batch"]
    assert _statuses(batch) == ["refused", "refused"]
    for member in batch["members"]:
        assert (member["code"], member["message"]) == (
            "holdout_lock_not_saved",
            member_message("holdout_lock_not_saved"),
        )
        # As for a single job: no result kept, no receipt digest, the window's coverage kept.
        assert member["receipt"] is None
        assert member["run"]["state"] == "failed" and member["run"]["receipt_canonical_sha256"] is None
        assert set(member["coverage"]) == COVERAGE_KEYS
    assert _locks(home) == []
    assert "secret" not in (home / "research-batches" / f"{job_id}.json").read_text(encoding="utf-8")


def test_a_member_cancelled_in_flight_writes_no_holdout_lock(home: Path, monkeypatch) -> None:
    csv_path, _messy, pack_path, stamps = _inputs(home)
    entered, release, started = _hold_member(monkeypatch, stamps[0])
    members = [_member(csv_path, stamps[0], stamps[10]), _member(csv_path, stamps[11], stamps[15])]
    payload = _batch(pack_path, members, holdout_from_ms=stamps[20], holdout_to_ms=stamps[23])
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    try:
        status, job = _submit_job(app, csrf, session, payload)
        assert status == 200 and entered.wait(10), job
        status, cancelling = _cancel_job(app, csrf, session, job["id"])
        assert status == 200 and cancelling["state"] == "cancelling", cancelling
    finally:
        release.set()
    assert _wait_terminal(app, csrf, session, job["id"])["state"] == "cancelled"

    batch = _batch_body(app, csrf, session, job["id"])["batch"]
    assert started == [stamps[0]]
    assert _statuses(batch) == ["refused", "not_run"]
    assert (batch["members"][0]["code"], batch["members"][0]["run"]["state"]) == ("cancelled", "cancelled")
    # Nothing reached the holdout store: no lock, no file.
    assert _locks(home) == []
    assert not holdout_locks_path(home).exists()


def test_a_store_held_by_another_process_stalls_no_job_read_while_a_member_waits_for_it(
    home: Path, monkeypatch
) -> None:
    """A member waits for the holdout store outside the job manager's lock, as a single job does (M29.6)."""

    csv_path, _messy, pack_path, stamps = _inputs(home)
    waiting = threading.Event()
    real_registry_lock = holdout_locks_module.registry_lock

    def noting_registry_lock(*args, **kwargs):
        waiting.set()
        return real_registry_lock(*args, **kwargs)

    monkeypatch.setattr(holdout_locks_module, "registry_lock", noting_registry_lock)
    members = [_member(csv_path, stamps[0], stamps[10]), _member(csv_path, stamps[0], stamps[5])]
    payload = _batch(pack_path, members, holdout_from_ms=stamps[20], holdout_to_ms=stamps[23])
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)

    # A wait no read should sit behind: job reads answer at once while member 1
    # waits for another Krellbot on this home, and the batch reads as running.
    monkeypatch.setattr(holdout_locks_module, "STORE_LOCK_TIMEOUT_S", 10.0)
    with _store_held_elsewhere(home) as holder:
        status, job = _submit_job(app, csrf, session, payload)
        assert status == 200, job
        assert waiting.wait(10)
        asked = time.monotonic()
        status, snap = _get_job(app, csrf, session, job["id"])
        listed, listing = _get(app, "/api/v1/jobs", _read_headers(csrf, session))
        answered_in = time.monotonic() - asked
        assert status == 200 and snap["state"] == "running"
        assert listed == 200 and job["id"] in [row["id"] for row in listing["jobs"]]
        assert answered_in < 5.0, answered_in
        assert _statuses(_batch_body(app, csrf, session, job["id"])["batch"]) == ["not_run", "not_run"]
        # Once the other process lets go, member 1 records its lock and member 2 runs.
        _let_go(holder)
        assert _wait_terminal(app, csrf, session, job["id"])["state"] == "succeeded"
    assert _statuses(_batch_body(app, csrf, session, job["id"])["batch"]) == ["ok", "ok"]
    [lock] = _locks(home)
    assert lock.locked_by_job_id == job["id"]
    before = holdout_locks_path(home).read_bytes()

    # A wait that runs out refuses each member in fixed words and writes nothing.
    monkeypatch.setattr(holdout_locks_module, "STORE_LOCK_TIMEOUT_S", 0.2)
    with _store_held_elsewhere(home):
        timed_out = _run(app, csrf, session, payload)
    batch = _batch_body(app, csrf, session, timed_out)["batch"]
    assert [m["code"] for m in batch["members"]] == ["holdout_lock_not_saved", "holdout_lock_not_saved"]
    # Member 2 still ran after member 1 was refused: it resolved its window.
    assert set(batch["members"][1]["coverage"]) == COVERAGE_KEYS
    assert holdout_locks_path(home).read_bytes() == before


# ---------------------------------------------------------------------------
# 4. A malformed batch is refused before any job exists
# ---------------------------------------------------------------------------


def _malformed_cases(csv_path: Path) -> dict[str, dict]:
    good = _member(csv_path, 0, HOUR_MS)

    def without(key: str) -> dict:
        return {k: v for k, v in good.items() if k != key}

    return {
        "no members key": {"members": None},
        "no members": {"members": []},
        "nine members": {"members": [good] * (MAX_BATCH_MEMBERS + 1)},
        "members not a list": {"members": {"0": good}},
        "a member not an object": {"members": [good, "member"]},
        "missing dataset": {"members": [without("dataset_csv")]},
        "missing from_ms": {"members": [without("from_ms")]},
        "missing to_ms": {"members": [without("to_ms")]},
        "missing venue": {"members": [without("venue")]},
        "missing pair": {"members": [without("pair")]},
        "missing timeframe": {"members": [without("timeframe")]},
        "two datasets": {"members": [{**good, "dataset_id": "fixture"}]},
        "empty dataset path": {"members": [{**good, "dataset_csv": ""}]},
        "from after to": {"members": [good, _member(csv_path, 2 * HOUR_MS, HOUR_MS)]},
        "venue outside the whitelist": {"members": [{**good, "venue": "binance"}]},
        "venue in other case": {"members": [{**good, "venue": "Kraken"}]},
        "from_ms as text": {"members": [{**good, "from_ms": "0"}]},
        "to_ms as a bool": {"members": [{**good, "to_ms": True}]},
        "from_ms as a float": {"members": [{**good, "from_ms": 0.5}]},
        "from_ms below zero": {"members": [{**good, "from_ms": -1}]},
        "to_ms past what the screen can show": {"members": [{**good, "to_ms": 2**53}]},
        "from_ms far past it": {"members": [{**good, "from_ms": 10**30, "to_ms": 10**30}]},
        "empty pair": {"members": [{**good, "pair": ""}]},
        "timeframe not text": {"members": [{**good, "timeframe": 1}]},
        "unknown member field": {"members": [{**good, "fee_bps": 99}]},
        "dataset at the top": {"members": [good], "dataset_csv": str(csv_path)},
        "window at the top": {"members": [good], "from_ms": 0},
        "market at the top": {"members": [good], "venue": "kraken"},
        "a window pin": {"members": [good], "pin_id": "batch-pin"},
        "a confirmation run": {"members": [good], "confirmation": True},
        "no strategy": {"members": [good], "pack_path": None},
        "an empty pack path": {"members": [good], "pack_path": ""},
        "a revision that is not text": {"members": [good], "pack_path": None, "revision_id": 7},
    }


@pytest.mark.parametrize("case", list(_malformed_cases(Path("x.csv"))))
def test_a_malformed_batch_is_refused_with_400_before_any_job_exists(home: Path, case: str) -> None:
    csv_path = home / "inputs" / "never-read.csv"
    overrides = _malformed_cases(csv_path)[case]
    payload = {"kind": "research.batch", "correlation_id": "malformed", "pack_path": str(home / "pack.json")}
    payload.update(overrides)
    if payload["members"] is None:
        del payload["members"]
    app = _build_app(home, runner=lambda _req: pytest.fail("a refused batch must never run"))
    csrf, session = _bootstrap_session(app)

    status, body = _submit_job(app, csrf, session, payload)

    assert status == 400, body
    assert set(body) == {"schema_version", "code", "message"}
    assert body["schema_version"] == "1" and body["code"] == "invalid_batch"
    assert body["message"] in {
        research_batch.MEMBERS_COUNT_MESSAGE,
        research_batch.TOP_LEVEL_MEMBER_FIELD_MESSAGE,
        research_batch.BATCH_PIN_MESSAGE,
        research_batch.CONFIRMATION_MESSAGE,
        research_batch.STRATEGY_MESSAGE,
    } or body["message"].startswith("Member ")
    # Fixed words: never a path or value the request sent.
    assert str(home) not in body["message"]
    assert "binance" not in body["message"] and "Kraken" not in body["message"]
    status, listing = _get(app, "/api/v1/jobs", _read_headers(csrf, session))
    assert status == 200 and listing["jobs"] == []
    assert not (home / "research-jobs").exists() or list((home / "research-jobs").iterdir()) == []
    assert not (home / "research-batches").exists()


def test_the_refusals_name_the_member_and_the_field(home: Path) -> None:
    csv_path = home / "never-read.csv"
    pack_path = home / "never-read.json"
    good = _member(csv_path, 0, HOUR_MS)
    cases = [
        (_batch(pack_path, []), "A batch needs a members list of 1 to 8 windows."),
        (
            _batch(pack_path, [good, {k: v for k, v in good.items() if k != "pair"}]),
            "Member 2 is missing pair.",
        ),
        (
            _batch(pack_path, [good, good, _member(csv_path, 5, 4)]),
            "Member 3 starts after it ends: from_ms is later than to_ms.",
        ),
        (_batch(pack_path, [{**good, "venue": "binance"}]), "Member 1 venue must be kraken or coinbase."),
        (
            _batch(pack_path, [good, _member(csv_path, 0, 2**53)]),
            "Member 2 to_ms must be from 0 to 9007199254740991 milliseconds.",
        ),
        (_batch(None, [good]), "A batch runs one strategy: give a pack_path or a revision_id, not both."),
        (
            _batch(pack_path, [good], confirmation=True),
            (
                "A batch cannot be a confirmation run. Score a locked holdout in a single run from Research, "
                "which records it as a reveal."
            ),
        ),
    ]
    app = _build_app(home, runner=lambda _req: pytest.fail("a refused batch must never run"))
    csrf, session = _bootstrap_session(app)
    for payload, message in cases:
        status, body = _submit_job(app, csrf, session, payload)
        assert (status, body) == (400, {"schema_version": "1", "code": "invalid_batch", "message": message})
    # Both sources at once keep the research route's own refusal.
    status, body = _submit_job(app, csrf, session, _batch(pack_path, [good], revision_id="rev-1"))
    assert (status, body["code"]) == (400, "ambiguous_pack_source")


def test_eight_members_and_a_single_bar_window_are_accepted(home: Path) -> None:
    csv_path = home / "never-read.csv"
    members = [_member(csv_path, n * HOUR_MS, n * HOUR_MS) for n in range(MAX_BATCH_MEMBERS)]
    app = _build_app(home, runner=lambda _req: {"ok": True, "result_ref": "synthetic"})
    csrf, session = _bootstrap_session(app)
    # ``confirmation: false`` is no confirmation run.
    status, job = _submit_job(app, csrf, session, _batch(None, members, revision_id="rev-1", confirmation=False))
    assert status == 200 and job["kind"] == "research.batch", job
    # The widest window the screen can show exactly is a window too.
    widest = _batch(None, [_member(csv_path, 0, 2**53 - 1)], revision_id="rev-1")
    status, job = _submit_job(app, csrf, session, widest)
    assert status == 200, job


def test_a_batch_is_one_job_and_the_queue_limits_are_unchanged(home: Path) -> None:
    release = threading.Event()
    started = threading.Event()

    def runner(_request: dict) -> dict:
        started.set()
        release.wait(10)
        return {"ok": True, "result_ref": "synthetic"}

    csv_path = home / "never-read.csv"
    pack_path = home / "never-read.json"
    eight = [_member(csv_path, n * HOUR_MS, (n + 1) * HOUR_MS) for n in range(MAX_BATCH_MEMBERS)]
    app = _build_app(home, runner=runner)
    csrf, session = _bootstrap_session(app)
    try:
        status, first = _submit_job(app, csrf, session, {"correlation_id": "running"})
        assert status == 200 and started.wait(5), first
        for n in range(MAX_QUEUED_JOBS - 1):
            assert _submit_job(app, csrf, session, {"correlation_id": f"queued-{n}"})[0] == 200
        # Eight members take the one queue slot left.
        status, batch = _submit_job(app, csrf, session, _batch(pack_path, eight))
        assert status == 200 and batch["state"] == "queued", batch
        status, full = _submit_job(app, csrf, session, _batch(pack_path, eight[:1]))
        assert status == 429 and full["code"] == "queue_full", full
        _s, listing = _get(app, "/api/v1/jobs", _read_headers(csrf, session))
        assert len(listing["jobs"]) == 1 + MAX_QUEUED_JOBS
    finally:
        release.set()


# ---------------------------------------------------------------------------
# 5. The route: read gate, 404s, no path in any response
# ---------------------------------------------------------------------------


def test_the_batch_route_keeps_the_read_gate_and_answers_unknown_and_other_jobs_plainly(home: Path) -> None:
    csv_path, _messy, pack_path, stamps = _inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    batch_id = _run(app, csrf, session, _batch(pack_path, [_member(csv_path, stamps[0], stamps[5])]))
    path = f"/api/v1/jobs/{batch_id}/batch"
    assert _get(app, path, _read_headers(csrf, session))[0] == 200

    no_session = [("Host", f"127.0.0.1:{TEST_PORT}"), ("Origin", f"http://127.0.0.1:{TEST_PORT}")]
    assert _get(app, path, no_session) == (403, {"detail": "session required"})
    assert _get(app, path, no_session + [("Cookie", "krellbot_session=invented")]) == (
        403,
        {"detail": "session required"},
    )
    foreign_origin = [
        ("Host", f"127.0.0.1:{TEST_PORT}"),
        ("Origin", "http://evil.example"),
        ("Cookie", f"krellbot_session={session}"),
    ]
    assert _get(app, path, foreign_origin)[0] == 403
    assert _get(app, path, [("Host", "evil.example"), ("Cookie", f"krellbot_session={session}")])[0] == 403
    # Read-only.
    status, _h, _b, _c = asgi_call(app, method="POST", path=path, headers=_read_headers(csrf, session))
    assert status == 405

    headers = _read_headers(csrf, session)
    for unknown in ("no-such-job", "..", "%2e%2e", f"{batch_id}x"):
        assert _get(app, f"/api/v1/jobs/{unknown}/batch", headers) == (
            404,
            {"code": "not_found", "message": "job not found"},
        )
    single_id = _run(app, csrf, session, _single(pack_path, _member(csv_path, stamps[0], stamps[5])))
    assert _get(app, f"/api/v1/jobs/{single_id}/batch", headers) == (
        404,
        {"code": "not_a_batch", "message": "This job is not a batch."},
    )
    # A batch file that is gone reads unavailable, never a guess.
    (home / "research-batches" / f"{batch_id}.json").unlink()
    assert _get(app, path, headers) == (
        404,
        {"code": "batch_unavailable", "message": "This batch has no recorded members."},
    )


def test_no_response_or_batch_file_names_a_filesystem_path(home: Path) -> None:
    csv_path, _messy, pack_path, stamps = _inputs(home)
    (home / "datasets.json").write_text(json.dumps({"fixture": str(csv_path)}), encoding="utf-8")
    missing = home / "inputs" / "missing.csv"
    members = [
        _member(csv_path, stamps[0], stamps[-1]),
        # The service's own words for these name the path; the batch never does.
        _member(missing, stamps[0], stamps[-1]),
        {
            **{k: v for k, v in _member(csv_path, stamps[0], stamps[-1]).items() if k != "dataset_csv"},
            "dataset_id": "fixture",
        },
        {
            **{k: v for k, v in _member(csv_path, stamps[0], stamps[-1]).items() if k != "dataset_csv"},
            "dataset_id": "absent",
        },
    ]
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    status, submitted = _submit_job(app, csrf, session, _batch(pack_path, members))
    assert status == 200, submitted
    job_id = submitted["id"]
    _wait_terminal(app, csrf, session, job_id)
    no_pack_id = _run(app, csrf, session, _batch(home / "inputs" / "no-pack.json", members[:1]))

    batch = _batch_body(app, csrf, session, job_id)["batch"]
    assert _statuses(batch) == ["ok", "refused", "ok", "refused"]
    assert [m["code"] for m in batch["members"]] == [None, "invalid_dataset", None, "invalid_dataset"]
    assert batch["members"][1]["message"] == "The dataset could not be found or read."
    assert [m["dataset_id"] for m in batch["members"]] == [None, None, "fixture", "absent"]
    # Each member's run record names its own inputs only: a member whose dataset
    # is missing names no data, never the member's before it.
    manifests = [m["run"]["inputs"]["data_manifest_sha256"] for m in batch["members"]]
    assert SHA256.fullmatch(manifests[0]) and SHA256.fullmatch(manifests[2]), manifests
    assert manifests[1] is None and manifests[3] is None, manifests
    no_pack = _batch_body(app, csrf, session, no_pack_id)["batch"]["members"][0]
    assert (no_pack["code"], no_pack["message"]) == ("missing_pack", "The strategy's pack file was not found.")

    for jid in (job_id, no_pack_id):
        responses = [
            json.dumps(submitted),
            _get_text(app, f"/api/v1/jobs/{jid}", csrf, session),
            _get_text(app, f"/api/v1/jobs/{jid}/batch", csrf, session),
            _get_text(app, f"/api/v1/jobs/{jid}/run", csrf, session),
            _get_text(app, "/api/v1/jobs", csrf, session),
            (home / "research-batches" / f"{jid}.json").read_text(encoding="utf-8"),
        ]
        for text in responses:
            assert str(home) not in text
            assert "Traceback" not in text and "Error" not in text


# ---------------------------------------------------------------------------
# 6. The batch runner: order, fresh requests, closed failures
# ---------------------------------------------------------------------------


def test_run_batch_gives_each_member_a_fresh_request_and_records_a_raising_member() -> None:
    payload = {
        "kind": "research.batch",
        "pack_path": "pack.json",
        "nodes": [{"id": "n1"}],
        "fee_bps": 10,
        "holdout_from_ms": 900,
        "holdout_to_ms": 999,
        "pin_id": None,
        "correlation_id": "never-a-member-field",
        "members": [
            {"dataset_csv": "a.csv", "from_ms": 0, "to_ms": 10, "venue": "kraken", "pair": "SUIUSD", "timeframe": "1h"},
            {"dataset_id": "b", "from_ms": 20, "to_ms": 30, "venue": "coinbase", "pair": "BTCUSD", "timeframe": "4h"},
            {
                "dataset_csv": "c.csv",
                "from_ms": 40,
                "to_ms": 50,
                "venue": "kraken",
                "pair": "SUIUSD",
                "timeframe": "1h",
            },
        ],
    }
    seen: list[dict] = []
    reports: list[tuple[int, int]] = []

    def run_member(request: dict) -> MemberOutcome:
        seen.append(request)
        if request["from_ms"] == 20:
            raise RuntimeError("/secret/path exploded")
        return MemberOutcome(ok=True, receipt={"from": request["from_ms"]}, run={"run_id": None})

    batch = run_batch(payload, job_id="job-1", run_member=run_member, report=lambda d, t: reports.append((d, t)))

    shared = {
        "pack_path": "pack.json",
        "nodes": [{"id": "n1"}],
        "fee_bps": 10,
        "holdout_from_ms": 900,
        "holdout_to_ms": 999,
    }
    assert seen == [{**shared, **member} for member in payload["members"]]
    assert len({id(request) for request in seen}) == 3
    assert reports == [(0, 3), (1, 3), (2, 3)]
    assert batch.stopped is False
    members = batch.document["members"]
    assert [m["status"] for m in members] == ["ok", "refused", "ok"]
    assert (members[1]["code"], members[1]["message"]) == ("job_failed", "This member failed to run.")
    assert "secret" not in json.dumps(batch.document)


def test_run_batch_stops_before_the_next_member_once_a_stop_is_requested() -> None:
    payload = {
        "revision_id": "rev-1",
        "members": [
            {"dataset_id": "a", "from_ms": n, "to_ms": n, "venue": "kraken", "pair": "SUIUSD", "timeframe": "1h"}
            for n in range(4)
        ],
    }
    ran: list[int] = []
    recorded: list[int] = []

    def run_member(request: dict) -> MemberOutcome:
        ran.append(request["from_ms"])
        return MemberOutcome(ok=False, code="gapped_data")

    batch = run_batch(
        payload,
        job_id="job-2",
        run_member=run_member,
        stop_requested=lambda: len(ran) == 2,
        on_member=lambda _doc, index: recorded.append(index),
    )

    assert batch.stopped is True
    assert ran == [0, 1] and recorded == [0, 1]
    assert [m["status"] for m in batch.document["members"]] == ["refused", "refused", "not_run", "not_run"]
    assert batch.document["members"][0]["message"] == "The data for this window has gaps."
    with pytest.raises(ValueError):
        run_batch({"revision_id": "rev-1", "members": []}, job_id="job-3", run_member=run_member)
    with pytest.raises(ValueError):
        run_batch({"members": payload["members"]}, job_id="job-4", run_member=run_member)


def test_a_batch_file_path_is_built_only_from_a_well_formed_job_id(home: Path) -> None:
    manager = JobManager(home=home)
    assert manager._batch_path("Ab3_-x") == home / "research-batches" / "Ab3_-x.json"
    for bad in ("../x", "..", "a/b", "a\\b", "", "x" * 65, "job.json", None, 7):
        assert manager._batch_path(bad) is None, bad
    # A restored job file whose id is not one reads no batch file.
    assert manager._read_batch("../x") is None


def test_a_refusal_code_without_fixed_words_reads_as_a_plain_refusal() -> None:
    assert member_message("a_future_refusal_code") == "This member was refused."
    assert member_message(None) == "This member was refused."
    assert research_batch.BATCH_VENUES == ("kraken", "coinbase")
