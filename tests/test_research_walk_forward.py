"""A walk-forward runs rolling in-sample / out-of-sample folds over the sweep's grid (M29.10).

A ``research.walk_forward`` job lays its folds out over the dataset's bars:
fold k has ``in_sample_bars`` bars starting at bar (k - 1) * out_of_sample_bars
and then the ``out_of_sample_bars`` bars right after them. On each fold's
in-sample window it runs M29.9's grid, picks the best variant by M29.9's rule,
and scores that variant once on the fold's out-of-sample window. Every trial
goes into the M29.9 trial store and ledger. A fold window over the locked
holdout (M29.6) is refused before any job exists, and a lock set by another
Krellbot mid-run stops further out-of-sample scoring. A walk-forward never
scores the holdout or records a reveal, every run of it reads development,
and the pack evidence record (M29.11) never counts its out-of-sample folds
as out-of-sample. ``GET /api/v1/jobs/{id}/walk-forward`` serves it behind the
read gate. A single research.backtest stays byte-identical to main's.

Every candle below is synthetic local data, never market data, and every
number is a simulated backtest figure, never market performance.
"""

from __future__ import annotations

import copy
import json
import subprocess
import sys
import threading
import time
from decimal import Decimal
from pathlib import Path

import pytest

import krellbot.backtest.receipt as receipt_module
from krellbot.api import jobs as jobs_module
from krellbot.api.jobs import (
    JOB_KIND_RESEARCH_WALK_FORWARD,
    MULTI_RUN_JOB_KINDS,
    SUPPORTED_JOB_KINDS,
    UNSUPPORTED_KIND_MESSAGE,
    JobManager,
    compute_run_id,
    receipt_canonical_sha256,
)
from krellbot.application import pack_evidence
from krellbot.application import research_walk_forward as wf
from krellbot.application.research import ResearchService
from krellbot.application.research_batch import MAX_BATCH_MEMBERS
from krellbot.application.research_sweep import (
    MAX_COST_SCENARIOS,
    MAX_SWEEP_TRIALS,
    SWEEP_WALL_TIME_LIMIT_S,
    best_trial,
)
from krellbot.application.strategy import StrategyDraftService
from krellbot.data.cache import Candle
from krellbot.pack import parameters as pack_parameters
from krellbot.research import experiments
from krellbot.research.holdout import HoldoutOverlap, assert_disjoint
from krellbot.research.holdout_locks import (
    HoldoutLockKey,
    holdout_locks_for_strategy,
    record_holdout_lock,
)
from krellbot.research.run_label import LABEL_DEVELOPMENT, run_label
from tests.test_ns06_api import TEST_PORT, _post_json, asgi_call
from tests.test_ns06_jobs import (
    _auth_headers,
    _bootstrap_session,
    _build_app,
    _cancel_job,
    _get_job,
    _submit_job,
)
from tests.test_research_coverage_manifest import (
    PINNED_ENGINE_VERSION,
    PINNED_RECEIPT_DIGESTS,
    _assert_pinned_receipts,
    _determinism_inputs,
)
from tests.test_research_sweep_trial_ledger import (
    _LOCK_ELSEWHERE,
    LEDGER_RECORD_KEYS,
    PINNED_SIDE_CAR_DIGESTS,
    SHA256,
    STRATEGY,
    _canonical,
    _get,
    _get_text,
    _inputs,
    _read_headers,
    _run,
    _run_record,
    _scored_windows,
    _wait_terminal,
)

# One declared parameter, three values: three variants, one trial each per fold.
GRID = [{"path": "risk.max_account_pct", "type": "integer", "values": [25, 50, 100]}]
# The default plan over bars 0 to 21: six in-sample bars, four out-of-sample bars, four folds.
IN_BARS, OUT_BARS = 6, 4
# Each fold's (in-sample first, in-sample last, out-of-sample first, out-of-sample last) bar.
FOLD_BARS = [(0, 5, 6, 9), (4, 9, 10, 13), (8, 13, 14, 17), (12, 17, 18, 21)]

WALK_FORWARD_BODY_KEYS = {"schema_version", "job_id", "state", "walk_forward"}
VIEW_KEYS = {
    "basis",
    "labels",
    "out_of_sample",
    "plan",
    "selection",
    "trial_count",
    "complete",
    "stopped",
    "note",
    "folds",
    "aggregate",
    "gap_rule",
    "ledger",
}
FOLD_VIEW_KEYS = {
    "fold",
    "in_sample",
    "out_of_sample",
    "chosen",
    "in_sample_metrics",
    "out_of_sample_result",
    "gap",
    "sweep",
}
OUT_OF_SAMPLE_RESULT_KEYS = {
    "status",
    "code",
    "message",
    "run_id",
    "run",
    "metrics",
    "coverage",
    "label",
    "kind",
    "words",
}
NOT_A_WALK_FORWARD = {"code": "not_a_walk_forward", "message": "This job is not a walk-forward."}
WALK_FORWARD_UNAVAILABLE = {"code": "walk_forward_unavailable", "message": "This walk-forward has no recorded folds."}
SELECTABLE = ("total_return_pct", "cagr_pct", "max_drawdown_pct", "return_to_dd")


# ---------------------------------------------------------------------------
# Inputs and API helpers
# ---------------------------------------------------------------------------


def _wf_inputs(home: Path, parameters: list | None = None) -> tuple[Path, Path, list[int]]:
    return _inputs(home, GRID if parameters is None else parameters)


def _walk_forward(pack_path: Path | None, csv_path: Path, stamps: list[int], **overrides) -> dict:
    """A walk-forward over bars 0 to 21: four folds of six in-sample and four out-of-sample bars."""

    payload: dict = {
        "kind": "research.walk_forward",
        "correlation_id": "walk-forward",
        "dataset_csv": str(csv_path),
        "venue": "kraken",
        "from_ms": stamps[0],
        "to_ms": stamps[21],
        "in_sample_bars": IN_BARS,
        "out_of_sample_bars": OUT_BARS,
        "selection_metric": "total_return_pct",
        "fee_bps": 10,
        "slippage_bps": 20,
    }
    if pack_path is not None:
        payload["pack_path"] = str(pack_path)
    payload.update(overrides)
    return {key: value for key, value in payload.items() if value is not None}


def _walk_forward_body(app, csrf: str, session: str, job_id: str) -> dict:
    status, body = _get(app, f"/api/v1/jobs/{job_id}/walk-forward", _read_headers(csrf, session))
    assert status == 200, body
    assert set(body) == WALK_FORWARD_BODY_KEYS and body["job_id"] == job_id
    view = body["walk_forward"]
    assert set(view) == VIEW_KEYS
    for fold in view["folds"]:
        assert set(fold) == FOLD_VIEW_KEYS
        assert set(fold["out_of_sample_result"]) == OUT_OF_SAMPLE_RESULT_KEYS
    return body


def _files(home: Path, job_id: str) -> tuple[dict, dict]:
    folder = home / "research-sweeps" / job_id
    assert sorted(path.name for path in folder.iterdir()) == ["ledger.json", "walk-forward.json"]
    return (
        json.loads((folder / "ledger.json").read_text(encoding="utf-8")),
        json.loads((folder / "walk-forward.json").read_text(encoding="utf-8")),
    )


def _assert_no_job(app, home: Path, csrf: str, session: str) -> None:
    status, listed = _get(app, "/api/v1/jobs", _read_headers(csrf, session))
    assert status == 200 and listed["jobs"] == []
    assert not (home / "research-jobs").exists() or list((home / "research-jobs").iterdir()) == []
    assert not (home / "research-sweeps").exists()


def _lock_elsewhere(home: Path, first_ms: int, last_ms: int) -> None:
    """Another Krellbot on the same home locks the holdout, through the store."""

    subprocess.run(
        [sys.executable, "-c", _LOCK_ELSEWHERE, str(home), str(first_ms), str(last_ms)],
        check=True,
        capture_output=True,
        timeout=60,
    )


def _lock(home: Path, first_ms: int, last_ms: int) -> None:
    record_holdout_lock(
        home,
        HoldoutLockKey(STRATEGY, "kraken", "SUIUSD", "1h"),
        holdout_from_ms=first_ms,
        holdout_to_ms=last_ms,
        locked_at="2026-12-01T00:00:00Z",
        job_id="lock",
        run_id=None,
    )


def _reveal_count(home: Path) -> int:
    locks = holdout_locks_for_strategy(home, STRATEGY)
    return sum(lock.reveal_count for lock in locks)


def _on_run(monkeypatch, after) -> dict:
    """Call ``after(request, result)`` once each research run returns; count the runs and confirmations."""

    calls = {"runs": 0, "confirmations": 0}
    original = ResearchService.run

    def run(self, request, **kwargs):
        if request.confirmation:
            calls["confirmations"] += 1
        result = original(self, request, **kwargs)
        calls["runs"] += 1
        after(request, result)
        return result

    monkeypatch.setattr(ResearchService, "run", run)
    return calls


def _decimal_text(value) -> str | None:
    """A receipt metric as exact text, the way the hand reference below spells it."""

    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    return format(Decimal(repr(value)), "f")


def _all_runs(view: dict) -> list[dict]:
    runs = []
    for fold in view["folds"]:
        runs += [trial["run"] for trial in fold["sweep"]["trials"] if trial["run"] is not None]
        if fold["out_of_sample_result"]["run"] is not None:
            runs.append(fold["out_of_sample_result"]["run"])
    return runs


# ---------------------------------------------------------------------------
# 1. The kind and the caps
# ---------------------------------------------------------------------------


def test_research_walk_forward_is_a_supported_multi_run_kind() -> None:
    assert JOB_KIND_RESEARCH_WALK_FORWARD == "research.walk_forward"
    assert JOB_KIND_RESEARCH_WALK_FORWARD in SUPPORTED_JOB_KINDS
    assert JOB_KIND_RESEARCH_WALK_FORWARD in MULTI_RUN_JOB_KINDS
    assert "research.walk_forward" in UNSUPPORTED_KIND_MESSAGE


def test_the_caps_reuse_the_sweep_s_and_the_fold_cap_is_a_batch_s() -> None:
    # At most eight folds: a batch's window cap.
    assert wf.MAX_WALK_FORWARD_FOLDS == MAX_BATCH_MEMBERS == 8
    # Each fold's grid is a sweep's: 64 trials (the pack format's grid cap), nine cost scenarios.
    assert MAX_SWEEP_TRIALS == pack_parameters.MAX_VARIANTS == 64
    assert MAX_COST_SCENARIOS == 9
    # So one walk-forward runs at most 512 in-sample trials and 8 out-of-sample runs.
    assert wf.MAX_WALK_FORWARD_FOLDS * MAX_SWEEP_TRIALS == 512
    # Fifteen minutes of wall time for the whole walk-forward, on the sweep's clock.
    assert SWEEP_WALL_TIME_LIMIT_S == 900
    assert wf.WALK_FORWARD_PROGRESS_UNIT == "trial"
    # A walk-forward is one job: the queue's limits are unchanged.
    assert (jobs_module.MAX_RUNNING_JOBS, jobs_module.MAX_QUEUED_JOBS) == (1, 4)


def test_more_folds_than_the_cap_is_refused_with_400_and_the_arithmetic(home: Path) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    app = _build_app(home, runner=lambda _req: pytest.fail("a refused walk-forward must never run"))
    csrf, session = _bootstrap_session(app)
    payload = _walk_forward(pack_path, csv_path, stamps, to_ms=stamps[23], in_sample_bars=2, out_of_sample_bars=2)
    status, body = _submit_job(app, csrf, session, payload)
    assert (status, body) == (
        400,
        {
            "schema_version": "1",
            "code": "walk_forward_too_many_folds",
            "message": (
                "This walk-forward would run 11 folds: the window holds 24 bars, and after the first 2 in-sample bars "
                "the other 22 hold 11 out-of-sample windows of 2 bars (22 / 2, rounded down). At most 8 folds are "
                "allowed. Narrow the window or use more out-of-sample bars per fold."
            ),
        },
    )
    _assert_no_job(app, home, csrf, session)


def test_a_window_too_short_for_one_fold_is_refused_with_400_and_the_arithmetic(home: Path) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    app = _build_app(home, runner=lambda _req: pytest.fail("a refused walk-forward must never run"))
    csrf, session = _bootstrap_session(app)
    payload = _walk_forward(pack_path, csv_path, stamps, in_sample_bars=20, out_of_sample_bars=10)
    status, body = _submit_job(app, csrf, session, payload)
    assert (status, body["code"]) == (400, "walk_forward_too_short"), body
    assert body["message"] == (
        "This walk-forward needs at least 30 bars in its window (20 in-sample plus 10 out-of-sample), but the window "
        "holds 22. Widen the window or use fewer bars per fold."
    )
    _assert_no_job(app, home, csrf, session)


def test_a_fold_grid_over_64_trials_is_refused_with_400_before_any_job_exists(home: Path) -> None:
    eight = [2, 3, 4, 5, 10, 20, 30, 50]
    csv_path, pack_path, stamps = _wf_inputs(home, [{"path": "risk.stop.pct", "type": "number", "values": eight}])
    app = _build_app(home, runner=lambda _req: pytest.fail("a refused walk-forward must never run"))
    csrf, session = _bootstrap_session(app)
    scenarios = [{"fee_bps": fee, "slippage_bps": 5} for fee in range(9)]
    payload = _walk_forward(pack_path, csv_path, stamps, fee_bps=None, slippage_bps=None, cost_scenarios=scenarios)
    status, body = _submit_job(app, csrf, session, payload)
    assert (status, body) == (
        400,
        {
            "schema_version": "1",
            "code": "walk_forward_too_large",
            "message": (
                "Each fold of this walk-forward would run 72 trials (8 parameter combinations times 9 cost scenarios); "
                "at most 64 are allowed. Declare fewer values or list fewer cost scenarios."
            ),
        },
    )
    _assert_no_job(app, home, csrf, session)
    # A saved revision is sized the same way.
    revision = StrategyDraftService(home=home).create(json.loads(pack_path.read_text(encoding="utf-8")))
    payload = {**{k: v for k, v in payload.items() if k != "pack_path"}, "revision_id": revision["revision_id"]}
    status, body = _submit_job(app, csrf, session, payload)
    assert (status, body["code"]) == (400, "walk_forward_too_large"), body
    _assert_no_job(app, home, csrf, session)


@pytest.mark.parametrize(
    "overrides, code, message",
    [
        (
            {"in_sample_bars": None},
            "invalid_walk_forward",
            "in_sample_bars must be a whole number of bars from 1 to 1000000.",
        ),
        (
            {"in_sample_bars": 0},
            "invalid_walk_forward",
            "in_sample_bars must be a whole number of bars from 1 to 1000000.",
        ),
        (
            {"in_sample_bars": True},
            "invalid_walk_forward",
            "in_sample_bars must be a whole number of bars from 1 to 1000000.",
        ),
        (
            {"in_sample_bars": "6"},
            "invalid_walk_forward",
            "in_sample_bars must be a whole number of bars from 1 to 1000000.",
        ),
        (
            {"in_sample_bars": 6.0},
            "invalid_walk_forward",
            "in_sample_bars must be a whole number of bars from 1 to 1000000.",
        ),
        (
            {"out_of_sample_bars": 1_000_001},
            "invalid_walk_forward",
            "out_of_sample_bars must be a whole number of bars from 1 to 1000000.",
        ),
        (
            {"out_of_sample_bars": -4},
            "invalid_walk_forward",
            "out_of_sample_bars must be a whole number of bars from 1 to 1000000.",
        ),
        ({"step_bars": 2}, "invalid_walk_forward", wf.WALK_FORWARD_STEP_MESSAGE),
        ({"step_bars": "4"}, "invalid_walk_forward", wf.WALK_FORWARD_STEP_MESSAGE),
        ({"pin_id": "pin-1"}, "invalid_walk_forward", wf.WALK_FORWARD_PIN_MESSAGE),
        ({"confirmation": True}, "invalid_walk_forward", wf.WALK_FORWARD_CONFIRMATION_MESSAGE),
        ({"pack_path": ""}, "invalid_walk_forward", wf.WALK_FORWARD_STRATEGY_MESSAGE),
        ({"selection_metric": None}, "invalid_selection_metric", None),
        ({"selection_metric": "trade_count"}, "invalid_selection_metric", None),
        ({"cost_scenarios": []}, "invalid_walk_forward", None),
        ({"cost_scenarios": [{"fee_bps": 1, "slippage_bps": 1}]}, "invalid_walk_forward", None),
    ],
)
def test_a_malformed_walk_forward_is_refused_with_400_in_fixed_words_before_any_job_exists(
    home: Path, overrides: dict, code: str, message: str | None
) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    app = _build_app(home, runner=lambda _req: pytest.fail("a refused walk-forward must never run"))
    csrf, session = _bootstrap_session(app)
    payload = _walk_forward(pack_path, csv_path, stamps)
    for key, value in overrides.items():
        if value is None:
            payload.pop(key, None)
        else:
            payload[key] = value
    status, body = _submit_job(app, csrf, session, payload)
    assert status == 400, body
    assert set(body) == {"schema_version", "code", "message"} and body["code"] == code, body
    if message is not None:
        assert body["message"] == message
    assert str(home) not in json.dumps(body)
    _assert_no_job(app, home, csrf, session)


def test_a_plan_out_of_the_caps_after_the_submit_is_refused_before_its_first_trial(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    # The submit check is skipped, as if the dataset grew between the submit and the run.
    monkeypatch.setattr(JobManager, "walk_forward_submit_refusal", lambda _self, _payload: None)
    monkeypatch.setattr(ResearchService, "_run", lambda *_a, **_k: pytest.fail("no trial may run"))
    payload = _walk_forward(pack_path, csv_path, stamps, to_ms=stamps[23], in_sample_bars=2, out_of_sample_bars=2)
    job_id = _run(app, csrf, session, payload, expect="failed")
    error = _get_job(app, csrf, session, job_id)[1]["error"]
    assert error["code"] == "walk_forward_too_many_folds" and "11 folds" in error["message"]
    assert not (home / "research-sweeps").exists()
    assert _get(app, f"/api/v1/jobs/{job_id}/walk-forward", _read_headers(csrf, session)) == (
        404,
        WALK_FORWARD_UNAVAILABLE,
    )


# ---------------------------------------------------------------------------
# 2. Fold boundaries
# ---------------------------------------------------------------------------


def test_folds_roll_forward_and_abutting_windows_share_no_bar() -> None:
    stamps = [1_000 + 10 * n for n in range(22)]
    plan = wf.plan_folds(stamps, in_sample_bars=IN_BARS, out_of_sample_bars=OUT_BARS)
    assert (plan.fold_count, plan.step_bars, plan.window_bars, plan.unused_bars) == (4, OUT_BARS, 22, 0)
    windows = [
        (f.in_sample_from_ms, f.in_sample_to_ms, f.out_of_sample_from_ms, f.out_of_sample_to_ms) for f in plan.folds
    ]
    assert windows == [tuple(stamps[i] for i in bars) for bars in FOLD_BARS]
    for fold in plan.folds:
        # The out-of-sample window starts at the first bar after the in-sample window ends...
        assert fold.out_of_sample_from_ms == stamps[stamps.index(fold.in_sample_to_ms) + 1]
        # ...so the two abut and share no bar: holdout.assert_disjoint's closed-interval rule passes.
        assert_disjoint(
            fold.in_sample_from_ms, fold.in_sample_to_ms, fold.out_of_sample_from_ms, fold.out_of_sample_to_ms
        )
    # The out-of-sample windows roll by their own length and abut, never overlap.
    for earlier, later in zip(plan.folds, plan.folds[1:], strict=False):
        assert later.out_of_sample_from_ms == stamps[stamps.index(earlier.out_of_sample_to_ms) + 1]
        assert later.in_sample_from_ms == stamps[stamps.index(earlier.in_sample_from_ms) + OUT_BARS]
    # The same bar on both sides would overlap: the rule the plan keeps is assert_disjoint's own.
    with pytest.raises(HoldoutOverlap):
        assert_disjoint(stamps[0], stamps[5], stamps[5], stamps[9])


def test_a_repeated_timestamp_is_one_bar_and_no_fold_splits_it() -> None:
    def candle(ts: int) -> Candle:
        one = Decimal(1)
        return Candle(ts_ms=ts, open=one, high=one, low=one, close=one, volume=one)

    times = [100, 200, 300, 300, 400, 500, 600, 700]
    stamps = wf.bar_stamps([candle(ts) for ts in times], from_ms=200, to_ms=700)
    assert stamps == [200, 300, 400, 500, 600, 700]
    plan = wf.plan_folds(stamps, in_sample_bars=2, out_of_sample_bars=2)
    # Bar 300 appears twice in the data and once in the plan: fold 1's in-sample window ends on it.
    first = plan.folds[0]
    assert (first.in_sample_from_ms, first.in_sample_to_ms) == (200, 300)
    assert (first.out_of_sample_from_ms, first.out_of_sample_to_ms) == (400, 500)


def test_the_last_partial_fold_is_not_run_and_its_bars_are_named_unused(home: Path, monkeypatch) -> None:
    stamps = [1_000 + 10 * n for n in range(22)]
    plan = wf.plan_folds(stamps, in_sample_bars=6, out_of_sample_bars=5)
    # 22 bars: 6 in-sample, then three out-of-sample windows of 5 (15 bars); 1 bar is left over.
    assert plan.fold_count == 3 and len(plan.folds) == 3
    assert (plan.unused_bars, plan.unused_from_ms, plan.unused_to_ms) == (1, stamps[21], stamps[21])
    assert plan.folds[-1].out_of_sample_to_ms == stamps[20]

    csv_path, pack_path, data_stamps = _wf_inputs(home)
    windows = _scored_windows(monkeypatch)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _walk_forward(pack_path, csv_path, data_stamps, out_of_sample_bars=5))
    view = _walk_forward_body(app, csrf, session, job_id)["walk_forward"]
    assert view["plan"] == {
        "in_sample_bars": 6,
        "out_of_sample_bars": 5,
        "step_bars": 5,
        "window_bars": 22,
        "fold_count": 3,
        "unused_bars": 1,
        "unused_from_ms": data_stamps[21],
        "unused_to_ms": data_stamps[21],
        "rule": wf.FOLD_RULE,
    }
    assert len(view["folds"]) == 3
    # No run scored the unused bar.
    assert windows and all(last < data_stamps[21] for _first, last, _c in windows)


# ---------------------------------------------------------------------------
# 3. Each fold: the grid in-sample, the chosen variant out-of-sample, the gap
# ---------------------------------------------------------------------------


def test_each_fold_picks_by_the_sweep_s_rule_in_sample_and_scores_the_choice_on_the_next_bars(
    home: Path, monkeypatch
) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    windows = _scored_windows(monkeypatch)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _walk_forward(pack_path, csv_path, stamps))
    body = _walk_forward_body(app, csrf, session, job_id)
    view = body["walk_forward"]
    assert body["state"] == "succeeded" and view["complete"] is True and view["stopped"] is None
    assert view["note"] is None
    assert view["basis"] == "backtest" and view["labels"] == ["simulated"]
    assert view["trial_count"] == 12 and len(view["folds"]) == 4
    assert view["selection"]["metric"] == "total_return_pct" and view["selection"]["cost_scenario"] == 0

    for fold, (in_first, in_last, out_first, out_last) in zip(view["folds"], FOLD_BARS, strict=True):
        assert fold["in_sample"] == {"from_ms": stamps[in_first], "to_ms": stamps[in_last], "bars": IN_BARS}
        assert fold["out_of_sample"] == {"from_ms": stamps[out_first], "to_ms": stamps[out_last], "bars": OUT_BARS}
        # The out-of-sample window starts at the first bar after the in-sample one.
        assert out_first == in_last + 1
        trials = fold["sweep"]["trials"]
        assert [t["trial_id"] for t in trials] == [f"f{fold['fold']:02d}-t0{n}" for n in (1, 2, 3)]
        # Every trial scored the fold's in-sample window, and nothing after it.
        for trial in trials:
            assert trial["state"] == "succeeded"
            assert (trial["run"]["inputs"]["from_ms"], trial["run"]["inputs"]["to_ms"]) == (
                stamps[in_first],
                stamps[in_last],
            )
        # The choice is M29.9's rule over the fold's in-sample trials only.
        expected = best_trial(trials, "total_return_pct", 0)
        chosen = fold["chosen"]
        assert chosen["trial_id"] == expected["trial_id"] == fold["sweep"]["best"]["trial_id"]
        assert chosen["parameters"] == expected["parameters"]
        assert fold["in_sample_metrics"] == expected["metrics"]
        # The chosen variant, at its costs, scored the fold's out-of-sample window once.
        result = fold["out_of_sample_result"]
        assert result["status"] == "scored" and result["code"] is None
        run = result["run"]
        assert run["state"] == "succeeded" and run["run_id"] == result["run_id"]
        assert run["run_id"] == compute_run_id(**run["inputs"])
        assert run["inputs"]["pack_sha256"] == expected["pack_sha256"]
        assert (run["inputs"]["from_ms"], run["inputs"]["to_ms"]) == (stamps[out_first], stamps[out_last])
        assert (run["inputs"]["fee_bps"], run["inputs"]["slippage_bps"]) == (10, 20)
        assert result["coverage"]["first_bar_ms"] == stamps[out_first]
        assert result["coverage"]["last_bar_ms"] == stamps[out_last]
        # Named for what it is, and labelled development like every run of a walk-forward.
        assert result["kind"] == "walk_forward_out_of_sample"
        assert result["words"] == "walk-forward out-of-sample (simulated)"
        assert result["label"] == LABEL_DEVELOPMENT
        # The gap: in-sample less out-of-sample, as exact decimal text.
        for metric in SELECTABLE:
            in_text, out_text = _decimal_text(expected["metrics"][metric]), _decimal_text(result["metrics"][metric])
            want = None if in_text is None or out_text is None else format(Decimal(in_text) - Decimal(out_text), "f")
            assert fold["gap"][metric] == want, (fold["fold"], metric)

    # Every run scored inside one fold's window, and each out-of-sample window was scored exactly once.
    out_windows = [(stamps[o_first], stamps[o_last]) for _a, _b, o_first, o_last in FOLD_BARS]
    in_windows = [(stamps[i_first], stamps[i_last]) for i_first, i_last, _c, _d in FOLD_BARS]
    assert sorted(w[:2] for w in windows if w[:2] in out_windows) == sorted(out_windows)
    assert len(windows) == 12 + 4
    assert all(w[:2] in in_windows or w[:2] in out_windows for w in windows)
    assert not any(confirmation for _f, _l, confirmation in windows)
    assert _get_job(app, csrf, session, job_id)[1]["progress"] == {"done": 12, "total": 12, "unit": "trial"}


def test_every_fold_s_trials_go_into_the_sweep_trial_store_and_ledger(home: Path) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _walk_forward(pack_path, csv_path, stamps))
    ledger, document = _files(home, job_id)
    # The M29.9 ledger document: record_trial's four fields, the job id as the experiment, every trial once.
    assert set(ledger) == {"schema_version", "job_id", "records"} and ledger["job_id"] == job_id
    ids = [f"f{fold:02d}-t0{n}" for fold in range(1, 5) for n in (1, 2, 3)]
    assert [record["trial_id"] for record in ledger["records"]] == ids
    for record in ledger["records"]:
        assert set(record) == LEDGER_RECORD_KEYS and record["experiment_id"] == job_id
        assert record["state"] == "succeeded" and SHA256.fullmatch(record["config_sha256"])
        assert not {"equity", "return_pct", "pnl"} & set(record)
    # The same variant in two folds is two trials with two configs: the fold's window is part of it.
    assert len({record["config_sha256"] for record in ledger["records"]}) == 12
    log = copy.deepcopy(ledger["records"])
    with pytest.raises(experiments.DuplicateTrial):
        experiments.record_trial(
            log, experiment_id=job_id, trial_id="f02-t01", state="failed", config_sha256=log[0]["config_sha256"]
        )
    # Each fold's in-sample grid is an M29.9 results document, served as /sweep would serve it.
    for fold in document["folds"]:
        sweep = fold["sweep"]
        assert sweep["job_id"] == job_id and sweep["complete"] is True and sweep["holdout"] is None
        assert sweep["trial_count"] == 3 and len(sweep["trials"]) == 3
    view = _walk_forward_body(app, csrf, session, job_id)["walk_forward"]
    assert [r["trial_id"] for r in view["ledger"]] == ids
    for fold in view["folds"]:
        assert [r["trial_id"] for r in fold["sweep"]["ledger"]] == [t["trial_id"] for t in fold["sweep"]["trials"]]
        assert all(trial["label"] == LABEL_DEVELOPMENT for trial in fold["sweep"]["trials"])
    # Nothing but the job file under research-jobs/, and no single result.
    assert sorted(path.name for path in (home / "research-jobs").iterdir()) == [f"{job_id}.json"]
    job_file = json.loads((home / "research-jobs" / f"{job_id}.json").read_text(encoding="utf-8"))
    assert job_file["result"] is None
    assert _get(app, f"/api/v1/jobs/{job_id}/result", _read_headers(csrf, session)) == (
        404,
        {"code": "result_unavailable"},
    )


def test_every_walk_forward_run_counts_toward_variants_tried_and_a_restart_reads_them_back(home: Path) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    _run(app, csrf, session, _walk_forward(pack_path, csv_path, stamps))
    # A single backtest of the pack's own numbers (account 100) is one of the three variants.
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
    assert _run_record(app, csrf, session, single_id)["variants_tried"] == 3
    again = _build_app(home)
    csrf2, session2 = _bootstrap_session(again)
    assert _run_record(again, csrf2, session2, single_id)["variants_tried"] == 3


def test_the_gap_and_the_aggregate_match_hand_computed_references() -> None:
    def metrics(total, cagr=None, drawdown=1.0, ratio=None) -> dict:
        return {"total_return_pct": total, "cagr_pct": cagr, "max_drawdown_pct": drawdown, "return_to_dd": ratio}

    # In-sample 2.5 %, out-of-sample 1.0 %: a gap of 1.5. Drawdown 1.0 in, 3.25 out: -2.25.
    assert wf.fold_gap(metrics(2.5), metrics(1.0, drawdown=3.25)) == {
        "total_return_pct": "1.5",
        "cagr_pct": None,
        "max_drawdown_pct": "-2.25",
        "return_to_dd": None,
    }
    # Floats are read through their shortest spelling, so 0.1 - 0.3 is exactly -0.2, not -0.19999...
    assert wf.fold_gap(metrics(0.1), metrics(0.3))["total_return_pct"] == "-0.2"

    def fold(in_metrics, status="scored", out_metrics=None) -> dict:
        return {"in_sample_metrics": in_metrics, "out_of_sample_result": {"status": status, "metrics": out_metrics}}

    folds = [
        fold(metrics(2.5, ratio=4), out_metrics=metrics(1.0, ratio=1)),
        fold(metrics(1.0, ratio=2), out_metrics=metrics(-2.0)),
        fold(metrics(-0.5, ratio=6), out_metrics=metrics(0.25, ratio=2)),
        # Not scored: never part of a mean.
        fold(metrics(9.0, ratio=9), status="refused"),
    ]
    got = wf.aggregate(folds)
    assert (got["folds"], got["folds_scored"], got["rule"]) == (4, 3, wf.AGGREGATE_RULE)
    # Total return over the three scored folds:
    #   in-sample mean (2.5 + 1.0 - 0.5) / 3 = 1.0; out-of-sample mean (1.0 - 2.0 + 0.25) / 3 = -0.25;
    #   gap 1.0 - (-0.25) = 1.25.
    assert got["metrics"]["total_return_pct"] == {
        "folds": 3,
        "in_sample_mean": "1.0",
        "out_of_sample_mean": "-0.25",
        "gap_mean": "1.25",
    }
    # Return to drawdown: the second fold has no out-of-sample value, so two folds pair:
    #   in (4 + 6) / 2 = 5; out (1 + 2) / 2 = 1.5; gap 3.5.
    assert got["metrics"]["return_to_dd"] == {
        "folds": 2,
        "in_sample_mean": "5",
        "out_of_sample_mean": "1.5",
        "gap_mean": "3.5",
    }
    # No fold has a CAGR: no mean, never a zero.
    assert got["metrics"]["cagr_pct"] == {
        "folds": 0,
        "in_sample_mean": None,
        "out_of_sample_mean": None,
        "gap_mean": None,
    }
    # A third that does not terminate is rounded half to even at 28 digits: (0.1 + 0.2 + 0.4) / 3.
    thirds = wf.aggregate([fold(metrics(v), out_metrics=metrics(0)) for v in (0.1, 0.2, 0.4)])
    assert thirds["metrics"]["total_return_pct"]["in_sample_mean"] == "0.2333333333333333333333333333"
    assert thirds["metrics"]["total_return_pct"]["gap_mean"] == "0.2333333333333333333333333333"


def test_the_aggregate_of_a_walk_forward_is_its_folds_figures_by_the_hand_rule(home: Path) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _walk_forward(pack_path, csv_path, stamps))
    view = _walk_forward_body(app, csrf, session, job_id)["walk_forward"]
    aggregate = view["aggregate"]
    assert (aggregate["folds"], aggregate["folds_scored"]) == (4, 4)
    for metric in SELECTABLE:
        pairs = [
            (_decimal_text(f["in_sample_metrics"][metric]), _decimal_text(f["out_of_sample_result"]["metrics"][metric]))
            for f in view["folds"]
        ]
        pairs = [(Decimal(a), Decimal(b)) for a, b in pairs if a is not None and b is not None]
        row = aggregate["metrics"][metric]
        assert row["folds"] == len(pairs), metric
        if not pairs:
            assert row["in_sample_mean"] is None and row["gap_mean"] is None
            continue
        in_mean = sum((a for a, _ in pairs), Decimal(0)) / len(pairs)
        out_mean = sum((b for _, b in pairs), Decimal(0)) / len(pairs)
        assert row["in_sample_mean"] == format(in_mean, "f"), metric
        assert row["out_of_sample_mean"] == format(out_mean, "f"), metric
        assert row["gap_mean"] == format(in_mean - out_mean, "f"), metric
    # Exact decimal text on the wire: strings, never floats.
    assert isinstance(aggregate["metrics"]["total_return_pct"]["gap_mean"], str)
    assert all(isinstance(f["gap"]["total_return_pct"], str) for f in view["folds"])


# ---------------------------------------------------------------------------
# 4. The locked holdout
# ---------------------------------------------------------------------------


def test_a_fold_window_over_the_locked_holdout_is_refused_with_400_before_any_job_exists(home: Path) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    ran: list[dict] = []
    app = _build_app(home, runner=lambda request: ran.append(request) or {"ok": True, "result_ref": "synthetic"})
    csrf, session = _bootstrap_session(app)
    # The holdout bounds a request declares guard the folds before any lock exists.
    status, body = _submit_job(
        app,
        csrf,
        session,
        _walk_forward(pack_path, csv_path, stamps, holdout_from_ms=stamps[5], holdout_to_ms=stamps[5]),
    )
    assert (status, body["code"]) == (400, "holdout_overlap"), body
    assert body["message"].startswith("Fold 1's in-sample window overlaps the holdout this request declares")
    _assert_no_job(app, home, csrf, session)
    _lock(home, stamps[22], stamps[23])
    # Eight in-sample and four out-of-sample bars over all 24: fold 4 is scored on bars 20 to 23.
    payload = _walk_forward(pack_path, csv_path, stamps, to_ms=stamps[23], in_sample_bars=8)
    status, body = _submit_job(app, csrf, session, payload)
    assert (status, body) == (
        400,
        {
            "schema_version": "1",
            "code": "holdout_overlap",
            "message": (
                "Fold 4's out-of-sample window overlaps the holdout locked for sma-cross on kraken SUIUSD 1h, which "
                "no walk-forward may score. Narrow the window so that every fold misses the holdout."
            ),
        },
    )
    _assert_no_job(app, home, csrf, session)
    assert ran == []
    # Six and four over all 24 bars leaves bars 22 and 23 unused: no fold touches the lock, so it is accepted.
    status, job = _submit_job(app, csrf, session, _walk_forward(pack_path, csv_path, stamps, to_ms=stamps[23]))
    assert status == 200, job
    assert _wait_terminal(app, csrf, session, job["id"])["state"] == "succeeded"
    assert [request["kind"] for request in ran] == ["research.walk_forward"]


def test_the_runner_checks_the_lock_again_before_its_first_trial(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    # The lock arrives after the submit check.
    monkeypatch.setattr(JobManager, "walk_forward_submit_refusal", lambda _self, _payload: None)
    _lock(home, stamps[20], stamps[23])
    monkeypatch.setattr(ResearchService, "_run", lambda *_a, **_k: pytest.fail("no trial may run"))
    job_id = _run(app, csrf, session, _walk_forward(pack_path, csv_path, stamps), expect="failed")
    error = _get_job(app, csrf, session, job_id)[1]["error"]
    assert error["code"] == "holdout_overlap"
    assert error["message"].startswith("Fold 4's out-of-sample window overlaps the holdout locked for sma-cross")
    assert not (home / "research-sweeps").exists() and _reveal_count(home) == 0


def test_a_walk_forward_never_scores_the_holdout_and_leaves_the_reveal_count_unchanged(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    # A single run locks bars 22 and 23, and a confirmation run reveals them once.
    single = {
        "kind": "research.backtest",
        "correlation_id": "lock",
        "pack_path": str(pack_path),
        "dataset_csv": str(csv_path),
        "venue": "kraken",
        "from_ms": stamps[3],
        "to_ms": stamps[21],
        "holdout_from_ms": stamps[22],
        "holdout_to_ms": stamps[23],
    }
    _run(app, csrf, session, single)
    _run(app, csrf, session, {**single, "from_ms": stamps[22], "to_ms": stamps[23], "confirmation": True})
    assert _reveal_count(home) == 1
    windows = _scored_windows(monkeypatch)
    # The walk-forward runs over the whole dataset; its plan leaves bars 22 and 23 unused.
    job_id = _run(app, csrf, session, _walk_forward(pack_path, csv_path, stamps, to_ms=stamps[23]))
    view = _walk_forward_body(app, csrf, session, job_id)["walk_forward"]
    assert view["complete"] is True and view["plan"]["unused_bars"] == 2
    # No run scored a holdout bar, none asked to confirm, and the reveal count is still 1.
    assert windows and all(last < stamps[22] for _first, last, _c in windows)
    assert not any(confirmation for _f, _l, confirmation in windows)
    assert _reveal_count(home) == 1
    (lock,) = holdout_locks_for_strategy(home, STRATEGY)
    assert [reveal.job_id for reveal in lock.reveals] != [job_id]
    status, locks = _get(app, f"/api/v1/research/holdout-locks/{STRATEGY}", _read_headers(csrf, session))
    assert status == 200 and locks["locks"][0]["reveal_count"] == 1, locks
    # Every walk-forward run is development; none carries a confirmation or a reveal.
    for run in _all_runs(view):
        assert "confirmation" not in run["request"] and "holdout_reveal" not in run
    assert _get(app, f"/api/v1/jobs/{job_id}/label", _read_headers(csrf, session)) == (
        200,
        {"schema_version": "1", "job_id": job_id, "label": "development", "members": None},
    )


def test_a_lock_set_mid_run_over_scored_bars_refuses_the_remaining_out_of_sample_scoring(
    home: Path, monkeypatch
) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    scored_out: list[tuple[int, int]] = []

    def after(request, result) -> None:
        if result.ok and request.from_ms in {stamps[o] for _a, _b, o, _d in FOLD_BARS}:
            scored_out.append((request.from_ms, request.to_ms))
        # Once fold 1's out-of-sample run has scored, another Krellbot locks bars 0 and 1 (fold 1 scored them).
        if request.from_ms == stamps[6] and result.ok:
            _lock_elsewhere(home, stamps[0], stamps[1])

    calls = _on_run(monkeypatch, after)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _walk_forward(pack_path, csv_path, stamps), expect="failed")
    words = (
        "The holdout locked for sma-cross on kraken SUIUSD 1h covers bars in windows this walk-forward already ran "
        "on: it was locked while the walk-forward ran. No further out-of-sample window was scored and no reveal was "
        "recorded."
    )
    # The job says what the lock covers, in the guard's own words.
    snap = _get_job(app, csrf, session, job_id)[1]
    assert snap["error"] == {"code": "holdout_locked_mid_run", "message": words}
    view = _walk_forward_body(app, csrf, session, job_id)["walk_forward"]
    first, second, third, fourth = view["folds"]
    # Fold 1 scored before the lock; fold 2 ran its trials, then the lock stopped its out-of-sample run.
    assert first["out_of_sample_result"]["status"] == "scored"
    assert [t["state"] for t in second["sweep"]["trials"]] == ["succeeded"] * 3
    for fold in (second, third, fourth):
        result = fold["out_of_sample_result"]
        assert (result["status"], result["code"], result["message"]) == ("refused", "holdout_locked_mid_run", words)
        assert (result["run"], result["metrics"], fold["gap"]) == (None, None, None)
    # The folds after it never ran a trial: each is on record, cancelled, in plain words.
    for fold in (third, fourth):
        assert {(t["state"], t["code"]) for t in fold["sweep"]["trials"]} == {("cancelled", "holdout_locked_mid_run")}
        assert {t["message"] for t in fold["sweep"]["trials"]} == {wf.GUARD_TRIAL_MESSAGE}
    assert [r["state"] for r in view["ledger"]] == ["succeeded"] * 6 + ["cancelled"] * 6
    assert view["complete"] is False and view["aggregate"] is None
    assert view["stopped"] == {"code": "holdout_locked_mid_run", "message": snap["error"]["message"]}
    # Only fold 1's out-of-sample window was ever scored; nothing confirmed and nothing was revealed.
    assert scored_out == [(stamps[6], stamps[9])]
    assert calls["confirmations"] == 0
    (lock,) = holdout_locks_for_strategy(home, STRATEGY)
    assert lock.locked_by_job_id == "another-krellbot" and lock.reveal_count == 0
    assert all(run.get("holdout_reveal") is None for run in _all_runs(view))


def test_a_lock_set_mid_run_over_bars_a_later_fold_would_score_stops_it_too(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)

    def after(request, result) -> None:
        # After fold 1's out-of-sample run, another Krellbot locks bars 18 and 19: fold 4 would score them.
        if request.from_ms == stamps[6] and result.ok:
            _lock_elsewhere(home, stamps[18], stamps[19])

    calls = _on_run(monkeypatch, after)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _walk_forward(pack_path, csv_path, stamps), expect="failed")
    view = _walk_forward_body(app, csrf, session, job_id)["walk_forward"]
    result = view["folds"][1]["out_of_sample_result"]
    words = (
        "The holdout locked for sma-cross on kraken SUIUSD 1h while this walk-forward ran covers bars its remaining "
        "folds would score. No further out-of-sample window was scored and no reveal was recorded."
    )
    assert (result["status"], result["code"], result["message"]) == ("refused", "holdout_locked_mid_run", words)
    # The job and its record say the same, never the words for another reason.
    assert _get_job(app, csrf, session, job_id)[1]["error"] == {"code": "holdout_locked_mid_run", "message": words}
    assert view["stopped"] == {"code": "holdout_locked_mid_run", "message": words}
    assert calls["confirmations"] == 0 and _reveal_count(home) == 0


def test_a_failed_trial_never_stops_a_walk_forward_under_a_lock_no_fold_touches(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    # The strategy's lock predates the job and covers bars 22 and 23, which this plan leaves unused.
    _lock(home, stamps[22], stamps[23])
    original = ResearchService.run

    def run(self, request, **kwargs):
        # Fold 2's first trial raises. Whatever it did, it scored only bars inside fold 2's in-sample window.
        if request.from_ms == stamps[4] and (request.pack or {}).get("risk", {}).get("max_account_pct") == 25:
            raise RuntimeError(f"boom in {home}")
        return original(self, request, **kwargs)

    monkeypatch.setattr(ResearchService, "run", run)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _walk_forward(pack_path, csv_path, stamps, to_ms=stamps[23]))
    # The job finished, and its words claim no holdout event: nothing was locked while it ran.
    snap = _get_job(app, csrf, session, job_id)[1]
    assert (snap["state"], snap["error"]) == ("succeeded", None)
    view = _walk_forward_body(app, csrf, session, job_id)["walk_forward"]
    assert view["plan"]["unused_bars"] == 2
    assert [t["state"] for t in view["folds"][1]["sweep"]["trials"]] == ["failed", "succeeded", "succeeded"]
    # Every fold, the one with the failed trial included, was scored out of sample.
    assert [f["out_of_sample_result"]["status"] for f in view["folds"]] == ["scored"] * 4
    assert view["complete"] is True and view["stopped"] is None
    assert view["aggregate"]["folds_scored"] == 4
    text = json.dumps(view) + _get_text(app, f"/api/v1/jobs/{job_id}", csrf, session)
    assert "locked while" not in text and "holdout_locked_mid_run" not in text
    assert "boom" not in text and str(home) not in text
    assert _reveal_count(home) == 0


def test_the_holdout_guard_reads_the_windows_runs_started_on_and_the_planned_ones() -> None:
    started = {"f01-in-sample": (0, 50), "f01-out-of-sample": (60, 90)}
    assert wf.holdout_guard(started, [(100, 130)], 200, 300) is None
    # A shared endpoint is overlap: assert_disjoint's closed-interval rule.
    assert wf.holdout_guard(started, [(100, 130)], 90, 95) == wf.GUARD_SCORED
    assert wf.holdout_guard(started, [(100, 130)], 130, 140) == wf.GUARD_PLANNED
    # No reason for bars that cannot be known: every started window is a known fold window.
    assert not hasattr(wf, "GUARD_UNKNOWN")


# ---------------------------------------------------------------------------
# 5. Labels and the evidence record
# ---------------------------------------------------------------------------


def test_the_evidence_record_never_counts_a_walk_forward_out_of_sample_fold_as_out_of_sample(home: Path) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    pack = json.loads(pack_path.read_text(encoding="utf-8"))
    installed = home / "packs" / f"{pack['id']}.json"
    installed.parent.mkdir(parents=True, exist_ok=True)
    installed.write_text(json.dumps(pack, indent=2) + "\n", encoding="utf-8")
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _walk_forward(installed, csv_path, stamps))
    view = _walk_forward_body(app, csrf, session, job_id)["walk_forward"]
    assert view["out_of_sample"] == {
        "kind": "walk_forward_out_of_sample",
        "label": "walk-forward out-of-sample (simulated)",
        "note": wf.OUT_OF_SAMPLE_NOTE,
    }
    assert "not a holdout confirmation" in wf.OUT_OF_SAMPLE_NOTE

    # The pack's evidence record: no out-of-sample result, and the walk-forward validates nothing.
    status, record = _get(app, f"/api/v1/packs/{pack['id']}/evidence", _read_headers(csrf, session))
    assert status == 200, record
    historical = record["results"]["historical"]
    assert historical["out_of_sample"] == "unavailable"
    assert all(entry["sample"] == "in_sample" for entry in historical["runs"])
    assert record["validation"]["status"] != "out_of_sample_recorded"

    # Even read as historical runs, fold out-of-sample runs are in-sample by M29.11's rule: none is a
    # confirmation whose reveal is in the lock file. Fold 1's run, with its receipt from a single job of
    # the same variant over the same bars (the same run id and receipt digest):
    first = view["folds"][0]
    oos_run = first["out_of_sample_result"]["run"]
    variant = home / "inputs" / "chosen.json"
    chosen_pack = copy.deepcopy(pack)
    chosen_pack["risk"]["max_account_pct"] = first["chosen"]["parameters"]["risk.max_account_pct"]
    variant.write_text(json.dumps(chosen_pack), encoding="utf-8")
    single = {
        "kind": "research.backtest",
        "correlation_id": "oos",
        "pack_path": str(variant),
        "dataset_csv": str(csv_path),
        "venue": "kraken",
        "from_ms": first["out_of_sample"]["from_ms"],
        "to_ms": first["out_of_sample"]["to_ms"],
        "fee_bps": 10,
        "slippage_bps": 20,
    }
    single_id = _run(app, csrf, session, single)
    assert _run_record(app, csrf, session, single_id)["run"]["run_id"] == oos_run["run_id"]
    stored = _get(app, f"/api/v1/jobs/{single_id}/result", _read_headers(csrf, session))[1]["legacy_receipt"]
    assert receipt_canonical_sha256(stored) == oos_run["receipt_canonical_sha256"]
    row = {
        "state": "succeeded",
        "run": oos_run,
        "coverage": first["out_of_sample_result"]["coverage"],
        "receipt": stored,
        "analytics": None,
        "refusal": None,
    }
    local = pack_evidence.local_pack_sha256(chosen_pack)
    section = pack_evidence._historical([row], local=local, strategy_id=STRATEGY, locks={})
    assert [entry["sample"] for entry in section["runs"]] == ["in_sample"]
    assert section["out_of_sample"] == "unavailable"
    # And every run of the walk-forward reads development: the label M29.11 and M29.7 both read.
    for run in _all_runs(view):
        assert (
            pack_evidence._holdout_reveal(run, run_id=run["run_id"] or "", digest="", coverage=None, locks={}) is None
        )
        assert run_label(run) == LABEL_DEVELOPMENT


# ---------------------------------------------------------------------------
# 6. Cancel, the time limit, progress and a restart
# ---------------------------------------------------------------------------


def _hold(monkeypatch, predicate) -> tuple[threading.Event, threading.Event]:
    """Hold the first research run ``predicate(request)`` picks until the test releases it."""

    entered = threading.Event()
    release = threading.Event()
    original = ResearchService.run

    def run(self, request, **kwargs):
        if not entered.is_set() and predicate(request):
            entered.set()
            assert release.wait(20), "test never released the held run"
        return original(self, request, **kwargs)

    monkeypatch.setattr(ResearchService, "run", run)
    return entered, release


def test_a_cancel_between_folds_records_every_later_fold_unrun_and_computes_no_aggregate(
    home: Path, monkeypatch
) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    real = JobManager._persist_walk_forward
    cancelled: list[str] = []

    def persist(self, job_id, ledger, document):
        written = real(self, job_id, ledger, document)
        # Fold 1 is on record, out-of-sample run included: the cancel lands between folds 1 and 2.
        if not cancelled and document["folds"][0]["out_of_sample_result"]["status"] == "scored":
            cancelled.append(job_id)
            self.cancel(job_id)
        return written

    monkeypatch.setattr(JobManager, "_persist_walk_forward", persist)
    windows = _scored_windows(monkeypatch)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _walk_forward(pack_path, csv_path, stamps), expect="cancelled")
    snap = _get_job(app, csrf, session, job_id)[1]
    assert snap["error"] is None and snap["result_ref"] is None
    view = _walk_forward_body(app, csrf, session, job_id)["walk_forward"]
    assert view["folds"][0]["out_of_sample_result"]["status"] == "scored"
    for fold in view["folds"][1:]:
        assert {(t["state"], t["code"]) for t in fold["sweep"]["trials"]} == {("cancelled", "cancelled")}
        assert fold["sweep"]["complete"] is False and fold["chosen"] is None
        result = fold["out_of_sample_result"]
        assert (result["status"], result["code"]) == ("not_scored", "cancelled")
        assert result["message"] == "The walk-forward was cancelled before this fold's out-of-sample window was scored."
        # A trial never started keeps the inputs the walk-forward resolved for it: its fold's window.
        unrun = fold["sweep"]["trials"][0]["run"]
        assert unrun["state"] == "cancelled" and unrun["inputs"]["from_ms"] == fold["in_sample"]["from_ms"]
    assert len(view["ledger"]) == 12
    assert [r["state"] for r in view["ledger"]] == ["succeeded"] * 3 + ["cancelled"] * 9
    assert view["complete"] is False and view["aggregate"] is None
    assert view["stopped"]["code"] == "cancelled" and view["note"] is None
    # Nothing ran after fold 1.
    assert len(windows) == 4


def test_a_cancel_mid_fold_stops_between_trials_with_progress_in_trials(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    # Hold fold 2's first trial.
    entered, release = _hold(monkeypatch, lambda request: request.from_ms == stamps[4] and not request.confirmation)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    try:
        status, job = _submit_job(app, csrf, session, _walk_forward(pack_path, csv_path, stamps))
        assert status == 200, job
        job_id = job["id"]
        assert entered.wait(20)
        # Fold 1's three trials are done: progress reads in trials, out of every fold's.
        assert _get_job(app, csrf, session, job_id)[1]["progress"] == {"done": 3, "total": 12, "unit": "trial"}
        body = _walk_forward_body(app, csrf, session, job_id)
        assert body["state"] == "running"
        assert body["walk_forward"]["folds"][0]["out_of_sample_result"]["status"] == "scored"
        status, cancelling = _cancel_job(app, csrf, session, job_id)
        assert status == 200 and cancelling["state"] == "cancelling", cancelling
    finally:
        release.set()
    final = _wait_terminal(app, csrf, session, job_id)
    assert final["state"] == "cancelled" and final["progress"] == {"done": 3, "total": 12, "unit": "trial"}
    view = _walk_forward_body(app, csrf, session, job_id)["walk_forward"]
    second = view["folds"][1]
    # The trial in flight keeps no result; the rest of its fold and every later fold are cancelled.
    assert [t["state"] for t in second["sweep"]["trials"]] == ["cancelled"] * 3
    assert second["sweep"]["trials"][0]["message"] == "The sweep was cancelled before this trial's result was kept."
    assert second["out_of_sample_result"]["status"] == "not_scored"
    assert [r["state"] for r in view["ledger"]] == ["succeeded"] * 3 + ["cancelled"] * 9
    assert view["aggregate"] is None


def test_the_wall_time_limit_stops_the_walk_forward_between_folds(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    calls = _on_run(monkeypatch, lambda _request, _result: None)
    # The clock passes the limit once fold 1's three trials and its out-of-sample run are done.
    monkeypatch.setattr(jobs_module, "_sweep_clock", lambda: 0.0 if calls["runs"] < 4 else 1_000.0)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _walk_forward(pack_path, csv_path, stamps), expect="failed")
    snap = _get_job(app, csrf, session, job_id)[1]
    assert snap["error"] == {
        "code": "walk_forward_time_limit",
        "message": (
            "The walk-forward stopped at its time limit of 15 minutes. The folds and trials it ran are on record; "
            "no aggregate was computed."
        ),
    }
    view = _walk_forward_body(app, csrf, session, job_id)["walk_forward"]
    assert view["folds"][0]["out_of_sample_result"]["status"] == "scored"
    for fold in view["folds"][1:]:
        assert {(t["state"], t["code"]) for t in fold["sweep"]["trials"]} == {("cancelled", "sweep_time_limit")}
        assert fold["out_of_sample_result"]["code"] == "sweep_time_limit"
    assert view["stopped"] == snap["error"] and view["aggregate"] is None
    assert calls["runs"] == 4


def test_a_restart_mid_walk_forward_reads_interrupted_with_the_folds_done(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    entered, release = _hold(monkeypatch, lambda request: request.from_ms == stamps[8] and not request.confirmation)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    original = app.state.krellbot.jobs
    try:
        status, job = _submit_job(app, csrf, session, _walk_forward(pack_path, csv_path, stamps))
        assert status == 200 and entered.wait(20), job
        job_id = job["id"]
        restored = JobManager(home=home, runner=lambda _req: pytest.fail("a restored job must never run"))
        assert restored.get(job_id).state == "interrupted"
        loaded = restored.walk_forward_for(job_id)
        assert loaded["state"] == "interrupted"
        folds = loaded["walk_forward"]["folds"]
        assert [f["out_of_sample_result"]["status"] for f in folds] == ["scored", "scored", "not_run", "not_run"]
        # Two folds of three trials and their two out-of-sample runs count toward variants tried.
        assert len(restored._jobs[job_id].member_runs) == 8
        original.cancel(job_id)
    finally:
        release.set()
    deadline = time.monotonic() + 20
    while original.get(job_id).state not in jobs_module.JOB_STATES_TERMINAL:
        assert time.monotonic() < deadline
        time.sleep(0.01)


# ---------------------------------------------------------------------------
# 7. The route: its gate, its 404s, and no path or exception text
# ---------------------------------------------------------------------------


def test_the_walk_forward_route_keeps_the_read_gate_and_answers_unknown_and_other_jobs_plainly(home: Path) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _walk_forward(pack_path, csv_path, stamps))
    path = f"/api/v1/jobs/{job_id}/walk-forward"
    status, flat, _body, _cookies = asgi_call(app, method="GET", path=path, headers=_read_headers(csrf, session))
    assert status == 200 and {k.lower(): v for k, v in flat}.get("cache-control") == "no-store"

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
    for unknown in ("no-such-job", "..", "%2e%2e", f"{job_id}x", "..%5Cresearch-jobs"):
        assert _get(app, f"/api/v1/jobs/{unknown}/walk-forward", headers) == (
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
    assert _get(app, f"/api/v1/jobs/{single_id}/walk-forward", headers) == (404, NOT_A_WALK_FORWARD)
    # A walk-forward is not a sweep either.
    assert _get(app, f"/api/v1/jobs/{job_id}/sweep", headers) == (
        404,
        {"code": "not_a_sweep", "message": "This job is not a sweep."},
    )
    # A hand-edited file that is not the shape the runner writes reads unavailable, never a 500.
    document_path = home / "research-sweeps" / job_id / "walk-forward.json"
    document = json.loads(document_path.read_text(encoding="utf-8"))
    document["folds"][0]["out_of_sample_result"] = ["abc"]
    document_path.write_text(json.dumps(document), encoding="utf-8")
    assert _get(app, path, headers) == (404, WALK_FORWARD_UNAVAILABLE)
    # Files that are gone read unavailable, never a guess.
    document_path.unlink()
    assert _get(app, path, headers) == (404, WALK_FORWARD_UNAVAILABLE)
    # A folder is built only from a known, well-formed job id.
    manager = JobManager(home=home)
    (home / "research-sweeps" / "planted").mkdir(parents=True)
    for name in ("ledger.json", "walk-forward.json"):
        (home / "research-sweeps" / "planted" / name).write_text('{"job_id": "planted"}', encoding="utf-8")
    assert manager.walk_forward_for("planted") is None


def test_no_response_or_walk_forward_file_names_a_path_or_exception_text(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    original = ResearchService.run

    def run(self, request, **kwargs):
        if request.from_ms == stamps[0] and (request.pack or {}).get("risk", {}).get("max_account_pct") == 50:
            raise RuntimeError(f"boom in {home} Traceback")
        return original(self, request, **kwargs)

    monkeypatch.setattr(ResearchService, "run", run)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    ok = _run(app, csrf, session, _walk_forward(pack_path, csv_path, stamps))
    failed_trial = _walk_forward_body(app, csrf, session, ok)["walk_forward"]["folds"][0]["sweep"]["trials"][1]
    assert (failed_trial["state"], failed_trial["code"], failed_trial["message"]) == (
        "failed",
        "job_failed",
        "This run failed.",
    )
    missing_data = _run(
        app, csrf, session, _walk_forward(pack_path, home / "inputs" / "missing.csv", stamps), expect="failed"
    )
    with monkeypatch.context() as gone:
        gone.setattr(JobManager, "walk_forward_submit_refusal", lambda _self, _payload: None)
        missing_pack = _run(
            app, csrf, session, _walk_forward(home / "inputs" / "nope.json", csv_path, stamps), expect="failed"
        )
    errors = {
        missing_data: ("invalid_dataset", "The dataset could not be found or read, so no trial ran."),
        missing_pack: ("missing_pack", "The strategy's pack file was not found, so no trial ran."),
    }
    for job_id, (code, message) in errors.items():
        assert _get_job(app, csrf, session, job_id)[1]["error"] == {"code": code, "message": message}
        assert _get(app, f"/api/v1/jobs/{job_id}/walk-forward", _read_headers(csrf, session)) == (
            404,
            WALK_FORWARD_UNAVAILABLE,
        )
    for job_id in (ok, *errors):
        texts = [
            _get_text(app, f"/api/v1/jobs/{job_id}", csrf, session),
            _get_text(app, f"/api/v1/jobs/{job_id}/walk-forward", csrf, session),
            _get_text(app, "/api/v1/jobs", csrf, session),
        ]
        folder = home / "research-sweeps" / job_id
        if folder.exists():
            texts += [path.read_text(encoding="utf-8") for path in folder.iterdir()]
        for text in texts:
            assert str(home) not in text
            assert not any(name in text for name in ("fixture.csv", "missing.csv", "nope.json", "sweep.json"))
            assert "Traceback" not in text and "boom" not in text


def test_an_unreadable_pack_is_refused_with_400_before_any_job_exists(home: Path) -> None:
    csv_path, _pack, stamps = _wf_inputs(home)
    target = home / "inputs" / "unreadable.json"
    target.write_text("{not json", encoding="utf-8")
    app = _build_app(home, runner=lambda _req: pytest.fail("an unreadable pack must never run"))
    csrf, session = _bootstrap_session(app)
    status, body = _submit_job(app, csrf, session, _walk_forward(target, csv_path, stamps))
    assert (status, body) == (
        400,
        {"schema_version": "1", "code": "invalid_pack", "message": wf.WALK_FORWARD_PACK_UNREADABLE_MESSAGE},
    )
    assert str(home) not in json.dumps(body)
    _assert_no_job(app, home, csrf, session)


@pytest.mark.parametrize(
    "markets",
    [
        pytest.param([1], id="list-of-numbers"),
        pytest.param("kraken", id="text"),
        pytest.param({"kraken": "SUIUSD"}, id="object"),
    ],
)
def test_a_pack_with_malformed_markets_is_refused_with_400_in_the_house_shape(home: Path, markets) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    pack = json.loads(pack_path.read_text(encoding="utf-8"))
    pack["markets"] = markets
    target = home / "inputs" / "malformed-markets.json"
    target.write_text(json.dumps(pack), encoding="utf-8")
    app = _build_app(home, runner=lambda _req: pytest.fail("a pack that fails validation must never run"))
    csrf, session = _bootstrap_session(app)
    status, flat, raw, _cookies = _post_json(
        app, "/api/v1/research/jobs", _walk_forward(target, csv_path, stamps), headers=_auth_headers(csrf, session)
    )
    assert status == 400, raw
    assert {k.lower(): v for k, v in flat}.get("content-type", "").startswith("application/json")
    assert json.loads(raw) == {
        "schema_version": "1",
        "code": "invalid_pack",
        "message": wf.WALK_FORWARD_PACK_INVALID_MESSAGE,
    }
    assert str(home) not in raw.decode("utf-8") and "Error" not in raw.decode("utf-8")
    _assert_no_job(app, home, csrf, session)
    # The lock key reads such a pack as having no market to lock, never a crash.
    assert JobManager(home=home)._walk_forward_lock_key(pack, venue="kraken", pair=None, timeframe="1h") is None


# ---------------------------------------------------------------------------
# 8. Determinism: one fold of one variant is the single backtest of its windows
# ---------------------------------------------------------------------------


def test_one_fold_of_one_variant_reproduces_the_single_backtests_of_its_windows(home: Path, monkeypatch) -> None:
    monkeypatch.setattr(receipt_module, "ENGINE_VERSION", PINNED_ENGINE_VERSION)
    csv_path, _messy, base_pack = _determinism_inputs(home)
    stamps = [int(line.split(",")[0]) for line in csv_path.read_text(encoding="utf-8").splitlines()[1:]]
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    # The fixture pack declares no parameters: one variant. Ten in-sample and four out-of-sample bars over
    # bars 0 to 13: one fold, nothing unused.
    payload = _walk_forward(base_pack, csv_path, stamps, to_ms=stamps[13], in_sample_bars=10)
    view = _walk_forward_body(app, csrf, session, _run(app, csrf, session, payload))["walk_forward"]
    (fold,) = view["folds"]
    (trial,) = fold["sweep"]["trials"]
    assert trial["parameters"] == {} and view["plan"]["unused_bars"] == 0

    def single(first: int, last: int) -> tuple[dict, dict]:
        job = {
            "kind": "research.backtest",
            "correlation_id": "single",
            "pack_path": str(base_pack),
            "dataset_csv": str(csv_path),
            "venue": "kraken",
            "from_ms": stamps[first],
            "to_ms": stamps[last],
            "fee_bps": 10,
            "slippage_bps": 20,
        }
        job_id = _run(app, csrf, session, job)
        stored = _get(app, f"/api/v1/jobs/{job_id}/result", _read_headers(csrf, session))[1]
        return _run_record(app, csrf, session, job_id)["run"], stored["legacy_receipt"]

    in_record, in_receipt = single(0, 9)
    assert trial["run"]["run_id"] == in_record["run_id"]
    assert trial["run"]["receipt_canonical_sha256"] == in_record["receipt_canonical_sha256"]
    assert trial["run"]["receipt_canonical_sha256"] == receipt_canonical_sha256(in_receipt)
    assert trial["metrics"] == in_receipt["metrics"]
    out_record, out_receipt = single(10, 13)
    oos = fold["out_of_sample_result"]
    assert oos["run"]["run_id"] == out_record["run_id"]
    assert oos["run"]["receipt_canonical_sha256"] == out_record["receipt_canonical_sha256"]
    assert oos["metrics"] == out_receipt["metrics"]


def test_single_backtests_stay_byte_identical_beside_a_walk_forward(home: Path, monkeypatch) -> None:
    monkeypatch.setattr(receipt_module, "ENGINE_VERSION", PINNED_ENGINE_VERSION)
    # The service path: main's receipts and digests.
    _assert_pinned_receipts(home)
    csv_path, _messy, base_pack = _determinism_inputs(home)
    stamps = [int(line.split(",")[0]) for line in csv_path.read_text(encoding="utf-8").splitlines()[1:]]
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    _run(app, csrf, session, _walk_forward(base_pack, csv_path, stamps))
    # The web path after a walk-forward: the stored result and every side-car as main writes them.
    single = {
        "kind": "research.backtest",
        "correlation_id": "determinism",
        "pack_path": str(base_pack),
        "dataset_csv": str(csv_path),
        "venue": "kraken",
        "fee_bps": 10,
        "slippage_bps": 20,
    }
    single_id = _run(app, csrf, session, single)
    stored = _get(app, f"/api/v1/jobs/{single_id}/result", _read_headers(csrf, session))[1]
    assert receipt_canonical_sha256(stored["legacy_receipt"]) == PINNED_RECEIPT_DIGESTS["full"]
    job_file = json.loads((home / "research-jobs" / f"{single_id}.json").read_text(encoding="utf-8"))
    costs = json.loads((home / "research-costs" / f"{single_id}.json").read_text(encoding="utf-8"))
    analytics = json.loads((home / "research-analytics" / f"{single_id}.json").read_text(encoding="utf-8"))
    fills = json.loads((home / "research-fills" / f"{single_id}.json").read_text(encoding="utf-8"))
    analytics.pop("job_id")
    fills.pop("job_id")
    pinned = PINNED_SIDE_CAR_DIGESTS["full"]
    assert _canonical(job_file["run"]) == pinned["run"]
    assert _canonical(job_file["coverage"]) == pinned["coverage"]
    assert _canonical(costs) == pinned["costs"]
    assert _canonical(analytics) == pinned["analytics"]
    assert _canonical(fills) == pinned["fills"]


# ---------------------------------------------------------------------------
# 9. Cost scenarios, changed bytes, the fold cap's edge, the time limit before
#    an out-of-sample run, a late cancel, and a lock the request contradicts
# ---------------------------------------------------------------------------

TWO_SCENARIOS = [{"fee_bps": 10, "slippage_bps": 20}, {"fee_bps": 300, "slippage_bps": 300}]


def test_with_two_cost_scenarios_each_fold_picks_and_scores_at_the_first(home: Path) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    payload = _walk_forward(pack_path, csv_path, stamps, fee_bps=None, slippage_bps=None, cost_scenarios=TWO_SCENARIOS)
    job_id = _run(app, csrf, session, payload)
    view = _walk_forward_body(app, csrf, session, job_id)["walk_forward"]
    # Three variants at two scenarios: six trials a fold, 24 in all.
    assert view["trial_count"] == 24 and view["plan"]["fold_count"] == 4
    differs = 0
    for fold in view["folds"]:
        trials = fold["sweep"]["trials"]
        assert len(trials) == 6 and [t["cost_scenario"] for t in trials] == [0, 1] * 3
        chosen = best_trial(trials, "total_return_pct", 0)
        # The choice is made at the first scenario, and its in-sample figures are that scenario's.
        assert fold["chosen"]["trial_id"] == chosen["trial_id"] and fold["chosen"]["cost_scenario"] == 0
        assert fold["in_sample_metrics"] == chosen["metrics"]
        # The out-of-sample run scores the chosen variant at the first scenario's costs, never another's.
        run = fold["out_of_sample_result"]["run"]
        assert (run["inputs"]["fee_bps"], run["inputs"]["slippage_bps"]) == (10, 20)
        assert run["inputs"]["pack_sha256"] == chosen["pack_sha256"]
        # The best under the second scenario is reported, and never feeds the out-of-sample run.
        (first_best, second_best) = (row["best"] for row in fold["sweep"]["best_by_cost_scenario"])
        assert first_best["trial_id"] == chosen["trial_id"]
        assert second_best["cost_scenario"] == 1 and second_best["run_id"] != run["run_id"]
        if second_best["parameters"] != chosen["parameters"]:
            differs += 1
            second_pack = next(t["pack_sha256"] for t in trials if t["trial_id"] == second_best["trial_id"])
            assert run["inputs"]["pack_sha256"] != second_pack
        # The gap compares the chosen trial's in-sample figure with its own out-of-sample one.
        in_text = _decimal_text(chosen["metrics"]["total_return_pct"])
        out_text = _decimal_text(fold["out_of_sample_result"]["metrics"]["total_return_pct"])
        assert fold["gap"]["total_return_pct"] == format(Decimal(in_text) - Decimal(out_text), "f")
    # The costs change the winner in some fold, so the pin above is not empty.
    assert differs >= 1


def test_dataset_bytes_that_change_after_the_walk_forward_read_them_refuse_it_with_no_fold_run(
    home: Path, monkeypatch
) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    original = jobs_module._dataset_identity
    changed = csv_path.read_bytes().replace(b"6.30,300", b"6.31,300")

    def identity_then_change(path: Path) -> dict:
        resolved = original(path)
        # The runner has hashed the bytes; they change before it lays the folds out.
        Path(path).write_bytes(changed)
        return resolved

    monkeypatch.setattr(jobs_module, "_dataset_identity", identity_then_change)
    monkeypatch.setattr(ResearchService, "_run", lambda *_a, **_k: pytest.fail("no trial may run"))
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _walk_forward(pack_path, csv_path, stamps), expect="failed")
    assert _get_job(app, csrf, session, job_id)[1]["error"] == {
        "code": "dataset_changed",
        "message": "The dataset changed while the walk-forward read it, so no fold ran.",
    }
    assert not (home / "research-sweeps").exists()


def test_eight_folds_are_accepted_and_nine_are_refused(home: Path) -> None:
    stamps = [1_000 + 10 * n for n in range(20)]
    # Two in-sample and two out-of-sample bars: 18 bars make eight folds, 20 make nine.
    assert wf.fold_plan_refusal(wf.plan_folds(stamps[:18], in_sample_bars=2, out_of_sample_bars=2)) is None
    nine = wf.plan_folds(stamps, in_sample_bars=2, out_of_sample_bars=2)
    assert nine.fold_count == 9 and wf.fold_plan_refusal(nine)["code"] == "walk_forward_too_many_folds"

    csv_path, pack_path, data = _wf_inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    eight = _walk_forward(pack_path, csv_path, data, to_ms=data[17], in_sample_bars=2, out_of_sample_bars=2)
    job_id = _run(app, csrf, session, eight)
    view = _walk_forward_body(app, csrf, session, job_id)["walk_forward"]
    assert view["plan"]["fold_count"] == 8 and len(view["folds"]) == 8 and view["plan"]["unused_bars"] == 0
    status, body = _submit_job(app, csrf, session, {**eight, "to_ms": data[19]})
    assert (status, body["code"]) == (400, "walk_forward_too_many_folds"), body
    assert "would run 9 folds" in body["message"]


def test_the_time_limit_is_checked_again_before_each_out_of_sample_run(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    calls = _on_run(monkeypatch, lambda _request, _result: None)
    # The limit passes once fold 1's three in-sample trials are done, before its out-of-sample run.
    monkeypatch.setattr(jobs_module, "_sweep_clock", lambda: 0.0 if calls["runs"] < 3 else 1_000.0)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _walk_forward(pack_path, csv_path, stamps), expect="failed")
    assert _get_job(app, csrf, session, job_id)[1]["error"]["code"] == "walk_forward_time_limit"
    view = _walk_forward_body(app, csrf, session, job_id)["walk_forward"]
    first = view["folds"][0]
    # Fold 1 chose its variant, then scored nothing out of sample: no run started after the limit.
    assert [t["state"] for t in first["sweep"]["trials"]] == ["succeeded"] * 3 and first["chosen"] is not None
    result = first["out_of_sample_result"]
    assert (result["status"], result["code"], result["run"]) == ("not_scored", "sweep_time_limit", None)
    assert result["message"] == (
        "The walk-forward reached its time limit before this fold's out-of-sample window was scored."
    )
    assert calls["runs"] == 3 and view["aggregate"] is None


def test_a_cancel_after_every_fold_ran_reads_cancelled_and_says_why_the_folds_stand(home: Path, monkeypatch) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    real = JobManager._persist_walk_forward
    cancelled: list[str] = []

    def persist(self, job_id, ledger, document):
        written = real(self, job_id, ledger, document)
        # Every fold is on record and the aggregate written: the cancel lands after the last fold.
        if not cancelled and document["complete"] is True:
            cancelled.append(job_id)
            self.cancel(job_id)
        return written

    monkeypatch.setattr(JobManager, "_persist_walk_forward", persist)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _walk_forward(pack_path, csv_path, stamps), expect="cancelled")
    view = _walk_forward_body(app, csrf, session, job_id)["walk_forward"]
    assert view["complete"] is True and view["aggregate"]["folds_scored"] == 4 and view["stopped"] is None
    assert (
        view["note"]
        == wf.CANCELLED_AFTER_COMPLETE_NOTE
        == (
            "The cancel arrived after every fold had run, so it stopped nothing: every fold and the aggregate are on "
            "record."
        )
    )
    # The job's own words never say it stopped early.
    assert _get_job(app, csrf, session, job_id)[1]["error"] is None


def test_declared_bounds_that_contradict_the_lock_are_refused_at_submit_and_by_the_runner(
    home: Path, monkeypatch
) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    _lock(home, stamps[22], stamps[23])
    ran: list[dict] = []
    app = _build_app(home, runner=lambda request: ran.append(request) or {"ok": True, "result_ref": "synthetic"})
    csrf, session = _bootstrap_session(app)
    # Other dates than the lock's, though they touch no fold.
    other = _walk_forward(pack_path, csv_path, stamps, holdout_from_ms=stamps[22], holdout_to_ms=stamps[22])
    status, body = _submit_job(app, csrf, session, other)
    assert (status, body) == (
        400,
        {
            "schema_version": "1",
            "code": "holdout_lock_changed",
            "message": (
                "The holdout for sma-cross on kraken SUIUSD 1h is locked to other dates. Leave the holdout blank or "
                "send the locked one."
            ),
        },
    )
    _assert_no_job(app, home, csrf, session)
    # The locked dates themselves are accepted.
    same = _walk_forward(pack_path, csv_path, stamps, holdout_from_ms=stamps[22], holdout_to_ms=stamps[23])
    status, job = _submit_job(app, csrf, session, same)
    assert status == 200, job
    assert _wait_terminal(app, csrf, session, job["id"])["state"] == "succeeded" and len(ran) == 1

    # The runner refuses them too, before any trial, when the submit check is skipped.
    monkeypatch.setattr(JobManager, "walk_forward_submit_refusal", lambda _self, _payload: None)
    monkeypatch.setattr(ResearchService, "_run", lambda *_a, **_k: pytest.fail("no trial may run"))
    real_app = _build_app(home)
    csrf2, session2 = _bootstrap_session(real_app)
    job_id = _run(real_app, csrf2, session2, other, expect="failed")
    assert _get_job(real_app, csrf2, session2, job_id)[1]["error"]["code"] == "holdout_lock_changed"
    assert _reveal_count(home) == 0


# ---------------------------------------------------------------------------
# 10. The submit's own checks never fail as a 500, and keep the arithmetic;
#     the guard covers every window a run started on
# ---------------------------------------------------------------------------


def _client_post(app, csrf: str, session: str, payload: dict) -> tuple[int, str, str]:
    """POST a research job as a real client sees it: a server error is a status, never a raised exception."""

    from starlette.testclient import TestClient

    client = TestClient(app, base_url=f"http://127.0.0.1:{TEST_PORT}", raise_server_exceptions=False)
    response = client.post(
        "/api/v1/research/jobs",
        content=json.dumps(payload),
        headers={
            "Host": f"127.0.0.1:{TEST_PORT}",
            "Origin": f"http://127.0.0.1:{TEST_PORT}",
            "X-Krellbot-CSRF": csrf,
            "Cookie": f"krellbot_session={session}",
            "Content-Type": "application/json",
        },
    )
    return response.status_code, response.headers.get("content-type", ""), response.text


@pytest.mark.parametrize("depth", [150, 400])
def test_a_pack_nested_too_deep_to_lint_is_refused_with_400_never_a_500(home: Path, depth: int) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    pack = json.loads(pack_path.read_text(encoding="utf-8"))
    node = pack["entry"]
    for _ in range(depth):
        node = {"all": [node]}
    pack["entry"] = node
    target = home / "inputs" / "deep.json"
    target.write_text(json.dumps(pack), encoding="utf-8")
    # It still parses as a JSON object: only the pack's lint walks too deep.
    assert isinstance(ResearchService(home).load_pack(target), dict)
    app = _build_app(home, runner=lambda _req: pytest.fail("a pack that cannot be linted must never run"))
    csrf, session = _bootstrap_session(app)
    status, content_type, body = _client_post(app, csrf, session, _walk_forward(target, csv_path, stamps))
    assert (status, content_type.split(";")[0]) == (400, "application/json"), body
    assert json.loads(body) == {
        "schema_version": "1",
        "code": "invalid_pack",
        "message": wf.WALK_FORWARD_PACK_INVALID_MESSAGE,
    }
    assert "Recursion" not in body and str(home) not in body
    _assert_no_job(app, home, csrf, session)


def test_a_grid_over_64_variants_alone_is_refused_with_its_arithmetic_not_as_an_invalid_pack(home: Path) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    pack = json.loads(pack_path.read_text(encoding="utf-8"))
    # 65 values for one parameter at one cost scenario: over the cap, and over lint's own value limit too.
    pack["parameters"] = [{"path": "risk.max_account_pct", "type": "integer", "values": list(range(1, 66))}]
    target = home / "inputs" / "big-grid.json"
    target.write_text(json.dumps(pack), encoding="utf-8")
    app = _build_app(home, runner=lambda _req: pytest.fail("a refused walk-forward must never run"))
    csrf, session = _bootstrap_session(app)
    status, body = _submit_job(app, csrf, session, _walk_forward(target, csv_path, stamps))
    assert (status, body) == (
        400,
        {
            "schema_version": "1",
            "code": "walk_forward_too_large",
            "message": (
                "Each fold of this walk-forward would run 65 trials (65 parameter combinations times 1 cost "
                "scenarios); at most 64 are allowed. Declare fewer values or list fewer cost scenarios."
            ),
        },
    )
    _assert_no_job(app, home, csrf, session)


def test_a_mid_run_lock_over_the_window_of_runs_that_all_failed_still_stops_the_walk_forward(
    home: Path, monkeypatch
) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    original = ResearchService.run
    locked: list[bool] = []

    def run(self, request, **kwargs):
        # Every trial of fold 1 raises: fold 1 scores nothing, chooses nothing and has no out-of-sample run.
        if (request.from_ms, request.to_ms) == (stamps[0], stamps[5]):
            raise RuntimeError("the trial raised")
        result = original(self, request, **kwargs)
        # During fold 2, another Krellbot locks bars 0 and 1: inside fold 1's in-sample window only.
        if (request.from_ms, request.to_ms) == (stamps[4], stamps[9]) and not locked:
            locked.append(True)
            _lock_elsewhere(home, stamps[0], stamps[1])
        return result

    monkeypatch.setattr(ResearchService, "run", run)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _walk_forward(pack_path, csv_path, stamps), expect="failed")
    view = _walk_forward_body(app, csrf, session, job_id)["walk_forward"]
    first, second = view["folds"][0], view["folds"][1]
    assert {t["state"] for t in first["sweep"]["trials"]} == {"failed"}
    assert (first["out_of_sample_result"]["status"], first["out_of_sample_result"]["code"]) == (
        "not_scored",
        "no_best_trial",
    )
    # The runs that raised still ran on bars 0 to 5, so the lock over bars 0 and 1 stops fold 2's out-of-sample run.
    words = (
        "The holdout locked for sma-cross on kraken SUIUSD 1h covers bars in windows this walk-forward already ran "
        "on: it was locked while the walk-forward ran. No further out-of-sample window was scored and no reveal was "
        "recorded."
    )
    assert (second["out_of_sample_result"]["code"], second["out_of_sample_result"]["message"]) == (
        "holdout_locked_mid_run",
        words,
    )
    assert _get_job(app, csrf, session, job_id)[1]["error"] == {"code": "holdout_locked_mid_run", "message": words}
    assert _reveal_count(home) == 0


def test_a_mid_run_lock_over_bars_only_an_earlier_out_of_sample_window_covered_stops_the_walk_forward(
    home: Path, monkeypatch
) -> None:
    csv_path, pack_path, stamps = _wf_inputs(home)
    # Two in-sample and four out-of-sample bars: fold 1 is in-sample 0-1, out-of-sample 2-5; fold 2 in-sample 4-5,
    # out-of-sample 6-9. Bars 2 and 3 lie in fold 1's out-of-sample window and in no in-sample window.
    scored_out: list[tuple[int, int]] = []

    def after(request, result) -> None:
        if (request.from_ms, request.to_ms) in {(stamps[2], stamps[5]), (stamps[6], stamps[9])} and result.ok:
            scored_out.append((request.from_ms, request.to_ms))
        if (request.from_ms, request.to_ms) == (stamps[2], stamps[5]) and result.ok:
            _lock_elsewhere(home, stamps[2], stamps[3])

    _on_run(monkeypatch, after)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    payload = _walk_forward(pack_path, csv_path, stamps, in_sample_bars=2, out_of_sample_bars=4, to_ms=stamps[17])
    job_id = _run(app, csrf, session, payload, expect="failed")
    view = _walk_forward_body(app, csrf, session, job_id)["walk_forward"]
    assert view["folds"][0]["out_of_sample_result"]["status"] == "scored"
    result = view["folds"][1]["out_of_sample_result"]
    assert (result["status"], result["code"]) == ("refused", "holdout_locked_mid_run")
    assert "covers bars in windows this walk-forward already ran on" in result["message"]
    # Fold 2's out-of-sample window was never scored.
    assert scored_out == [(stamps[2], stamps[5])]
    assert _reveal_count(home) == 0
