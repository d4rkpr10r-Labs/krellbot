"""A research sweep runs a bounded parameter and cost grid and records every trial (F24).

A ``research.sweep`` job runs every variant of a pack's declared
``parameters`` (M29.8) crossed with up to 9 ``{fee_bps, slippage_bps}`` cost
scenarios, one trial at a time inside the one job, at most 64 trials and 15
minutes of wall time. Every trial is written to
``<home>/research-sweeps/<job_id>/``: ``ledger.json`` holds the unchanged
4-field ``record_trial`` records and ``results.json`` each trial's run record
(M29.1) and receipt metrics, keyed by trial id. Failed and cancelled trials
are recorded too, and every trial counts toward variants tried. The best
trial is chosen by a receipt metric the request names, on in-sample data only,
and the locked holdout is then scored exactly once, for that trial, and
recorded as a reveal (M29.6). ``GET /api/v1/jobs/{id}/sweep`` lists it all
behind the read gate. A single research.backtest stays byte-identical to
main's.

Every candle below is synthetic local data, never market data, and every
number is a simulated backtest figure, never market performance.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

import krellbot.backtest.receipt as receipt_module
from krellbot.api import jobs as jobs_module
from krellbot.api.jobs import (
    SWEEP_PACK_UNREADABLE_MESSAGE,
    JobControl,
    JobManager,
    compute_run_id,
    receipt_canonical_sha256,
)
from krellbot.application import research_sweep
from krellbot.application.research import ResearchRequest, ResearchService
from krellbot.application.research_sweep import (
    MAX_COST_SCENARIOS,
    MAX_SWEEP_TRIALS,
    RECEIPT_METRIC_KEYS,
    SELECTION_METRICS,
    SWEEP_WALL_TIME_LIMIT_S,
    SweepTrial,
    TrialOutcome,
    best_by_cost_scenario,
    best_trial,
    neighbour_view,
    new_ledger_document,
    new_results_document,
    plan_trials,
    run_sweep,
)
from krellbot.application.strategy import StrategyDraftService
from krellbot.pack import lint as pack_lint
from krellbot.pack import parameters as pack_parameters
from krellbot.research import experiments
from krellbot.research.holdout_locks import (
    HoldoutLockKey,
    holdout_locks_for_strategy,
    holdout_locks_path,
    record_holdout_lock,
)
from tests.test_ns06_api import TEST_PORT, asgi_call
from tests.test_ns06_jobs import _bootstrap_session, _build_app, _cancel_job, _get_job, _submit_job
from tests.test_research_batch_records_every_member import (
    JOB_FILE_KEYS,
    JOBV1_KEYS,
    PINNED_DETAIL_DIGESTS,
    PINNED_STORED_RESULT_DIGESTS,
)
from tests.test_research_coverage_manifest import (
    COVERAGE_KEYS,
    PINNED_ENGINE_VERSION,
    PINNED_RECEIPT_DIGESTS,
    RECEIPT_KEYS,
    _assert_pinned_receipts,
    _determinism_cases,
    _determinism_inputs,
    _rewrite_after_first_read,
)
from tests.test_research_run_identity import RUN_RECORD_KEYS

SHA256 = re.compile(r"[0-9a-f]{64}")
LEDGER_RECORD_KEYS = {"experiment_id", "trial_id", "state", "config_sha256"}
SWEEP_BODY_KEYS = {"schema_version", "job_id", "state", "sweep"}
SWEEP_VIEW_KEYS = {
    "basis",
    "labels",
    "selection",
    "parameters",
    "cost_scenarios",
    "complete",
    "trial_count",
    "best",
    "neighbours",
    "best_by_cost_scenario",
    "holdout",
    "coverage",
    "trials",
    "ledger",
    "note",
}
TRIAL_KEYS = {
    "trial_id",
    "index",
    "parameters",
    "grid_position",
    "cost_scenario",
    "fee_bps",
    "slippage_bps",
    "pack_sha256",
    "config_sha256",
    "state",
    "code",
    "message",
    "run_id",
    "run",
    "metrics",
}
STRATEGY = "sma-cross"
# Two declared parameters, three values each: nine variants.
GRID = [
    {"path": "risk.stop.pct", "type": "number", "values": [2, 5, 50]},
    {"path": "risk.max_account_pct", "type": "integer", "values": [25, 50, 100]},
]
# Three cost scenarios: the first is the one the best trial is chosen under.
SCENARIOS = [
    {"fee_bps": 10, "slippage_bps": 20},
    {"fee_bps": 0, "slippage_bps": 0},
    {"fee_bps": 50, "slippage_bps": 50},
]

# Fixed words, chosen by code.
NOT_A_SWEEP = {"code": "not_a_sweep", "message": "This job is not a sweep."}
SWEEP_UNAVAILABLE = {"code": "sweep_unavailable", "message": "This sweep has no recorded trials."}

# Main's side-car digests for the fixture single backtests of
# ``tests/test_research_coverage_manifest`` (fee 10 bps, slippage 20 bps, engine
# version pinned): canonical sha256 of the run record, the coverage, the costs
# side-car, and the analytics and fills side-cars without their job id. Computed
# on origin/main (e5f6f68, before sweeps existed) and on this branch: the two
# agreed byte for byte.
PINNED_SIDE_CAR_DIGESTS = {
    "full": {
        "run": "794208ed88a452fc4aec2a222bde4106a87b12de076ec786a98c22025d2656e2",
        "coverage": "26cd78b6344c0158ffd852d927df57ca5e8c927469e7281957c82c13d411b4f5",
        "costs": "0568e7ce286cdaaee7a6d91c483da44504b499d0e3d8fa9108d8eff1da338e73",
        "analytics": "76b25a85dcecba46574ac48c552dd278a9e63ce7ae96f62f35400aaeeefeb7f1",
        "fills": "2cf05faedf5d3a8fe202f699f7e7bbf4adb9d59e9ba3d593bda8da6fee74ef79",
    },
    "window": {
        "run": "38d470c213da33924610788e39902375e74527549d299120a5c0a964d0107ab9",
        "coverage": "97e1c15c81165998d11e518598c957a888a309986789380046663e68309173bf",
        "costs": "03d3ee61eaadc1c7f34bd299e1ded3e4e7e407ce3d5929ac2dd8a3348fa9dde0",
        "analytics": "f5bf5010702e05384f7aa07bc34fddea957267eb2a44e6849cde6f79b35af5d1",
        "fills": "f372bd2fc9387e66efd17a00d43656c74f31732db7565ba69971619a0223f662",
    },
    "messy": {
        "run": "06fb0f7d3544e741e31ae52a8ce85b4380215047ea15bf68d66bb09aae0d6dba",
        "coverage": "79eab5aa724243e7bf6d7f13a7a0e77e57a2fc5c0c23e836af6dd40d6fce42ba",
        "costs": "b5dd516b7423a1c190a5c035283f40cd4a11fd0db19fe9d100006a5c4ba0a69e",
        "analytics": "91339ea60533a164aa79fe5beaa4d00e45756384ad6625b82b273809d8a8b9a5",
        "fills": "2cf05faedf5d3a8fe202f699f7e7bbf4adb9d59e9ba3d593bda8da6fee74ef79",
    },
}


# ---------------------------------------------------------------------------
# Inputs and API helpers
# ---------------------------------------------------------------------------


def _canonical(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _inputs(home: Path, parameters: list | None = None) -> tuple[Path, Path, list[int]]:
    """The 24-bar synthetic fixture CSV, a copy of its pack declaring ``parameters``, and the bar stamps."""

    csv_path, _messy, base = _determinism_inputs(home)
    pack = json.loads(base.read_text(encoding="utf-8"))
    pack["parameters"] = copy.deepcopy(GRID if parameters is None else parameters)
    assert pack_lint.check(pack) == []
    pack_path = home / "inputs" / "sweep.json"
    pack_path.write_text(json.dumps(pack), encoding="utf-8")
    stamps = [int(line.split(",")[0]) for line in csv_path.read_text(encoding="utf-8").splitlines()[1:]]
    return csv_path, pack_path, stamps


def _sweep(pack_path: Path | None, csv_path: Path, stamps: list[int], **overrides) -> dict:
    """A sweep over bars 3 to 21 (in-sample) of the fixture, three cost scenarios, by total return."""

    payload: dict = {
        "kind": "research.sweep",
        "correlation_id": "sweep",
        "dataset_csv": str(csv_path),
        "venue": "kraken",
        "from_ms": stamps[3],
        "to_ms": stamps[21],
        "selection_metric": "total_return_pct",
        "cost_scenarios": copy.deepcopy(SCENARIOS),
    }
    if pack_path is not None:
        payload["pack_path"] = str(pack_path)
    payload.update(overrides)
    return {key: value for key, value in payload.items() if value is not None}


def _holdout(stamps: list[int]) -> dict:
    """The last two bars, after the in-sample window."""

    return {"holdout_from_ms": stamps[22], "holdout_to_ms": stamps[23]}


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


def _wait_terminal(app, csrf: str, session: str, job_id: str, timeout: float = 60.0) -> dict:
    deadline = time.monotonic() + timeout
    snap: dict | None = None
    while time.monotonic() < deadline:
        _status, snap = _get_job(app, csrf, session, job_id)
        if snap["state"] in {"succeeded", "failed", "cancelled", "interrupted"}:
            return snap
        time.sleep(0.005)
    raise AssertionError(f"job {job_id} never finished: {snap}")


def _run(app, csrf: str, session: str, payload: dict, *, expect: str = "succeeded") -> str:
    status, job = _submit_job(app, csrf, session, payload)
    assert status == 200, job
    final = _wait_terminal(app, csrf, session, job["id"])
    assert final["state"] == expect, final
    return job["id"]


def _sweep_body(app, csrf: str, session: str, job_id: str) -> dict:
    status, body = _get(app, f"/api/v1/jobs/{job_id}/sweep", _read_headers(csrf, session))
    assert status == 200, body
    assert set(body) == SWEEP_BODY_KEYS and body["job_id"] == job_id
    assert set(body["sweep"]) == SWEEP_VIEW_KEYS
    return body


def _files(home: Path, job_id: str) -> tuple[dict, dict]:
    folder = home / "research-sweeps" / job_id
    assert sorted(path.name for path in folder.iterdir()) == ["ledger.json", "results.json"]
    return (
        json.loads((folder / "ledger.json").read_text(encoding="utf-8")),
        json.loads((folder / "results.json").read_text(encoding="utf-8")),
    )


def _run_record(app, csrf: str, session: str, job_id: str) -> dict:
    status, body = _get(app, f"/api/v1/jobs/{job_id}/run", _read_headers(csrf, session))
    assert status == 200, body
    return body


def _variant(pack_path: Path, **values) -> dict:
    """The sweep pack with its stop and account share set to ``values``, ``parameters`` kept."""

    pack = json.loads(pack_path.read_text(encoding="utf-8"))
    pack["risk"]["stop"]["pct"] = values["stop"]
    pack["risk"]["max_account_pct"] = values["account"]
    return pack


def _params(stop, account) -> dict:
    return {"risk.stop.pct": stop, "risk.max_account_pct": account}


def _trials_by_params(trials: list[dict], scenario: int = 0) -> dict[tuple, dict]:
    return {
        (t["parameters"]["risk.stop.pct"], t["parameters"]["risk.max_account_pct"]): t
        for t in trials
        if t["cost_scenario"] == scenario
    }


# ---------------------------------------------------------------------------
# 1. Caps and refusals, before any job exists
# ---------------------------------------------------------------------------


def _assert_no_job(app, home: Path, csrf: str, session: str) -> None:
    status, listed = _get(app, "/api/v1/jobs", _read_headers(csrf, session))
    assert status == 200 and listed["jobs"] == []
    assert not (home / "research-jobs").exists() or list((home / "research-jobs").iterdir()) == []
    assert not (home / "research-sweeps").exists()


def test_the_trial_cap_is_the_pack_formats_grid_cap_and_the_other_caps_are_fixed() -> None:
    assert MAX_SWEEP_TRIALS == pack_parameters.MAX_VARIANTS == 64
    assert MAX_COST_SCENARIOS == 9
    # Fifteen minutes of wall time in which a sweep may start trials.
    assert SWEEP_WALL_TIME_LIMIT_S == 900
    assert jobs_module.SWEEP_WALL_TIME_LIMIT_S == 900
    # A sweep is one job: the queue's limits are unchanged.
    assert (jobs_module.MAX_RUNNING_JOBS, jobs_module.MAX_QUEUED_JOBS) == (1, 4)


def test_a_sweep_over_64_trials_is_refused_with_400_before_any_job_exists(home: Path) -> None:
    eight = [2, 3, 4, 5, 10, 20, 30, 50]
    csv_path, pack_path, stamps = _inputs(home, [{"path": "risk.stop.pct", "type": "number", "values": eight}])
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    scenarios = [{"fee_bps": fee, "slippage_bps": 5} for fee in range(9)]
    # Eight variants times nine cost scenarios is 72 trials.
    status, body = _submit_job(app, csrf, session, _sweep(pack_path, csv_path, stamps, cost_scenarios=scenarios))
    assert status == 400, body
    assert body == {
        "schema_version": "1",
        "code": "sweep_too_large",
        "message": (
            "This sweep would run 72 trials (8 parameter combinations times 9 cost scenarios); at most 64 are "
            "allowed. Declare fewer values or list fewer cost scenarios."
        ),
    }
    assert str(home) not in json.dumps(body)
    _assert_no_job(app, home, csrf, session)
    # A saved revision is sized the same way.
    revision = StrategyDraftService(home=home).create(json.loads(pack_path.read_text(encoding="utf-8")))
    payload = _sweep(None, csv_path, stamps, cost_scenarios=scenarios, revision_id=revision["revision_id"])
    status, body = _submit_job(app, csrf, session, payload)
    assert (status, body["code"]) == (400, "sweep_too_large"), body
    _assert_no_job(app, home, csrf, session)


def test_exactly_64_trials_are_accepted_and_run_one_at_a_time(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _inputs(
        home,
        [
            {"path": "risk.stop.pct", "type": "number", "values": [2, 3, 4, 5, 10, 20, 30, 50]},
            {"path": "risk.max_account_pct", "type": "integer", "values": [25, 50, 75, 100]},
        ],
    )
    running = {"now": 0, "most": 0}
    lock = threading.Lock()
    original = ResearchService._run

    def counting(self, *args, **kwargs):
        with lock:
            running["now"] += 1
            running["most"] = max(running["most"], running["now"])
        try:
            return original(self, *args, **kwargs)
        finally:
            with lock:
                running["now"] -= 1

    monkeypatch.setattr(ResearchService, "_run", counting)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    # 32 variants times 2 cost scenarios is 64 trials.
    job_id = _run(app, csrf, session, _sweep(pack_path, csv_path, stamps, cost_scenarios=SCENARIOS[:2]))
    sweep = _sweep_body(app, csrf, session, job_id)["sweep"]
    assert sweep["trial_count"] == 64 and len(sweep["trials"]) == 64 and len(sweep["ledger"]) == 64
    assert [t["trial_id"] for t in sweep["trials"]] == [f"t{n:02d}" for n in range(1, 65)]
    assert running["most"] == 1
    assert _get_job(app, csrf, session, job_id)[1]["progress"] == {"done": 64, "total": 64, "unit": "trial"}


@pytest.mark.parametrize(
    "overrides, code, message",
    [
        ({"selection_metric": None}, "invalid_selection_metric", research_sweep.SELECTION_METRIC_MESSAGE),
        ({"selection_metric": "sharpe"}, "invalid_selection_metric", research_sweep.SELECTION_METRIC_MESSAGE),
        ({"selection_metric": "../etc/passwd"}, "invalid_selection_metric", research_sweep.SELECTION_METRIC_MESSAGE),
        # Real receipt metric keys with no better direction, or not one number.
        ({"selection_metric": "trade_count"}, "invalid_selection_metric", research_sweep.SELECTION_METRIC_MESSAGE),
        ({"selection_metric": "per_year"}, "invalid_selection_metric", research_sweep.SELECTION_METRIC_MESSAGE),
        ({"selection_metric": 1}, "invalid_selection_metric", research_sweep.SELECTION_METRIC_MESSAGE),
        (
            {"cost_scenarios": [{"fee_bps": n, "slippage_bps": 1} for n in range(10)]},
            "invalid_sweep",
            research_sweep.SWEEP_SCENARIOS_COUNT_MESSAGE,
        ),
        ({"cost_scenarios": []}, "invalid_sweep", research_sweep.SWEEP_SCENARIOS_COUNT_MESSAGE),
        ({"cost_scenarios": {"fee_bps": 1}}, "invalid_sweep", research_sweep.SWEEP_SCENARIOS_COUNT_MESSAGE),
        (
            {"cost_scenarios": [{"fee_bps": 10, "slippage_bps": 5}, {"fee_bps": 10, "slippage_bps": 5}]},
            "invalid_sweep",
            research_sweep.SWEEP_SCENARIOS_REPEAT_MESSAGE,
        ),
        (
            {"cost_scenarios": [{"fee_bps": 10}]},
            "invalid_sweep",
            "Cost scenario 1 must be an object with fee_bps and slippage_bps only.",
        ),
        (
            {"cost_scenarios": [{"fee_bps": 10, "slippage_bps": 5, "extra": 1}]},
            "invalid_sweep",
            "Cost scenario 1 must be an object with fee_bps and slippage_bps only.",
        ),
        (
            {"cost_scenarios": [{"fee_bps": 1, "slippage_bps": 1}, {"fee_bps": True, "slippage_bps": 5}]},
            "invalid_sweep",
            "Cost scenario 2 fee_bps must be a whole number of basis points from 0 to 1000.",
        ),
        (
            {"cost_scenarios": [{"fee_bps": 10, "slippage_bps": -1}]},
            "invalid_sweep",
            "Cost scenario 1 slippage_bps must be a whole number of basis points from 0 to 1000.",
        ),
        (
            {"cost_scenarios": [{"fee_bps": 1001, "slippage_bps": 0}]},
            "invalid_sweep",
            "Cost scenario 1 fee_bps must be a whole number of basis points from 0 to 1000.",
        ),
        (
            {"cost_scenarios": [{"fee_bps": 1.5, "slippage_bps": 0}]},
            "invalid_sweep",
            "Cost scenario 1 fee_bps must be a whole number of basis points from 0 to 1000.",
        ),
        ({"fee_bps": 10}, "invalid_sweep", research_sweep.SWEEP_COSTS_TWICE_MESSAGE),
        (
            {"cost_scenarios": None, "fee_bps": "10"},
            "invalid_sweep",
            "fee_bps must be a whole number of basis points from 0 to 1000.",
        ),
        ({"pin_id": "pin-1"}, "invalid_sweep", research_sweep.SWEEP_PIN_MESSAGE),
        ({"confirmation": True}, "invalid_sweep", research_sweep.SWEEP_CONFIRMATION_MESSAGE),
        ({"pack_path": None}, "invalid_sweep", research_sweep.SWEEP_STRATEGY_MESSAGE),
        ({"pack_path": ""}, "invalid_sweep", research_sweep.SWEEP_STRATEGY_MESSAGE),
    ],
)
def test_a_malformed_sweep_is_refused_with_400_in_fixed_words_before_any_job_exists(
    home: Path, overrides: dict, code: str, message: str
) -> None:
    csv_path, pack_path, stamps = _inputs(home)
    app = _build_app(home, runner=lambda _req: pytest.fail("a refused sweep must never run"))
    csrf, session = _bootstrap_session(app)
    payload = _sweep(pack_path, csv_path, stamps)
    for key, value in overrides.items():
        if value is None:
            payload.pop(key, None)
        else:
            payload[key] = value
    status, body = _submit_job(app, csrf, session, payload)
    assert status == 400, body
    assert body == {"schema_version": "1", "code": code, "message": message}
    assert str(home) not in json.dumps(body) and "passwd" not in json.dumps(body)
    _assert_no_job(app, home, csrf, session)


def test_the_selection_metrics_are_real_receipt_metric_keys(home: Path) -> None:
    csv_path, pack_path, _stamps = _inputs(home)
    result = ResearchService(home).run(
        ResearchRequest(pack_path=pack_path, venue="kraken", dataset_csv=csv_path, fee_bps=10, slippage_bps=20)
    )
    assert result.ok
    real = set(result.legacy_receipt["metrics"])
    assert real == set(RECEIPT_METRIC_KEYS)
    assert set(SELECTION_METRICS) <= real
    assert SELECTION_METRICS == {
        "total_return_pct": "higher",
        "cagr_pct": "higher",
        "max_drawdown_pct": "lower",
        "return_to_dd": "higher",
    }
    for key in SELECTION_METRICS:
        assert type(result.legacy_receipt["metrics"][key]) in (int, float, type(None)), key


def test_a_grid_that_grew_after_the_submit_is_refused_before_its_first_trial(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    # The submit saw a nine-variant grid; the pack then declares eight times eight.
    monkeypatch.setattr(JobManager, "sweep_submit_refusal", lambda _self, _payload: None)
    pack = json.loads(pack_path.read_text(encoding="utf-8"))
    pack["parameters"] = [
        {"path": "risk.stop.pct", "type": "number", "values": [2, 3, 4, 5, 10, 20, 30, 50]},
        {"path": "risk.max_account_pct", "type": "integer", "values": [10, 20, 30, 40, 50, 60, 70, 100]},
    ]
    pack_path.write_text(json.dumps(pack), encoding="utf-8")
    monkeypatch.setattr(ResearchService, "_run", lambda *_a, **_k: pytest.fail("no trial may run"))
    job_id = _run(app, csrf, session, _sweep(pack_path, csv_path, stamps), expect="failed")
    snap = _get_job(app, csrf, session, job_id)[1]
    assert snap["error"]["code"] == "sweep_too_large"
    assert "192 trials" in snap["error"]["message"]
    assert not (home / "research-sweeps").exists()
    assert _get(app, f"/api/v1/jobs/{job_id}/sweep", _read_headers(csrf, session)) == (404, SWEEP_UNAVAILABLE)


def test_the_wall_time_limit_stops_starting_trials_and_records_the_rest_cancelled(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _inputs(home)
    # The sweep starts at 0 s and the clock moves 250 s at each look: trials
    # start at 250, 500 and 750 s, and none at 1000 s, past the 900 s limit.
    ticks = {"now": -250.0}

    def clock() -> float:
        ticks["now"] += 250.0
        return ticks["now"]

    monkeypatch.setattr(jobs_module, "_sweep_clock", clock)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _sweep(pack_path, csv_path, stamps), expect="failed")
    snap = _get_job(app, csrf, session, job_id)[1]
    assert snap["error"] == {
        "code": "sweep_time_limit",
        "message": (
            "The sweep stopped at its time limit of 15 minutes. The trials it ran are on record; no best trial "
            "was chosen and the holdout was not scored."
        ),
    }
    assert snap["progress"] == {"done": 3, "total": 27, "unit": "trial"}
    sweep = _sweep_body(app, csrf, session, job_id)["sweep"]
    states = [t["state"] for t in sweep["trials"]]
    assert states == ["succeeded"] * 3 + ["cancelled"] * 24
    assert {t["code"] for t in sweep["trials"][3:]} == {"sweep_time_limit"}
    assert {t["message"] for t in sweep["trials"][3:]} == {"The sweep reached its time limit before this trial ran."}
    assert [r["state"] for r in sweep["ledger"]] == states
    assert sweep["complete"] is False and sweep["best"] is None and sweep["neighbours"] == []
    assert sweep["best_by_cost_scenario"] == []
    assert (sweep["holdout"]["status"], sweep["holdout"]["code"]) == ("not_scored", "sweep_time_limit")


def test_run_sweep_records_a_raising_trial_in_fixed_words_and_runs_the_next() -> None:
    trials = _synthetic_trials(3)
    started: list[str] = []

    def run_trial(trial: SweepTrial) -> TrialOutcome:
        started.append(trial.trial_id)
        if trial.trial_id == "t02":
            raise RuntimeError("secret /home/someone/pack.json Traceback")
        return TrialOutcome(state="succeeded", metrics={"total_return_pct": 1.0}, run={"run_id": None})

    ledger, results = _synthetic_documents(trials)
    sweep = run_sweep(trials, ledger=ledger, results=results, run_trial=run_trial, not_reached=lambda _t: None)
    assert started == ["t01", "t02", "t03"] and sweep.stopped is None
    failed = results["trials"]["t02"]
    assert (failed["state"], failed["code"], failed["message"], failed["metrics"]) == (
        "failed",
        "job_failed",
        "This run failed.",
        None,
    )
    assert [r["state"] for r in ledger["records"]] == ["succeeded", "failed", "succeeded"]
    assert "secret" not in json.dumps(results) and "Traceback" not in json.dumps(ledger)


def test_run_sweep_checks_the_deadline_before_each_trial_never_during_one() -> None:
    trials = _synthetic_trials(4)
    started: list[str] = []
    looks = {"n": 0}

    def deadline_passed() -> bool:
        looks["n"] += 1
        return looks["n"] > 2

    def run_trial(trial: SweepTrial) -> TrialOutcome:
        started.append(trial.trial_id)
        return TrialOutcome(state="succeeded", metrics={"total_return_pct": 1.0}, run={"run_id": None})

    ledger, results = _synthetic_documents(trials)
    sweep = run_sweep(
        trials,
        ledger=ledger,
        results=results,
        run_trial=run_trial,
        not_reached=lambda _trial: None,
        deadline_passed=deadline_passed,
    )
    assert started == ["t01", "t02"]
    assert sweep.stopped == "sweep_time_limit"
    assert [r["state"] for r in ledger["records"]] == ["succeeded", "succeeded", "cancelled", "cancelled"]


# ---------------------------------------------------------------------------
# 2. The ledger and the results files
# ---------------------------------------------------------------------------


def test_every_trial_is_in_the_ledger_and_results_written_atomically_outside_research_jobs(
    home: Path, monkeypatch
) -> None:
    csv_path, pack_path, stamps = _inputs(home)
    writes: list[tuple[str, str]] = []
    real = jobs_module.atomic_write

    def spy(path, data, *args, **kwargs):
        writes.append((Path(path).parent.name, Path(path).name))
        return real(path, data, *args, **kwargs)

    monkeypatch.setattr(jobs_module, "atomic_write", spy)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _sweep(pack_path, csv_path, stamps))
    ledger, results = _files(home, job_id)

    # The ledger: record_trial's four fields, the job id as the experiment, every trial once, in order.
    assert set(ledger) == {"schema_version", "job_id", "records"} and ledger["job_id"] == job_id
    assert len(ledger["records"]) == 27
    for record in ledger["records"]:
        assert set(record) == LEDGER_RECORD_KEYS
        assert record["experiment_id"] == job_id and SHA256.fullmatch(record["config_sha256"])
        assert not {"equity", "return_pct", "pnl"} & set(record)
    assert [r["trial_id"] for r in ledger["records"]] == [f"t{n:02d}" for n in range(1, 28)]
    assert len({r["config_sha256"] for r in ledger["records"]}) == 27
    # A repeated trial id is refused, and the ledger keeps its first record.
    log = copy.deepcopy(ledger["records"])
    with pytest.raises(experiments.DuplicateTrial):
        experiments.record_trial(
            log, experiment_id=job_id, trial_id="t01", state="failed", config_sha256=log[0]["config_sha256"]
        )
    assert log == ledger["records"]

    # The results: each trial keyed by its id, with its run id and receipt metrics.
    assert results["job_id"] == job_id and results["basis"] == "backtest" and results["labels"] == ["simulated"]
    assert list(results["trials"]) == [r["trial_id"] for r in ledger["records"]]
    scenario_of = {}
    for trial_id, trial in results["trials"].items():
        assert set(trial) == TRIAL_KEYS and trial["trial_id"] == trial_id
        assert trial["state"] == "succeeded"
        assert trial["run_id"] == trial["run"]["run_id"] == compute_run_id(**trial["run"]["inputs"])
        assert set(trial["run"]) == RUN_RECORD_KEYS
        assert set(trial["metrics"]) == set(RECEIPT_METRIC_KEYS)
        assert trial["run"]["inputs"]["pack_sha256"] == trial["pack_sha256"]
        scenario_of[trial_id] = trial["cost_scenario"]
        assert (trial["fee_bps"], trial["slippage_bps"]) == tuple(SCENARIOS[trial["cost_scenario"]].values())
        assert (trial["run"]["inputs"]["fee_bps"], trial["run"]["inputs"]["slippage_bps"]) == (
            trial["fee_bps"],
            trial["slippage_bps"],
        )
    # The variants in declared order (the first parameter slowest), each at every scenario.
    assert [scenario_of[f"t{n:02d}"] for n in range(1, 10)] == [0, 1, 2] * 3
    params = [
        (t["parameters"]["risk.stop.pct"], t["parameters"]["risk.max_account_pct"]) for t in results["trials"].values()
    ]
    assert params[::3] == [(2, 25), (2, 50), (2, 100), (5, 25), (5, 50), (5, 100), (50, 25), (50, 50), (50, 100)]
    assert len({t["run_id"] for t in results["trials"].values()}) == 27

    # Only the two files, each written by an atomic write, the ledger first, and
    # never another *.json under research-jobs/.
    sweep_writes = [name for parent, name in writes if parent == job_id]
    assert set(sweep_writes) == {"ledger.json", "results.json"}
    assert sweep_writes[0::2] == ["ledger.json"] * (len(sweep_writes) // 2)
    assert sweep_writes[1::2] == ["results.json"] * (len(sweep_writes) // 2)
    assert sorted(path.name for path in (home / "research-jobs").iterdir()) == [f"{job_id}.json"]
    job_file = json.loads((home / "research-jobs" / f"{job_id}.json").read_text(encoding="utf-8"))
    assert set(job_file) == JOB_FILE_KEYS and job_file["result"] is None
    assert set(job_file["job"]) == JOBV1_KEYS
    assert set(job_file["coverage"]) == COVERAGE_KEYS
    # A sweep stores no single result.
    assert _get(app, f"/api/v1/jobs/{job_id}/result", _read_headers(csrf, session)) == (
        404,
        {"code": "result_unavailable"},
    )


def test_a_trial_reproduces_from_its_run_id_as_a_single_backtest_of_its_variant(home: Path) -> None:
    csv_path, pack_path, stamps = _inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _sweep(pack_path, csv_path, stamps))
    _ledger, results = _files(home, job_id)
    for stop, account, scenario in ((5, 100, 0), (2, 50, 2), (50, 25, 1)):
        trial = _trials_by_params(list(results["trials"].values()), scenario)[(stop, account)]
        variant_path = home / "inputs" / f"variant-{stop}-{account}.json"
        variant_path.write_text(json.dumps(_variant(pack_path, stop=stop, account=account)), encoding="utf-8")
        single = {
            "kind": "research.backtest",
            "correlation_id": "single",
            "pack_path": str(variant_path),
            "dataset_csv": str(csv_path),
            "venue": "kraken",
            "from_ms": stamps[3],
            "to_ms": stamps[21],
            **SCENARIOS[scenario],
        }
        single_id = _run(app, csrf, session, single)
        record = _run_record(app, csrf, session, single_id)["run"]
        status, stored = _get(app, f"/api/v1/jobs/{single_id}/result", _read_headers(csrf, session))
        assert status == 200
        assert record["run_id"] == trial["run_id"]
        assert record["receipt_canonical_sha256"] == trial["run"]["receipt_canonical_sha256"]
        assert stored["legacy_receipt"]["metrics"] == trial["metrics"]


# ---------------------------------------------------------------------------
# 3. Failed and cancelled trials are recorded, never dropped
# ---------------------------------------------------------------------------


def test_a_failing_trial_is_recorded_with_fixed_words_and_the_others_still_run(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _inputs(home)
    original = ResearchService.run

    def run(self, request, **kwargs):
        pack = request.pack or {}
        if pack.get("risk", {}).get("max_account_pct") == 50 and pack["risk"]["stop"]["pct"] == 2:
            raise RuntimeError(f"boom in {home} Traceback")
        return original(self, request, **kwargs)

    monkeypatch.setattr(ResearchService, "run", run)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _sweep(pack_path, csv_path, stamps))
    sweep = _sweep_body(app, csrf, session, job_id)["sweep"]
    failed = _trials_by_params(sweep["trials"])[(2, 50)]
    assert (failed["state"], failed["code"], failed["message"]) == ("failed", "job_failed", "This run failed.")
    assert failed["metrics"] is None and failed["run"]["state"] == "failed"
    assert failed["run"]["receipt_canonical_sha256"] is None
    # Its trials at the other scenarios, cost reruns, and every other trial still ran.
    assert [t["state"] for t in sweep["trials"]].count("succeeded") == 26
    assert [r["state"] for r in sweep["ledger"]].count("failed") == 1
    text = json.dumps(sweep) + _get_text(app, f"/api/v1/jobs/{job_id}", csrf, session)
    assert "boom" not in text and "Traceback" not in text and str(home) not in text


def test_trials_that_read_other_dataset_bytes_keep_no_result(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _inputs(home)
    changed = csv_path.read_bytes().replace(b"6.30,300", b"6.31,300")
    # The sweep hashed the old bytes; its first trial then reads the new ones.
    _rewrite_after_first_read(monkeypatch, csv_path, changed, before=True)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _sweep(pack_path, csv_path, stamps))
    sweep = _sweep_body(app, csrf, session, job_id)["sweep"]
    assert {(t["state"], t["code"]) for t in sweep["trials"]} == {("failed", "dataset_changed")}
    assert sweep["trials"][0]["message"] == "The dataset changed while the sweep ran, so this result was not kept."
    assert sweep["best"] is None and sweep["holdout"]["code"] == "no_best_trial"


def _hold_trial(monkeypatch, stop: float, account: int) -> tuple[threading.Event, threading.Event, list]:
    """Hold the research run of the variant ``(stop, account)`` at its first cost scenario."""

    entered = threading.Event()
    release = threading.Event()
    started: list = []
    original = ResearchService.run

    def run(self, request, **kwargs):
        pack = request.pack or {}
        key = (pack.get("risk", {}).get("stop", {}).get("pct"), pack.get("risk", {}).get("max_account_pct"))
        started.append(key)
        if key == (stop, account) and not request.confirmation:
            entered.set()
            assert release.wait(20), "test never released the held trial"
        return original(self, request, **kwargs)

    monkeypatch.setattr(ResearchService, "run", run)
    return entered, release, started


def test_a_cancel_stops_between_trials_and_records_every_trial_cancelled_from_there(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _inputs(home)
    # The fifth variant's first trial is t13.
    entered, release, started = _hold_trial(monkeypatch, 5, 50)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    try:
        status, job = _submit_job(app, csrf, session, _sweep(pack_path, csv_path, stamps, **_holdout(stamps)))
        assert status == 200, job
        job_id = job["id"]
        assert entered.wait(20)
        # Mid-sweep: twelve trials are on record, the one in flight is not yet.
        body = _sweep_body(app, csrf, session, job_id)
        assert body["state"] == "running"
        assert [t["state"] for t in body["sweep"]["trials"]] == ["succeeded"] * 12 + ["not_run"] * 15
        assert len(body["sweep"]["ledger"]) == 12
        assert _get_job(app, csrf, session, job_id)[1]["progress"] == {"done": 12, "total": 27, "unit": "trial"}
        status, cancelling = _cancel_job(app, csrf, session, job_id)
        assert status == 200 and cancelling["state"] == "cancelling", cancelling
    finally:
        release.set()
    final = _wait_terminal(app, csrf, session, job_id)
    assert final["state"] == "cancelled" and final["error"] is None and final["result_ref"] is None
    assert final["progress"] == {"done": 12, "total": 27, "unit": "trial"}
    # No variant after the held one ever started, and no holdout was scored.
    assert started[-1] == (5, 50)

    sweep = _sweep_body(app, csrf, session, job_id)["sweep"]
    states = [t["state"] for t in sweep["trials"]]
    assert states == ["succeeded"] * 12 + ["cancelled"] * 15
    assert [r["state"] for r in sweep["ledger"]] == states and len(sweep["ledger"]) == 27
    cut = sweep["trials"][12]
    assert (cut["code"], cut["message"], cut["metrics"]) == (
        "cancelled",
        "The sweep was cancelled before this trial's result was kept.",
        None,
    )
    # The trial in flight keeps what it resolved; one never started keeps what the sweep resolved for it.
    assert cut["run"]["state"] == "cancelled" and SHA256.fullmatch(cut["run"]["run_id"]), cut["run"]
    assert cut["run"]["receipt_canonical_sha256"] is None
    unrun = sweep["trials"][13]
    assert unrun["message"] == "The sweep was cancelled before this trial ran."
    assert unrun["run"]["state"] == "cancelled" and unrun["run"]["run_id"] is None
    assert unrun["run"]["inputs"]["pack_sha256"] == unrun["pack_sha256"]
    assert unrun["run"]["inputs"]["data_manifest_sha256"] == hashlib.sha256(csv_path.read_bytes()).hexdigest()
    assert sweep["complete"] is False and sweep["best"] is None
    assert (sweep["holdout"]["status"], sweep["holdout"]["code"]) == ("not_scored", "cancelled")
    # The lock was recorded by the first trial; nothing revealed it.
    (lock,) = holdout_locks_for_strategy(home, STRATEGY)
    assert lock.reveal_count == 0


def test_a_restart_mid_sweep_reads_interrupted_with_the_trials_done(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _inputs(home)
    entered, release, _started = _hold_trial(monkeypatch, 5, 25)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    original = app.state.krellbot.jobs
    try:
        status, job = _submit_job(app, csrf, session, _sweep(pack_path, csv_path, stamps))
        assert status == 200 and entered.wait(20), job
        job_id = job["id"]
        restored = JobManager(home=home, runner=lambda _req: pytest.fail("a restored job must never run"))
        assert restored.get(job_id).state == "interrupted"
        loaded = restored.sweep_for(job_id)
        assert loaded["state"] == "interrupted"
        trials = loaded["sweep"]["trials"]
        assert [t["state"] for t in trials] == ["succeeded"] * 9 + ["not_run"] * 18
        assert restored._jobs[job_id].member_runs == [t["run"] for t in trials[:9]]
        original.cancel(job_id)
    finally:
        release.set()
    deadline = time.monotonic() + 20
    while original.get(job_id).state not in jobs_module.JOB_STATES_TERMINAL:
        assert time.monotonic() < deadline
        time.sleep(0.01)


def test_a_sweep_cancelled_while_queued_has_no_trials_and_reads_unavailable(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _inputs(home)
    entered, release, _started = _hold_trial(monkeypatch, 2, 25)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    try:
        status, first = _submit_job(app, csrf, session, _sweep(pack_path, csv_path, stamps))
        assert status == 200 and entered.wait(20), first
        status, queued = _submit_job(app, csrf, session, _sweep(pack_path, csv_path, stamps))
        assert status == 200 and queued["state"] == "queued", queued
        status, cancelled = _cancel_job(app, csrf, session, queued["id"])
        assert status == 200 and cancelled["state"] == "cancelled", cancelled
    finally:
        release.set()
    _wait_terminal(app, csrf, session, first["id"])
    assert not (home / "research-sweeps" / queued["id"]).exists()
    assert _get(app, f"/api/v1/jobs/{queued['id']}/sweep", _read_headers(csrf, session)) == (404, SWEEP_UNAVAILABLE)


def test_progress_counts_trials_and_finishes_only_when_the_sweep_is_stored(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _inputs(home, [{"path": "risk.stop.pct", "type": "number", "values": [2, 50]}])
    events: list[tuple] = []
    real = jobs_module.atomic_write

    def spy(path, data, *args, **kwargs):
        parent, name = Path(path).parent.name, Path(path).name
        if parent == "research-jobs":
            job = json.loads(data)["job"]
            events.append(("job", job["state"], job["progress"]))
        elif name == "results.json":
            trials = json.loads(data)["trials"]
            events.append(("results", [t["state"] for t in trials.values()]))
        return real(path, data, *args, **kwargs)

    monkeypatch.setattr(jobs_module, "atomic_write", spy)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    _run(app, csrf, session, _sweep(pack_path, csv_path, stamps, cost_scenarios=SCENARIOS[:2]))

    def trial(done: int) -> dict:
        return {"done": done, "total": 4, "unit": "trial"}

    s, n = "succeeded", "not_run"
    assert events == [
        ("job", "running", None),
        ("results", [n, n, n, n]),
        ("job", "running", trial(0)),
        ("results", [s, n, n, n]),
        ("job", "running", trial(1)),
        ("results", [s, s, n, n]),
        ("job", "running", trial(2)),
        ("results", [s, s, s, n]),
        ("job", "running", trial(3)),
        ("results", [s, s, s, s]),
        # The selection and the holdout are written before the job reads succeeded.
        ("results", [s, s, s, s]),
        ("job", "succeeded", trial(4)),
    ]


# ---------------------------------------------------------------------------
# 4. Variants tried
# ---------------------------------------------------------------------------


def test_every_trial_counts_toward_variants_tried_cancelled_ones_and_restarts_included(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _inputs(home)
    entered, release, _started = _hold_trial(monkeypatch, 2, 50)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    try:
        status, job = _submit_job(app, csrf, session, _sweep(pack_path, csv_path, stamps))
        assert status == 200 and entered.wait(20), job
        _cancel_job(app, csrf, session, job["id"])
    finally:
        release.set()
    assert _wait_terminal(app, csrf, session, job["id"])["state"] == "cancelled"
    sweep = _sweep_body(app, csrf, session, job["id"])["sweep"]
    # Only three trials ran; the six variants never started are on record too.
    assert [t["state"] for t in sweep["trials"]].count("succeeded") == 3

    # A single backtest of the sweep pack's own numbers (stop 50, account 100) is one of the variants.
    single = {
        "kind": "research.backtest",
        "correlation_id": "single",
        "pack_path": str(pack_path),
        "dataset_csv": str(csv_path),
        "venue": "kraken",
        "fee_bps": 10,
        "slippage_bps": 20,
    }
    single_id = _run(app, csrf, session, single)
    assert _run_record(app, csrf, session, single_id)["variants_tried"] == 9
    # Another pack's bytes add one.
    _csv, _messy, base = _determinism_inputs(home)
    other_id = _run(app, csrf, session, {**single, "pack_path": str(base)})
    assert _run_record(app, csrf, session, other_id)["variants_tried"] == 10
    # A restart reads the sweep's trials back from its results.
    again = _build_app(home)
    csrf2, session2 = _bootstrap_session(again)
    assert _run_record(again, csrf2, session2, single_id)["variants_tried"] == 10
    # The sweep's own record names no pack: its trials have records of their own.
    record = _run_record(app, csrf, session, job["id"])
    assert record["run"]["inputs"]["pack_sha256"] is None and record["variants_tried"] is None


# ---------------------------------------------------------------------------
# 5. In-sample selection, then the holdout scored once
# ---------------------------------------------------------------------------


def _scored_windows(monkeypatch) -> list[tuple[int, int, bool]]:
    """Every research run's scored window: its first and last bar, and whether it was a confirmation."""

    windows: list[tuple[int, int, bool]] = []
    original = ResearchService._run

    def run(self, request, resolved, **kwargs):
        result = original(self, request, resolved, **kwargs)
        coverage = resolved.get("coverage")
        if result.ok and isinstance(coverage, dict):
            windows.append((coverage["first_bar_ms"], coverage["last_bar_ms"], request.confirmation))
        elif result.ok:
            windows.append((request.from_ms, request.to_ms, request.confirmation))
        return result

    monkeypatch.setattr(ResearchService, "_run", run)
    return windows


def test_the_best_trial_is_chosen_in_sample_and_the_holdout_is_scored_once_for_it(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _inputs(home)
    windows = _scored_windows(monkeypatch)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _sweep(pack_path, csv_path, stamps, **_holdout(stamps)))
    body = _sweep_body(app, csrf, session, job_id)
    sweep = body["sweep"]

    # No trial scored a bar of the holdout; exactly one run did, the confirmation.
    holdout_from, holdout_to = stamps[22], stamps[23]
    trial_windows = [w for w in windows if not w[2]]
    assert len(trial_windows) == 27
    assert all(last < holdout_from for _first, last, _c in trial_windows)
    assert [w for w in windows if w[2]] == [(holdout_from, holdout_to, True)]
    for trial in sweep["trials"]:
        assert trial["run"]["inputs"]["to_ms"] == stamps[21]
        assert trial["label"] == "development"

    # The best is the highest in-sample total return at the first cost scenario;
    # (5, 100) and (50, 100) tie, and the earlier trial wins.
    first = [t for t in sweep["trials"] if t["cost_scenario"] == 0]
    top = max(t["metrics"]["total_return_pct"] for t in first)
    tied = [t for t in first if t["metrics"]["total_return_pct"] == top]
    assert [t["parameters"] for t in tied] == [_params(5, 100), _params(50, 100)]
    best = sweep["best"]
    assert best["trial_id"] == tied[0]["trial_id"] == "t16"
    assert best["parameters"] == _params(5, 100) and best["metric_value"] == top
    assert best["cost_scenario"] == 0 and best["run_id"] == tied[0]["run_id"]
    assert sweep["trial_count"] == 27 and sweep["complete"] is True
    assert sweep["selection"] == {
        "metric": "total_return_pct",
        "direction": "higher",
        "cost_scenario": 0,
        "rule": research_sweep.SELECTION_RULE,
    }

    # The holdout: scored once, for the best trial's variant at its costs, over the lock's bounds.
    holdout = sweep["holdout"]
    assert holdout["status"] == "scored" and holdout["code"] is None and holdout["trial_id"] == "t16"
    assert holdout["window"] == {"from_ms": holdout_from, "to_ms": holdout_to}
    run = holdout["run"]
    assert run["state"] == "succeeded" and run["request"]["confirmation"] is True
    assert run["inputs"]["pack_sha256"] == tied[0]["pack_sha256"]
    assert (run["inputs"]["fee_bps"], run["inputs"]["slippage_bps"]) == (10, 20)
    assert (run["inputs"]["from_ms"], run["inputs"]["to_ms"]) == (holdout_from, holdout_to)
    assert run["holdout_reveal"]["recorded"] is True and run["holdout_reveal"]["count"] == 1
    assert holdout["reveal"] == {"count": 1, "revealed_at": run["holdout_reveal"]["revealed_at"]}
    assert holdout["label"] == "confirmation — holdout revealed 1 time"
    # The sweep job's own label is its holdout run's, never plain development.
    assert _label(app, csrf, session, job_id) == (
        200,
        {"schema_version": "1", "job_id": job_id, "label": "confirmation — holdout revealed 1 time", "members": None},
    )
    assert sweep["note"] is None
    assert set(holdout["metrics"]) == set(RECEIPT_METRIC_KEYS)
    assert holdout["run_id"] == run["run_id"] and SHA256.fullmatch(run["run_id"])
    assert run["receipt_canonical_sha256"] is not None

    # One reveal on M29.6's store, naming this job and the holdout run.
    (lock,) = holdout_locks_for_strategy(home, STRATEGY)
    assert (lock.holdout_from_ms, lock.holdout_to_ms) == (holdout_from, holdout_to)
    assert lock.locked_by_job_id == job_id
    (reveal,) = lock.reveals
    assert (reveal.job_id, reveal.run_id, reveal.count) == (job_id, run["run_id"], 1)
    assert reveal.receipt_canonical_sha256 == run["receipt_canonical_sha256"]
    assert (reveal.scored_from_ms, reveal.scored_to_ms) == (holdout_from, holdout_to)
    # The holdout-locks route's second copy of the count sees the sweep's reveal.
    status, locks = _get(app, f"/api/v1/research/holdout-locks/{STRATEGY}", _read_headers(csrf, session))
    assert status == 200 and locks["locks"][0]["reveal_count"] == 1, locks
    assert app.state.krellbot.jobs.recorded_holdout_reveals(STRATEGY) == {("kraken", "SUIUSD", "1h"): 1}

    # A second sweep reveals it once more, never once per trial.
    second = _run(app, csrf, session, _sweep(pack_path, csv_path, stamps, **_holdout(stamps)))
    (lock,) = holdout_locks_for_strategy(home, STRATEGY)
    assert lock.reveal_count == 2 and lock.reveals[1].job_id == second
    assert _sweep_body(app, csrf, session, second)["sweep"]["holdout"]["label"] == (
        "confirmation — holdout revealed 2 times"
    )


def test_a_sweep_meets_a_lock_another_run_recorded_and_no_trial_may_score_it(home: Path) -> None:
    csv_path, pack_path, stamps = _inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    # A single run locks the holdout first.
    single = {
        "kind": "research.backtest",
        "correlation_id": "lock",
        "pack_path": str(pack_path),
        "dataset_csv": str(csv_path),
        "venue": "kraken",
        "fee_bps": 10,
        "slippage_bps": 20,
        "from_ms": stamps[3],
        "to_ms": stamps[21],
        **_holdout(stamps),
    }
    _run(app, csrf, session, single)
    # A sweep that names no holdout still meets the lock, and reveals it once.
    clean = _run(app, csrf, session, _sweep(pack_path, csv_path, stamps))
    assert _sweep_body(app, csrf, session, clean)["sweep"]["holdout"]["status"] == "scored"
    # A sweep whose window reaches the holdout has every trial refused, and scores nothing.
    over = _run(app, csrf, session, _sweep(pack_path, csv_path, stamps, to_ms=stamps[23]))
    sweep = _sweep_body(app, csrf, session, over)["sweep"]
    assert {(t["state"], t["code"]) for t in sweep["trials"]} == {("failed", "holdout_overlap")}
    assert sweep["trials"][0]["message"] == "This window overlaps the holdout, which no trial may score."
    assert sweep["best"] is None
    assert sweep["holdout"]["status"] == "not_scored" and sweep["holdout"]["code"] == "no_best_trial"
    (lock,) = holdout_locks_for_strategy(home, STRATEGY)
    assert lock.reveal_count == 1


def test_a_strategy_with_no_lock_records_no_reveal_and_says_so(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _inputs(home)
    windows = _scored_windows(monkeypatch)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _sweep(pack_path, csv_path, stamps))
    holdout = _sweep_body(app, csrf, session, job_id)["sweep"]["holdout"]
    assert holdout == {
        "status": "no_lock",
        "code": "holdout_not_locked",
        "message": (
            "No holdout is locked for sma-cross on kraken SUIUSD 1h, so no holdout was scored and no reveal "
            "was recorded. Every trial here is in-sample."
        ),
        "trial_id": "t16",
        "window": None,
        "run_id": None,
        "run": None,
        "metrics": None,
        "reveal": None,
        "label": None,
    }
    assert not holdout_locks_path(home).exists()
    # No holdout run: every run of this sweep was a development trial.
    assert _label(app, csrf, session, job_id)[1]["label"] == "development"
    assert len(windows) == 27 and not any(confirmation for _f, _l, confirmation in windows)


def test_a_metric_no_trial_has_a_value_for_chooses_no_best_and_scores_no_holdout(home: Path) -> None:
    csv_path, pack_path, stamps = _inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    # The in-sample window spans under a day, so no trial has a CAGR.
    job_id = _run(
        app, csrf, session, _sweep(pack_path, csv_path, stamps, selection_metric="cagr_pct", **_holdout(stamps))
    )
    sweep = _sweep_body(app, csrf, session, job_id)["sweep"]
    assert all(t["metrics"]["cagr_pct"] is None for t in sweep["trials"])
    assert sweep["best"] is None and sweep["neighbours"] == []
    assert [entry["best"] for entry in sweep["best_by_cost_scenario"]] == [None, None, None]
    assert sweep["holdout"]["status"] == "not_scored" and sweep["holdout"]["code"] == "no_best_trial"
    (lock,) = holdout_locks_for_strategy(home, STRATEGY)
    assert lock.reveal_count == 0


def test_lower_is_better_for_drawdown(home: Path) -> None:
    csv_path, pack_path, stamps = _inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _sweep(pack_path, csv_path, stamps, selection_metric="max_drawdown_pct"))
    sweep = _sweep_body(app, csrf, session, job_id)["sweep"]
    first = [t for t in sweep["trials"] if t["cost_scenario"] == 0]
    low = min(t["metrics"]["max_drawdown_pct"] for t in first)
    earliest = next(t for t in first if t["metrics"]["max_drawdown_pct"] == low)
    assert sweep["best"]["trial_id"] == earliest["trial_id"]
    assert sweep["best"]["parameters"] == _params(5, 25)
    assert sweep["selection"]["direction"] == "lower"


def test_the_holdout_store_is_taken_before_the_manager_lock_never_under_it(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _inputs(home, [{"path": "risk.stop.pct", "type": "number", "values": [5, 50]}])
    manager = JobManager(home=home)
    held_manager_lock: list[bool] = []
    real = jobs_module.holdout_store_lock

    def spy(store_home):
        held_manager_lock.append(manager._lock.locked())
        return real(store_home)

    monkeypatch.setattr(jobs_module, "holdout_store_lock", spy)
    payload = _sweep(pack_path, csv_path, stamps, cost_scenarios=SCENARIOS[:1], **_holdout(stamps))
    outcome = manager._run_sweep(payload, JobControl(manager, "direct-sweep"))
    assert outcome["ok"] is True, outcome
    # Two trials lock (the second finds it locked) and the holdout run reveals: three store holds.
    assert held_manager_lock == [False, False, False]
    (lock,) = holdout_locks_for_strategy(home, STRATEGY)
    assert lock.reveal_count == 1 and lock.reveals[0].job_id == "direct-sweep"


# ---------------------------------------------------------------------------
# 5b. A lock set mid-sweep, a cancel around the reveal, and the sweep's label
# ---------------------------------------------------------------------------

# Another Krellbot on the same home locks the holdout through the store.
_LOCK_ELSEWHERE = (
    "import sys\n"
    "from pathlib import Path\n"
    "from krellbot.research.holdout_locks import HoldoutLockKey, record_holdout_lock\n"
    "record_holdout_lock(Path(sys.argv[1]), HoldoutLockKey('sma-cross', 'kraken', 'SUIUSD', '1h'),\n"
    "    holdout_from_ms=int(sys.argv[2]), holdout_to_ms=int(sys.argv[3]),\n"
    "    locked_at='2026-12-01T00:00:00Z', job_id='another-krellbot', run_id=None)\n"
)


def _label(app, csrf: str, session: str, job_id: str) -> tuple[int, dict | None]:
    return _get(app, f"/api/v1/jobs/{job_id}/label", _read_headers(csrf, session))


def _cancel_every_job(manager: JobManager) -> None:
    for job in manager.list_jobs():
        manager.cancel(job.id)


def test_a_lock_another_krellbot_sets_mid_sweep_over_scored_bars_refuses_the_holdout(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _inputs(home, [{"path": "risk.stop.pct", "type": "number", "values": [5, 50]}])
    original = ResearchService.run
    calls = {"trials": 0, "confirmations": 0}

    def run(self, request, **kwargs):
        if request.confirmation:
            calls["confirmations"] += 1
        result = original(self, request, **kwargs)
        if not request.confirmation:
            calls["trials"] += 1
            if calls["trials"] == 1:
                # Once the first trial has scored bars 22 and 23, another process locks them.
                subprocess.run(
                    [sys.executable, "-c", _LOCK_ELSEWHERE, str(home), str(stamps[22]), str(stamps[23])],
                    check=True,
                    capture_output=True,
                    timeout=60,
                )
        return result

    monkeypatch.setattr(ResearchService, "run", run)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    payload = _sweep(pack_path, csv_path, stamps, to_ms=stamps[23], cost_scenarios=SCENARIOS[:1])
    job_id = _run(app, csrf, session, payload)
    sweep = _sweep_body(app, csrf, session, job_id)["sweep"]
    first, second = sweep["trials"]
    # The first trial scored before the lock existed; the second meets it.
    assert first["state"] == "succeeded" and first["run"]["inputs"]["to_ms"] == stamps[23]
    assert (second["state"], second["code"]) == ("failed", "holdout_overlap")
    assert sweep["best"]["trial_id"] == "t01"
    # The best trial already scored the locked bars: no holdout run, no reveal, no confirmation.
    assert sweep["holdout"] == {
        "status": "refused",
        "code": "best_trial_scored_holdout",
        "message": (
            "The holdout locked for sma-cross on kraken SUIUSD 1h covers bars the best trial already scored: it "
            "was locked while this sweep ran. The holdout was not scored and no reveal was recorded, and the best "
            "trial is not in-sample for that lock."
        ),
        "trial_id": "t01",
        "window": None,
        "run_id": None,
        "run": None,
        "metrics": None,
        "reveal": None,
        "label": None,
    }
    assert calls["confirmations"] == 0
    (lock,) = holdout_locks_for_strategy(home, STRATEGY)
    assert lock.locked_by_job_id == "another-krellbot" and lock.reveal_count == 0
    assert all(trial["label"] == "development" for trial in sweep["trials"])
    assert _label(app, csrf, session, job_id)[1]["label"] == "development"


def test_every_trial_s_scored_bars_meet_a_mid_sweep_lock_even_one_that_read_other_bytes(
    home: Path, monkeypatch
) -> None:
    csv_path, pack_path, stamps = _inputs(home, [{"path": "risk.stop.pct", "type": "number", "values": [5, 50]}])
    sweep_bytes = csv_path.read_bytes()
    # The same dataset without its last two bars (22 and 23).
    shorter = b"".join(sweep_bytes.splitlines(keepends=True)[:-2])
    original = ResearchService.run
    calls = {"trials": 0, "confirmations": 0}

    def run(self, request, **kwargs):
        if request.confirmation:
            calls["confirmations"] += 1
            return original(self, request, **kwargs)
        calls["trials"] += 1
        if calls["trials"] == 1:
            # The dataset is edited before the first trial reads it, and restored once it has.
            csv_path.write_bytes(shorter)
            try:
                return original(self, request, **kwargs)
            finally:
                csv_path.write_bytes(sweep_bytes)
        result = original(self, request, **kwargs)
        # Once the second trial has scored bars 22 and 23, another process locks them.
        subprocess.run(
            [sys.executable, "-c", _LOCK_ELSEWHERE, str(home), str(stamps[22]), str(stamps[23])],
            check=True,
            capture_output=True,
            timeout=60,
        )
        return result

    monkeypatch.setattr(ResearchService, "run", run)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    payload = _sweep(pack_path, csv_path, stamps, to_ms=stamps[23], cost_scenarios=SCENARIOS[:1])
    job_id = _run(app, csrf, session, payload)
    sweep = _sweep_body(app, csrf, session, job_id)["sweep"]
    first, second = sweep["trials"]
    # The first trial read other bytes and keeps no result; the second scored bars 3 to 23 and is best.
    assert (first["state"], first["code"]) == ("failed", "dataset_changed")
    assert first["run"]["inputs"]["data_manifest_sha256"] == hashlib.sha256(shorter).hexdigest()
    assert second["state"] == "succeeded" and sweep["best"]["trial_id"] == "t02"
    # The sweep's coverage describes its own bytes, never the bytes no kept trial was tied to.
    assert sweep["coverage"]["data_manifest_sha256"] == hashlib.sha256(sweep_bytes).hexdigest()
    assert sweep["coverage"]["last_bar_ms"] == stamps[23]
    # The best trial scored the bars locked mid-sweep: no holdout run, no reveal, no confirmation.
    holdout = sweep["holdout"]
    assert (holdout["status"], holdout["code"], holdout["trial_id"]) == ("refused", "best_trial_scored_holdout", "t02")
    assert holdout["message"].startswith(
        "The holdout locked for sma-cross on kraken SUIUSD 1h covers bars the best trial already scored"
    )
    assert (holdout["run"], holdout["metrics"], holdout["reveal"], holdout["label"]) == (None, None, None, None)
    assert calls["confirmations"] == 0
    (lock,) = holdout_locks_for_strategy(home, STRATEGY)
    assert lock.locked_by_job_id == "another-krellbot" and lock.reveal_count == 0
    assert _label(app, csrf, session, job_id)[1]["label"] == "development"


def test_a_lock_over_bars_only_a_trial_that_read_other_bytes_scored_still_refuses_the_holdout(
    home: Path, monkeypatch
) -> None:
    csv_path, pack_path, stamps = _inputs(home, [{"path": "risk.stop.pct", "type": "number", "values": [5, 50]}])
    sweep_bytes = csv_path.read_bytes()
    beyond = stamps[23] + 3_600_000
    # One more bar after the sweep's own last one, with no gap: a dataset that reaches further.
    longer = sweep_bytes + f"{beyond},6.30,6.35,6.25,6.32,300\n".encode()
    original = ResearchService.run
    calls = {"trials": 0}

    def run(self, request, **kwargs):
        if request.confirmation:
            return original(self, request, **kwargs)
        calls["trials"] += 1
        if calls["trials"] == 1:
            csv_path.write_bytes(longer)
            try:
                return original(self, request, **kwargs)
            finally:
                csv_path.write_bytes(sweep_bytes)
        result = original(self, request, **kwargs)
        # Only the first trial, on the other bytes, scored the bar one hour past the sweep's last one.
        subprocess.run(
            [sys.executable, "-c", _LOCK_ELSEWHERE, str(home), str(beyond), str(beyond)],
            check=True,
            capture_output=True,
            timeout=60,
        )
        return result

    monkeypatch.setattr(ResearchService, "run", run)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    payload = _sweep(pack_path, csv_path, stamps, to_ms=beyond, cost_scenarios=SCENARIOS[:1])
    job_id = _run(app, csrf, session, payload)
    sweep = _sweep_body(app, csrf, session, job_id)["sweep"]
    assert [t["state"] for t in sweep["trials"]] == ["failed", "succeeded"]
    holdout = sweep["holdout"]
    assert (holdout["status"], holdout["code"], holdout["run"], holdout["reveal"]) == (
        "refused",
        "best_trial_scored_holdout",
        None,
        None,
    )
    assert holdout["message"] == (
        "The holdout locked for sma-cross on kraken SUIUSD 1h covers bars a trial of this sweep already scored: it "
        "was locked while the sweep ran. The holdout was not scored and no reveal was recorded, and the selection is "
        "not in-sample for that lock."
    )
    (lock,) = holdout_locks_for_strategy(home, STRATEGY)
    assert lock.reveal_count == 0


def test_a_trial_whose_scored_bars_cannot_be_known_keeps_the_holdout_unscored(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _inputs(home, [{"path": "risk.stop.pct", "type": "number", "values": [5, 50]}])
    original = ResearchService.run

    def run(self, request, **kwargs):
        if not request.confirmation and (request.pack or {}).get("risk", {}).get("stop", {}).get("pct") == 50:
            raise RuntimeError("the second trial raised")
        return original(self, request, **kwargs)

    monkeypatch.setattr(ResearchService, "run", run)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    payload = _sweep(pack_path, csv_path, stamps, cost_scenarios=SCENARIOS[:1], **_holdout(stamps))
    job_id = _run(app, csrf, session, payload)
    sweep = _sweep_body(app, csrf, session, job_id)["sweep"]
    assert [(t["state"], t["code"]) for t in sweep["trials"]] == [("succeeded", None), ("failed", "job_failed")]
    # Which bars the raising trial scored is unknown, so nothing shows the holdout was untouched.
    assert sweep["holdout"] == {
        "status": "refused",
        "code": "best_trial_scored_holdout",
        "message": (
            "Krellbot cannot tell which bars every trial of this sweep scored (a trial failed, or the dataset "
            "changed while the sweep ran), so it cannot show they missed the holdout locked for sma-cross on "
            "kraken SUIUSD 1h. The holdout was not scored and no reveal was recorded."
        ),
        "trial_id": "t01",
        "window": None,
        "run_id": None,
        "run": None,
        "metrics": None,
        "reveal": None,
        "label": None,
    }
    (lock,) = holdout_locks_for_strategy(home, STRATEGY)
    assert lock.reveal_count == 0


def test_a_best_trial_whose_scored_window_is_unknown_never_has_its_holdout_scored(home: Path) -> None:
    _csv, pack_path, stamps = _inputs(home)
    record_holdout_lock(
        home,
        HoldoutLockKey(STRATEGY, "kraken", "SUIUSD", "1h"),
        holdout_from_ms=stamps[22],
        holdout_to_ms=stamps[23],
        locked_at="2026-12-01T00:00:00Z",
        job_id="lock",
        run_id=None,
    )
    trial, *_rest = plan_trials(
        json.loads(pack_path.read_text(encoding="utf-8")), {"selection_metric": "total_return_pct"}
    )
    best = {"run": {"inputs": {"venue": "kraken", "pair": "SUIUSD", "tf": "1h"}}}
    # Without the bars the trials scored, nothing shows the best trial missed the lock: refuse, run nothing.
    holdout = JobManager(home=home)._score_sweep_holdout(trial, best, None, {}, {}, "0" * 64, None, None, {}, None)
    assert (holdout["status"], holdout["code"], holdout["run"], holdout["reveal"]) == (
        "refused",
        "best_trial_scored_holdout",
        None,
        None,
    )
    (lock,) = holdout_locks_for_strategy(home, STRATEGY)
    assert lock.reveal_count == 0


def test_a_cancel_after_the_holdout_run_scores_and_before_its_reveal_records_no_reveal(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _inputs(home, [{"path": "risk.stop.pct", "type": "number", "values": [5, 50]}])
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    manager = app.state.krellbot.jobs
    original = ResearchService.run
    scored: list[bool] = []

    def run(self, request, **kwargs):
        result = original(self, request, **kwargs)
        if request.confirmation:
            # The holdout run has scored and passed its last checkpoint; its reveal is not yet recorded.
            scored.append(result.ok)
            _cancel_every_job(manager)
        return result

    monkeypatch.setattr(ResearchService, "run", run)
    payload = _sweep(pack_path, csv_path, stamps, cost_scenarios=SCENARIOS[:1], **_holdout(stamps))
    job_id = _run(app, csrf, session, payload, expect="cancelled")
    assert scored == [True]
    sweep = _sweep_body(app, csrf, session, job_id)["sweep"]
    holdout = sweep["holdout"]
    assert (holdout["status"], holdout["code"], holdout["metrics"], holdout["reveal"]) == (
        "not_scored",
        "cancelled",
        None,
        None,
    )
    assert holdout["run"]["state"] == "cancelled" and holdout["run"]["receipt_canonical_sha256"] is None
    assert holdout["label"] == "confirmation cancelled — no reveal recorded"
    assert sweep["note"] is None
    (lock,) = holdout_locks_for_strategy(home, STRATEGY)
    assert lock.reveal_count == 0
    assert _label(app, csrf, session, job_id)[1]["label"] == "confirmation cancelled — no reveal recorded"


def test_a_cancel_that_lands_while_a_cost_rerun_trial_runs_keeps_no_result_for_it(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _inputs(home, [{"path": "risk.stop.pct", "type": "number", "values": [5, 50]}])
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    manager = app.state.krellbot.jobs
    original = ResearchService.cost_rerun
    fired: list[int] = []

    def cost_rerun(self, request, **kwargs):
        # A cost rerun reaches no checkpoint: only the keep step can see the cancel.
        result = original(self, request, **kwargs)
        if not fired:
            fired.append(1)
            _cancel_every_job(manager)
        return result

    monkeypatch.setattr(ResearchService, "cost_rerun", cost_rerun)
    job_id = _run(
        app, csrf, session, _sweep(pack_path, csv_path, stamps, cost_scenarios=SCENARIOS[:2]), expect="cancelled"
    )
    sweep = _sweep_body(app, csrf, session, job_id)["sweep"]
    assert [t["state"] for t in sweep["trials"]] == ["succeeded", "cancelled", "cancelled", "cancelled"]
    cut = sweep["trials"][1]
    assert (cut["code"], cut["message"], cut["metrics"]) == (
        "cancelled",
        "The sweep was cancelled before this trial's result was kept.",
        None,
    )
    assert cut["run"]["state"] == "cancelled" and cut["run"]["receipt_canonical_sha256"] is None


def test_a_cancel_after_the_reveal_is_recorded_reads_cancelled_and_says_why_the_holdout_stands(
    home: Path, monkeypatch
) -> None:
    csv_path, pack_path, stamps = _inputs(home, [{"path": "risk.stop.pct", "type": "number", "values": [5, 50]}])
    real = JobManager._persist_sweep

    def persist(self, job_id, ledger, results):
        holdout = results.get("holdout")
        if isinstance(holdout, dict) and holdout.get("status") == "scored":
            # The reveal is on record; nothing is left for a cancel to stop.
            self.cancel(job_id)
        return real(self, job_id, ledger, results)

    monkeypatch.setattr(JobManager, "_persist_sweep", persist)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    payload = _sweep(pack_path, csv_path, stamps, cost_scenarios=SCENARIOS[:1], **_holdout(stamps))
    job_id = _run(app, csrf, session, payload, expect="cancelled")
    body = _sweep_body(app, csrf, session, job_id)
    sweep = body["sweep"]
    assert body["state"] == "cancelled" and sweep["complete"] is True
    assert sweep["holdout"]["status"] == "scored" and sweep["holdout"]["reveal"]["count"] == 1
    assert (
        sweep["note"]
        == research_sweep.CANCELLED_AFTER_HOLDOUT_NOTE
        == (
            "The cancel arrived after the holdout was scored and its reveal recorded, so it stopped nothing: "
            "every trial and the holdout result are on record."
        )
    )
    (lock,) = holdout_locks_for_strategy(home, STRATEGY)
    assert lock.reveal_count == 1
    assert _label(app, csrf, session, job_id)[1]["label"] == "confirmation — holdout revealed 1 time"


@pytest.mark.parametrize(
    "body",
    [
        pytest.param("{not json", id="malformed"),
        pytest.param("[" * 100_000 + "]" * 100_000, id="nested-too-deep"),
        pytest.param("[1, 2]", id="not-an-object"),
        pytest.param(b"\xff\xfe{}", id="not-utf8"),
        pytest.param(None, id="missing"),
    ],
)
def test_a_pack_that_cannot_be_read_as_json_is_refused_with_400_before_any_job_exists(home: Path, body) -> None:
    csv_path, _pack, stamps = _inputs(home)
    target = home / "inputs" / "unreadable.json"
    if isinstance(body, bytes):
        target.write_bytes(body)
    elif body is not None:
        target.write_text(body, encoding="utf-8")
    app = _build_app(home, runner=lambda _req: pytest.fail("an unreadable pack must never run"))
    csrf, session = _bootstrap_session(app)
    status, refusal = _submit_job(app, csrf, session, _sweep(target, csv_path, stamps))
    assert (status, refusal) == (
        400,
        {"schema_version": "1", "code": "invalid_pack", "message": SWEEP_PACK_UNREADABLE_MESSAGE},
    )
    assert SWEEP_PACK_UNREADABLE_MESSAGE == (
        "The strategy's pack could not be read as a JSON object, so the sweep cannot be sized. "
        "Check the pack path or open the saved revision again."
    )
    text = json.dumps(refusal)
    assert str(home) not in text and "Recursion" not in text and "Error" not in text
    _assert_no_job(app, home, csrf, session)


# ---------------------------------------------------------------------------
# 6. The neighbour view and the best per cost scenario
# ---------------------------------------------------------------------------


def test_the_neighbour_view_lists_the_trials_one_declared_step_from_the_best(home: Path) -> None:
    csv_path, pack_path, stamps = _inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _sweep(pack_path, csv_path, stamps))
    sweep = _sweep_body(app, csrf, session, job_id)["sweep"]
    by = _trials_by_params(sweep["trials"])
    stop, account = sweep["neighbours"]
    # The best is (5, 100): on the stop axis 2 and 50 are one step away; on
    # the account axis 50 is, and 100 is the last value listed.
    assert (stop["path"], stop["best_value"]) == ("risk.stop.pct", 5)
    assert stop["lower"]["trial_id"] == by[(2, 100)]["trial_id"] and stop["lower"]["value"] == 2
    assert stop["higher"]["trial_id"] == by[(50, 100)]["trial_id"] and stop["higher"]["value"] == 50
    assert stop["lower"]["metric_value"] == by[(2, 100)]["metrics"]["total_return_pct"]
    assert (account["path"], account["best_value"]) == ("risk.max_account_pct", 100)
    assert account["lower"]["trial_id"] == by[(5, 50)]["trial_id"] and account["lower"]["value"] == 50
    assert account["higher"] is None
    # Every neighbour is at the best trial's cost scenario.
    assert {n["cost_scenario"] for n in (stop["lower"], stop["higher"], account["lower"])} == {0}


def test_the_best_parameters_under_each_cost_scenario(home: Path) -> None:
    csv_path, pack_path, stamps = _inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _sweep(pack_path, csv_path, stamps))
    sweep = _sweep_body(app, csrf, session, job_id)["sweep"]
    rows = sweep["best_by_cost_scenario"]
    assert [(row["index"], row["fee_bps"], row["slippage_bps"]) for row in rows] == [
        (0, 10, 20),
        (1, 0, 0),
        (2, 50, 50),
    ]
    for row in rows:
        at = [t for t in sweep["trials"] if t["cost_scenario"] == row["index"]]
        top = max(t["metrics"]["total_return_pct"] for t in at)
        earliest = next(t for t in at if t["metrics"]["total_return_pct"] == top)
        assert row["best"]["trial_id"] == earliest["trial_id"]
        assert row["best"]["parameters"] == earliest["parameters"]
        assert row["best"]["metric_value"] == top
    assert rows[0]["best"]["trial_id"] == sweep["best"]["trial_id"]
    # Costs cut the return: the best at zero cost beats the best at 50 bps.
    assert rows[1]["best"]["metric_value"] > rows[0]["best"]["metric_value"] > rows[2]["best"]["metric_value"]


def test_selection_ties_go_to_the_earliest_trial_and_nulls_never_win() -> None:
    def entry(index: int, value, scenario: int = 0, state: str = "succeeded") -> dict:
        return {
            "trial_id": f"t{index + 1:02d}",
            "index": index,
            "parameters": {"p": index},
            "grid_position": [index],
            "cost_scenario": scenario,
            "state": state,
            "code": None,
            "run_id": None,
            "metrics": {"total_return_pct": value, "max_drawdown_pct": value},
        }

    entries = [
        entry(0, None),
        entry(1, 3.0),
        entry(2, float("nan")),
        entry(3, 3.0),
        entry(4, 9.0, state="failed"),
        entry(5, 9.0, scenario=1),
        entry(6, 1.0),
    ]
    assert best_trial(entries, "total_return_pct", 0)["trial_id"] == "t02"
    assert best_trial(entries, "max_drawdown_pct", 0)["trial_id"] == "t07"
    assert best_trial(entries, "total_return_pct", 1)["trial_id"] == "t06"
    assert best_trial(entries[:1], "total_return_pct", 0) is None
    rows = best_by_cost_scenario(entries, [{"index": 0}, {"index": 1}, {"index": 2}], "total_return_pct")
    assert [None if row["best"] is None else row["best"]["trial_id"] for row in rows] == ["t02", "t06", None]
    # One declared parameter of seven values; the best is at value index 1.
    declared = [{"path": "p", "type": "integer", "values": list(range(7))}]
    (view,) = neighbour_view(entries, declared, entries[1], "total_return_pct")
    assert view["lower"]["trial_id"] == "t01" and view["lower"]["metric_value"] is None
    assert view["higher"]["trial_id"] == "t03" and view["higher"]["metric_value"] is None
    (edge,) = neighbour_view(entries, declared, entries[0], "total_return_pct")
    assert edge["lower"] is None and edge["higher"]["trial_id"] == "t02"


# ---------------------------------------------------------------------------
# 7. The route: its gate, its 404s, and no path or exception text
# ---------------------------------------------------------------------------


def test_the_sweep_route_keeps_the_read_gate_and_answers_unknown_and_other_jobs_plainly(home: Path) -> None:
    csv_path, pack_path, stamps = _inputs(home, [{"path": "risk.stop.pct", "type": "number", "values": [5, 50]}])
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    sweep_id = _run(app, csrf, session, _sweep(pack_path, csv_path, stamps, cost_scenarios=SCENARIOS[:1]))
    path = f"/api/v1/jobs/{sweep_id}/sweep"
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
    status, _h, _b, _c = asgi_call(app, method="POST", path=path, headers=_read_headers(csrf, session))
    assert status == 405

    headers = _read_headers(csrf, session)
    for unknown in ("no-such-job", "..", "%2e%2e", f"{sweep_id}x", "..%5Cresearch-jobs"):
        assert _get(app, f"/api/v1/jobs/{unknown}/sweep", headers) == (
            404,
            {"code": "not_found", "message": "job not found"},
        )
    single = {
        "kind": "research.backtest",
        "correlation_id": "single",
        "pack_path": str(pack_path),
        "dataset_csv": str(csv_path),
        "venue": "kraken",
    }
    single_id = _run(app, csrf, session, single)
    assert _get(app, f"/api/v1/jobs/{single_id}/sweep", headers) == (404, NOT_A_SWEEP)
    # Files that are gone read unavailable, never a guess.
    (home / "research-sweeps" / sweep_id / "results.json").unlink()
    assert _get(app, path, headers) == (404, SWEEP_UNAVAILABLE)
    # Without its files a sweep cannot say whether it revealed the holdout, so it has no label.
    assert _get(app, f"/api/v1/jobs/{sweep_id}/label", headers) == (
        404,
        {"code": "label_unavailable", "message": "This job has no run record to label yet."},
    )


def test_a_sweep_folder_is_built_only_from_a_known_well_formed_job_id(home: Path) -> None:
    manager = JobManager(home=home)
    assert manager._sweep_dir("../x") is None
    assert manager._sweep_dir("a/b") is None
    assert manager._sweep_dir("") is None
    assert manager._sweep_dir("abc_DEF-123") == home / "research-sweeps" / "abc_DEF-123"
    # A caller's id never reaches a path: an unknown id is not looked for on disk.
    (home / "research-sweeps" / "planted").mkdir(parents=True)
    for name in ("ledger.json", "results.json"):
        (home / "research-sweeps" / "planted" / name).write_text('{"job_id": "planted"}', encoding="utf-8")
    assert manager.sweep_for("planted") is None


def test_no_response_or_sweep_file_names_a_path_or_exception_text(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _inputs(home)
    (home / "datasets.json").write_text(json.dumps({"fixture": str(csv_path)}), encoding="utf-8")
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    ok = _run(
        app,
        csrf,
        session,
        {
            **{k: v for k, v in _sweep(pack_path, csv_path, stamps).items() if k != "dataset_csv"},
            "dataset_id": "fixture",
            **_holdout(stamps),
        },
    )
    missing_data = _run(app, csrf, session, _sweep(pack_path, home / "inputs" / "missing.csv", stamps), expect="failed")
    # A pack that is gone by the time the sweep runs (the submit read it) fails the job in fixed words.
    with monkeypatch.context() as gone:
        gone.setattr(JobManager, "sweep_submit_refusal", lambda _self, _payload: None)
        missing_pack = _run(
            app, csrf, session, _sweep(home / "inputs" / "nope.json", csv_path, stamps), expect="failed"
        )
    broken = home / "inputs" / "broken.json"
    broken.write_text(json.dumps({**json.loads(pack_path.read_text()), "parameters": [{"path": "risk.nope"}]}))
    invalid_pack = _run(app, csrf, session, _sweep(broken, csv_path, stamps), expect="failed")
    errors = {
        missing_data: ("invalid_dataset", "The dataset could not be found or read, so no trial ran."),
        missing_pack: ("missing_pack", "The strategy's pack file was not found, so no trial ran."),
        invalid_pack: (
            "invalid_pack",
            "The strategy's pack or its declared parameters did not pass validation, so no trial ran.",
        ),
    }
    for job_id, (code, message) in errors.items():
        assert _get_job(app, csrf, session, job_id)[1]["error"] == {"code": code, "message": message}
        assert _get(app, f"/api/v1/jobs/{job_id}/sweep", _read_headers(csrf, session)) == (404, SWEEP_UNAVAILABLE)

    for job_id in (ok, *errors):
        texts = [
            _get_text(app, f"/api/v1/jobs/{job_id}", csrf, session),
            _get_text(app, f"/api/v1/jobs/{job_id}/sweep", csrf, session),
            _get_text(app, f"/api/v1/jobs/{job_id}/run", csrf, session),
            _get_text(app, "/api/v1/jobs", csrf, session),
        ]
        folder = home / "research-sweeps" / job_id
        if folder.exists():
            texts += [path.read_text(encoding="utf-8") for path in folder.iterdir()]
        for text in texts:
            assert str(home) not in text
            assert not any(name in text for name in ("fixture.csv", "missing.csv", "nope.json", "broken.json"))
            assert "Traceback" not in text and "Error" not in text


# ---------------------------------------------------------------------------
# 8. Determinism: a single backtest is byte-identical to main's
# ---------------------------------------------------------------------------


def test_single_backtests_stay_byte_identical_and_a_sweep_trial_scores_the_same_bytes(home: Path, monkeypatch) -> None:
    monkeypatch.setattr(receipt_module, "ENGINE_VERSION", PINNED_ENGINE_VERSION)
    # The service path: receipts, detail and receipt digests computed on main.
    _assert_pinned_receipts(home)
    cases = _determinism_cases(home)
    service = ResearchService(home)
    for name, request in cases.items():
        assert receipt_canonical_sha256(service.run(request).detail) == PINNED_DETAIL_DIGESTS[name], name

    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    single_ids: dict[str, str] = {}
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
        single_id = single_ids[name] = _run(app, csrf, session, single)
        _s, snap = _get_job(app, csrf, session, single_id)
        assert set(snap) == JOBV1_KEYS and snap["progress"] == {"done": 6, "total": 6, "unit": "phase"}
        status, stored = _get(app, f"/api/v1/jobs/{single_id}/result", _read_headers(csrf, session))
        assert status == 200 and set(stored) == {"legacy_receipt", "trace"}
        assert set(stored["legacy_receipt"]) == RECEIPT_KEYS
        assert receipt_canonical_sha256(stored["legacy_receipt"]) == PINNED_RECEIPT_DIGESTS[name], name
        assert receipt_canonical_sha256(stored) == PINNED_STORED_RESULT_DIGESTS[name], name
        job_file = json.loads((home / "research-jobs" / f"{single_id}.json").read_text(encoding="utf-8"))
        assert set(job_file) == JOB_FILE_KEYS and job_file["result"] == stored
        costs = json.loads((home / "research-costs" / f"{single_id}.json").read_text(encoding="utf-8"))
        analytics = json.loads((home / "research-analytics" / f"{single_id}.json").read_text(encoding="utf-8"))
        fills = json.loads((home / "research-fills" / f"{single_id}.json").read_text(encoding="utf-8"))
        analytics.pop("job_id")
        fills.pop("job_id")
        pinned = PINNED_SIDE_CAR_DIGESTS[name]
        assert _canonical(job_file["run"]) == pinned["run"], name
        assert _canonical(job_file["coverage"]) == pinned["coverage"], name
        assert _canonical(costs) == pinned["costs"], name
        assert _canonical(analytics) == pinned["analytics"], name
        assert _canonical(fills) == pinned["fills"], name
    assert not (home / "research-sweeps").exists()

    # A sweep of the fixture pack itself (no declared parameters: one variant)
    # at the same costs scores the very receipts a single backtest does, and its
    # trial's run id is the single job's.
    full, window = cases["full"], cases["window"]
    for name, request in (("full", full), ("window", window)):
        payload = {
            "kind": "research.sweep",
            "correlation_id": "determinism",
            "pack_path": str(request.pack_path),
            "dataset_csv": str(request.dataset_csv),
            "venue": "kraken",
            "selection_metric": "total_return_pct",
            "cost_scenarios": [{"fee_bps": 10, "slippage_bps": 20}, {"fee_bps": 20, "slippage_bps": 40}],
        }
        if request.from_ms is not None:
            payload.update(from_ms=request.from_ms, to_ms=request.to_ms)
        sweep = _sweep_body(app, csrf, session, _run(app, csrf, session, payload))["sweep"]
        nominal, stressed = sweep["trials"]
        assert nominal["parameters"] == {}
        assert nominal["run"]["receipt_canonical_sha256"] == PINNED_RECEIPT_DIGESTS[name]
        single_id = single_ids[name]
        single_record = _run_record(app, csrf, session, single_id)["run"]
        assert nominal["run_id"] == single_record["run_id"]
        # The second scenario is the M28.9 cost rerun at twice the costs: the costs side-car's stressed return.
        costs = json.loads((home / "research-costs" / f"{single_id}.json").read_text(encoding="utf-8"))
        assert (costs["stressed"]["fee_bps"], costs["stressed"]["slippage_bps"]) == (20, 40)
        assert float(costs["stressed"]["return_pct"]) == pytest.approx(
            stressed["metrics"]["total_return_pct"], abs=1e-9
        )


def test_the_cost_rerun_helper_is_shared_and_its_return_reading_is_unchanged(home: Path) -> None:
    cases = _determinism_cases(home)
    service = ResearchService(home)
    request = cases["full"]
    nominal = service.run(request)
    digest = nominal.legacy_receipt["data_manifest_sha256"]
    rerun = service.cost_rerun(request, fee_bps=0, slippage_bps=0, data_manifest_sha256=digest)
    assert rerun.ok and rerun.coverage is None and rerun.analytics is None
    from decimal import Decimal

    assert service.cost_rerun_return_pct(request, fee_bps=0, slippage_bps=0, data_manifest_sha256=digest) == Decimal(
        rerun.costs["net_return_pct"]
    )
    # Other bytes than the digest names: no result at all, and no return.
    assert service.cost_rerun(request, fee_bps=0, slippage_bps=0, data_manifest_sha256="0" * 64) is None
    assert service.cost_rerun_return_pct(request, fee_bps=0, slippage_bps=0, data_manifest_sha256="0" * 64) is None


def test_a_trial_lints_its_variant_without_re_linting_the_grid(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _inputs(home)
    calls: list[bool] = []
    real = pack_lint.check

    def spy(pack, **kwargs):
        calls.append(kwargs.get("expand_parameters", True))
        return real(pack, **kwargs)

    monkeypatch.setattr(pack_lint, "check", spy)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    _run(app, csrf, session, _sweep(pack_path, csv_path, stamps, cost_scenarios=SCENARIOS[:1]))
    # The sweep lints the whole grid once (the pack, then its nine variants);
    # each of the nine trials lints its own variant only.
    expanded = [call for call in calls if call is True]
    trials = [call for call in calls if call is False]
    assert len(trials) == 9
    assert len(expanded) == 1 + 9


# ---------------------------------------------------------------------------
# Synthetic helpers for the pure runner
# ---------------------------------------------------------------------------


def _synthetic_trials(count: int) -> list[SweepTrial]:
    pack = {
        "schema_version": 1,
        "parameters": [{"path": "risk.stop.pct", "type": "number", "values": list(range(1, count + 1))}],
    }
    trials = []
    for index in range(count):
        trials.append(
            SweepTrial(
                trial_id=f"t{index + 1:02d}",
                index=index,
                parameters={"risk.stop.pct": index + 1},
                grid_position=(index,),
                cost_scenario=0,
                fee_bps=None,
                slippage_bps=None,
                pack=pack,
                pack_sha256=f"{index:064x}",
                config_sha256=f"{index + 100:064x}",
            )
        )
    return trials


def _synthetic_documents(trials: list[SweepTrial]) -> tuple[dict, dict]:
    pack = {"parameters": trials[0].pack["parameters"]}
    results = new_results_document("job", pack, {"selection_metric": "total_return_pct"}, trials)
    return new_ledger_document("job"), results


def test_plan_trials_crosses_the_declared_grid_with_the_cost_scenarios_in_order(home: Path) -> None:
    _csv, pack_path, _stamps = _inputs(home)
    pack = json.loads(pack_path.read_text(encoding="utf-8"))
    trials = plan_trials(pack, {"selection_metric": "total_return_pct", "cost_scenarios": SCENARIOS})
    assert len(trials) == 27
    assert [t.trial_id for t in trials][:4] == ["t01", "t02", "t03", "t04"]
    assert [t.cost_scenario for t in trials[:6]] == [0, 1, 2, 0, 1, 2]
    assert trials[0].grid_position == (0, 0) and trials[26].grid_position == (2, 2)
    # Each variant is the pack with its declared numbers set; nothing else changes.
    for trial in trials:
        assert trial.pack["risk"]["stop"]["pct"] == trial.parameters["risk.stop.pct"]
        assert trial.pack["risk"]["max_account_pct"] == trial.parameters["risk.max_account_pct"]
        assert trial.pack["parameters"] == pack["parameters"] and trial.pack["entry"] == pack["entry"]
    # The variant with the pack's own numbers is the pack itself.
    own = next(t for t in trials if t.parameters == _params(50, 100))
    assert own.pack == pack
    assert len({t.pack_sha256 for t in trials}) == 9 and len({t.config_sha256 for t in trials}) == 27
    assert pack == json.loads(pack_path.read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def _sweep_http_requests():
    """Bound loopback socket churn across the polling requests in each sweep."""
    from tests.asgi_loop import request_scope

    with request_scope():
        yield
