"""Bayesian search runs inside the development partition and never touches the locked holdout (X-08, ADR 0712).

A ``research.sweep`` with ``"optimizer": {"model": "gp_ucb_v1", "budget":
B}`` runs at most B variants of the pack's declared grid, chosen one at a
time from the development scores so far, each at every cost scenario. Each
proposal records its posterior mean, uncertainty and upper bound, and is
saved with its trials before they run. Trials are scored, refused, cancelled
and stopped by the wall-time limit exactly as a full sweep's are. The search
never calls the sweep's holdout scorer, records no reveal and never hands the
engine a holdout bar, so changing only the holdout's bars changes nothing it
proposes or scores. When it ends, its holdout entry says only what is true of
the lock then: none, one it never scored, one over bars a trial scored, or a
lock file it cannot read. A malformed optimizer, or one on any other job
kind, is refused before a job exists, and so is a search sent as a
confirmation, in its own words.

Every candle below is synthetic local data, never market data, and every
number is a simulated backtest figure, never market performance.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import threading
import time
from decimal import ROUND_DOWN, DefaultContext
from pathlib import Path

import pytest

from krellbot.api import jobs as jobs_module
from krellbot.api.jobs import JobManager
from krellbot.application import bayesian_sweep
from krellbot.application.bayesian_sweep import (
    CODE_DEVELOPMENT_ONLY,
    DEVELOPMENT_ONLY_MESSAGE,
    NO_LOCK_MESSAGE,
    new_search_record,
    search,
)
from krellbot.application.research import ResearchService
from krellbot.application.research_sweep import (
    OPTIMIZER_BUDGET_MESSAGE,
    OPTIMIZER_MODEL_MESSAGE,
    OPTIMIZER_SHAPE_MESSAGE,
    OPTIMIZER_SWEEP_ONLY_MESSAGE,
    SEARCH_CONFIRMATION_MESSAGE,
    SWEEP_CONFIRMATION_MESSAGE,
    SweepTrial,
    TrialOutcome,
    new_ledger_document,
    new_results_document,
    no_lock_message,
    sweep_size_refusal,
    trial_id_for,
    trial_scored_holdout_message,
    unknown_scored_bars_message,
)
from krellbot.backtest.engine import Backtester
from krellbot.pack import lint as pack_lint
from krellbot.research.holdout_locks import (
    HOLDOUT_LOCKS_UNREADABLE_MESSAGE,
    HoldoutLockKey,
    holdout_locks_for_strategy,
    holdout_locks_path,
    record_holdout_lock,
)
from tests.test_expanded_walk_forward import GRID_64
from tests.test_ns06_jobs import _bootstrap_session, _build_app, _cancel_job, _get_job, _submit_job
from tests.test_research_sweep_trial_ledger import (
    GRID,
    SCENARIOS,
    SWEEP_VIEW_KEYS,
    _get,
    _hold_trial,
    _holdout,
    _inputs,
    _read_headers,
    _run,
    _sweep,
    _wait_terminal,
)
from tests.test_research_walk_forward import _lock, _lock_elsewhere, _reveal_count

SEARCH = {"model": "gp_ucb_v1", "budget": 4}
DEVELOPMENT_HOLDOUT = {
    "status": "not_scored",
    "code": CODE_DEVELOPMENT_ONLY,
    "message": DEVELOPMENT_ONLY_MESSAGE,
    "trial_id": None,
    "window": None,
    "run_id": None,
    "run": None,
    "metrics": None,
    "reveal": None,
    "label": None,
}
# No lock for the market when the search ended: the full sweep's status and code, in a search's words.
NO_LOCK_HOLDOUT = {**DEVELOPMENT_HOLDOUT, "status": "no_lock", "code": "holdout_not_locked", "message": NO_LOCK_MESSAGE}


# ---------------------------------------------------------------------------
# The search loop, with stand-in trials (no engine)
# ---------------------------------------------------------------------------


def _plan(sizes: list[int], scenarios: int, budget: int) -> tuple[list[SweepTrial], dict, dict]:
    """A declared grid of ``sizes`` crossed with ``scenarios`` cost scenarios, in plan order, and its documents."""

    declared = [
        {"path": f"indicators.p{n}.len", "type": "integer", "values": list(range(1, size + 1))}
        for n, size in enumerate(sizes)
    ]
    payload = {
        "selection_metric": "total_return_pct",
        "cost_scenarios": [{"fee_bps": fee, "slippage_bps": 0} for fee in range(scenarios)],
    }
    trials: list[SweepTrial] = []
    for position in itertools.product(*(range(size) for size in sizes)):
        for scenario in range(scenarios):
            index = len(trials)
            trials.append(
                SweepTrial(
                    trial_id=trial_id_for(index),
                    index=index,
                    parameters={entry["path"]: entry["values"][at] for entry, at in zip(declared, position)},
                    grid_position=position,
                    cost_scenario=scenario,
                    fee_bps=scenario,
                    slippage_bps=0,
                    pack={},
                    pack_sha256="a" * 64,
                    config_sha256=hashlib.sha256(repr((position, scenario)).encode()).hexdigest(),
                )
            )
    results = new_results_document("job", {"parameters": declared}, payload, [])
    results["optimizer"] = new_search_record({"model": "gp_ucb_v1", "budget": budget}, trials)
    return trials, new_ledger_document("job"), results


def _scored(score):
    """A stand-in ``run_trial``: ``score(position, scenario)`` is the trial's total return, or an outcome."""

    def run_trial(trial: SweepTrial) -> TrialOutcome:
        value = score(trial.grid_position, trial.cost_scenario)
        if isinstance(value, TrialOutcome):
            return value
        return TrialOutcome(state="succeeded", run={"run_id": None}, metrics={"total_return_pct": value})

    return run_trial


def _search(trials, ledger, results, run_trial, **kwargs):
    return search(trials, ledger=ledger, results=results, run_trial=run_trial, not_reached=lambda _t: None, **kwargs)


def _proposed(results: dict) -> list[tuple]:
    """Each proposal's variant, from its first trial."""

    return [tuple(results["trials"][step["trial_id"]]["grid_position"]) for step in results["optimizer"]["proposals"]]


def test_each_proposal_runs_at_every_cost_scenario_with_trial_ids_in_run_order() -> None:
    trials, ledger, results = _plan([4, 4], 3, budget=5)
    sweep = _search(trials, ledger, results, _scored(lambda p, s: p[0] - p[1] + s))
    assert sweep.stopped is None and results["complete"] is True
    entries = sorted(results["trials"].values(), key=lambda entry: entry["index"])
    assert [entry["trial_id"] for entry in entries] == [trial_id_for(i) for i in range(15)]
    assert [entry["cost_scenario"] for entry in entries] == [0, 1, 2] * 5
    for step in range(5):
        group = entries[step * 3 : step * 3 + 3]
        assert len({tuple(entry["grid_position"]) for entry in group}) == 1
        assert results["optimizer"]["proposals"][step]["trial_id"] == group[0]["trial_id"]
    assert len(set(_proposed(results))) == 5
    assert results["trial_count"] == 15 and [r["trial_id"] for r in ledger["records"]] == [
        e["trial_id"] for e in entries
    ]
    # Each trial keeps its variant's and costs' identity from the plan.
    planned = {(t.grid_position, t.cost_scenario): t.config_sha256 for t in trials}
    assert all(planned[(tuple(e["grid_position"]), e["cost_scenario"])] == e["config_sha256"] for e in entries)


def test_each_proposal_is_saved_with_its_trials_listed_not_run_before_any_of_them_runs() -> None:
    trials, ledger, results = _plan([3], 2, budget=3)
    saved: list[tuple[int, list[str]]] = []

    def on_trial(sweep) -> None:
        states = [entry["state"] for entry in sorted(sweep.results["trials"].values(), key=lambda e: e["index"])]
        saved.append((len(sweep.results["optimizer"]["proposals"]), states))

    _search(trials, ledger, results, _scored(lambda p, s: p[0]), on_trial=on_trial)
    assert saved[0] == (1, ["not_run", "not_run"])
    assert saved[3] == (2, ["succeeded", "succeeded", "not_run", "not_run"])
    assert len(results["optimizer"]["proposals"]) * 2 == len(results["trials"])


def test_only_the_first_cost_scenarios_score_steers_the_search() -> None:
    def proposals(other):
        trials, ledger, results = _plan([4, 3], 3, budget=6)
        _search(trials, ledger, results, _scored(lambda p, s: p[0] * 3 - p[1] if s == 0 else other(p, s)))
        return results["optimizer"]["proposals"], _proposed(results)

    assert proposals(lambda p, s: 0) == proposals(lambda p, s: -100 * p[0] + s)


@pytest.mark.parametrize(
    "unusable",
    [
        TrialOutcome(state="failed", code="holdout_overlap"),
        TrialOutcome(state="cancelled", code="cancelled"),
        None,
        math.inf,
        -math.inf,
        math.nan,
        True,
    ],
)
def test_a_trial_without_a_finite_score_informs_nothing_and_its_variant_is_never_proposed_again(unusable) -> None:
    def score(position, scenario):
        if position == (0,) and scenario == 0:
            if isinstance(unusable, TrialOutcome):
                return unusable
            return TrialOutcome(state="succeeded", run={"run_id": None}, metrics={"total_return_pct": unusable})
        return position[0]

    trials, ledger, results = _plan([5], 2, budget=4)
    sweep = _search(trials, ledger, results, _scored(score))
    proposals = results["optimizer"]["proposals"]
    if isinstance(unusable, TrialOutcome) and unusable.state == "cancelled":
        # A trial cancelled while it ran stops the search there, as it stops a full sweep.
        assert sweep.stopped == "cancelled" and len(proposals) == 1
        return
    assert sweep.stopped is None and len(proposals) == 4
    assert _proposed(results)[0] == (0,) and _proposed(results).count((0,)) == 1
    # The unusable score never counted: the next proposal still had a flat prior.
    assert [step["prior_scores"] for step in proposals] == [0, 0, 1, 2]
    assert (proposals[1]["mean"], proposals[1]["spread"]) == ("0.000000000000", "1.000000000000")


def test_a_trial_that_raises_is_recorded_failed_and_the_search_goes_on() -> None:
    def run_trial(trial):
        if trial.grid_position == (1,):
            raise RuntimeError("boom")
        return TrialOutcome(
            state="succeeded", run={"run_id": None}, metrics={"total_return_pct": trial.grid_position[0]}
        )

    trials, ledger, results = _plan([4], 1, budget=4)
    sweep = _search(trials, ledger, results, run_trial)
    assert sweep.stopped is None and results["complete"] is True
    failed = [entry for entry in results["trials"].values() if entry["state"] == "failed"]
    assert [(tuple(e["grid_position"]), e["code"], e["message"]) for e in failed] == [
        ((1,), "job_failed", "This run failed.")
    ]
    assert sorted(_proposed(results)) == [(0,), (1,), (2,), (3,)]


def test_a_cancel_mid_proposal_records_its_other_trials_cancelled_and_proposes_nothing_more() -> None:
    trials, ledger, results = _plan([3, 3], 3, budget=4)
    started: list[str] = []

    def run_trial(trial):
        started.append(trial.trial_id)
        return TrialOutcome(state="succeeded", run={"run_id": None}, metrics={"total_return_pct": 1})

    # Trials t01 to t04 start; the cancel is seen before t05.
    sweep = _search(trials, ledger, results, run_trial, stop_requested=lambda: len(started) >= 4)
    assert sweep.stopped == "cancelled" and results["complete"] is False
    assert started == ["t01", "t02", "t03", "t04"]
    assert len(results["optimizer"]["proposals"]) == 2
    states = [e["state"] for e in sorted(results["trials"].values(), key=lambda e: e["index"])]
    assert states == ["succeeded"] * 4 + ["cancelled"] * 2
    assert [r["state"] for r in ledger["records"]] == states


def test_the_wall_time_limit_stops_the_search_before_the_next_trial() -> None:
    trials, ledger, results = _plan([3, 3], 2, budget=4)
    started: list[str] = []

    def run_trial(trial):
        started.append(trial.trial_id)
        return TrialOutcome(state="succeeded", run={"run_id": None}, metrics={"total_return_pct": 1})

    # The limit passes once t03, the first trial of proposal 2, has started.
    sweep = _search(trials, ledger, results, run_trial, deadline_passed=lambda: len(started) >= 3)
    assert sweep.stopped == "sweep_time_limit" and results["complete"] is False
    assert started == ["t01", "t02", "t03"]
    entries = sorted(results["trials"].values(), key=lambda e: e["index"])
    assert [(e["state"], e["code"]) for e in entries] == [("succeeded", None)] * 3 + [("cancelled", "sweep_time_limit")]
    assert len(results["optimizer"]["proposals"]) == 2


@pytest.mark.parametrize(
    ("stop", "code"),
    [("stop_requested", "cancelled"), ("deadline_passed", "sweep_time_limit")],
)
def test_a_stop_between_proposals_proposes_nothing_more(stop: str, code: str) -> None:
    trials, ledger, results = _plan([3, 3], 3, budget=4)
    started: list[str] = []
    progress: list[tuple[int, int]] = []

    def run_trial(trial):
        started.append(trial.trial_id)
        return TrialOutcome(state="succeeded", run={"run_id": None}, metrics={"total_return_pct": 1})

    # The stop comes once proposal 1's three trials have run, before proposal 2 is made.
    sweep = _search(
        trials,
        ledger,
        results,
        run_trial,
        report=lambda done, total: progress.append((done, total)),
        **{stop: lambda: len(started) >= 3},
    )
    assert sweep.stopped == code and results["complete"] is False
    assert started == ["t01", "t02", "t03"]
    # No variant that never ran is counted as tried: one proposal, its three trials, nothing cancelled.
    assert [step["trial_id"] for step in results["optimizer"]["proposals"]] == ["t01"]
    assert [(e["trial_id"], e["state"]) for e in results["trials"].values()] == [
        ("t01", "succeeded"),
        ("t02", "succeeded"),
        ("t03", "succeeded"),
    ]
    assert results["trial_count"] == 3
    assert [(r["trial_id"], r["state"]) for r in ledger["records"]] == [
        ("t01", "succeeded"),
        ("t02", "succeeded"),
        ("t03", "succeeded"),
    ]
    # Progress ends on the trials that ran.
    assert progress[-1] == (3, 12)


@pytest.mark.parametrize(
    ("stop", "code"),
    [("stop_requested", "cancelled"), ("deadline_passed", "sweep_time_limit")],
)
def test_a_stop_before_the_first_proposal_proposes_and_runs_nothing(stop: str, code: str) -> None:
    trials, ledger, results = _plan([3, 3], 2, budget=4)
    saved: list[int] = []
    sweep = _search(
        trials,
        ledger,
        results,
        lambda trial: pytest.fail("a trial ran"),
        on_trial=lambda _sweep: saved.append(1),
        **{stop: lambda: True},
    )
    assert sweep.stopped == code and results["complete"] is False
    assert results["optimizer"]["proposals"] == [] and results["trials"] == {} and ledger["records"] == []
    assert results["trial_count"] == 0 and saved == []


def test_a_grid_smaller_than_the_budget_proposes_every_variant_exactly_once() -> None:
    trials, ledger, results = _plan([3, 2], 2, budget=64)
    progress: list[tuple[int, int]] = []
    sweep = _search(
        trials, ledger, results, _scored(lambda p, s: p[1] - p[0]), report=lambda d, t: progress.append((d, t))
    )
    assert sweep.stopped is None and results["complete"] is True
    assert sorted(_proposed(results)) == sorted(itertools.product(range(3), range(2)))
    assert results["optimizer"]["candidates"] == 6 and len(results["optimizer"]["proposals"]) == 6
    # Progress counts trials against the trials the budget allows on this grid.
    assert progress[0] == (0, 12) and progress[-1] == (11, 12)
    assert [done for done, _total in progress] == sorted({done for done, _total in progress})


def test_the_same_scores_give_the_same_proposals_and_records_every_time() -> None:
    def once():
        trials, ledger, results = _plan([4, 4], 2, budget=8)
        _search(trials, ledger, results, _scored(lambda p, s: ((p[0] * 7 + p[1] * 3) % 5) / 4 + s))
        return json.dumps([results, ledger], sort_keys=True)

    assert once() == once()


# ---------------------------------------------------------------------------
# Through the API and the job manager
# ---------------------------------------------------------------------------


def _view(app, csrf: str, session: str, job_id: str, *, models: bool = False) -> dict:
    headers = _read_headers(csrf, session) + ([("X-Krellbot-Fill-Models", "1")] if models else [])
    status, body = _get(app, f"/api/v1/jobs/{job_id}/sweep", headers)
    assert status == 200, body
    assert set(body["sweep"]) == SWEEP_VIEW_KEYS | {"optimizer"}
    return body


def _no_job(app, home: Path, csrf: str, session: str) -> None:
    status, listed = _get(app, "/api/v1/jobs", _read_headers(csrf, session))
    assert status == 200 and listed["jobs"] == []
    assert not app.state.krellbot.jobs.list_jobs()
    assert not (home / "research-sweeps").exists()


@pytest.mark.parametrize(
    ("optimizer", "message"),
    [
        (True, OPTIMIZER_SHAPE_MESSAGE),
        (None, OPTIMIZER_SHAPE_MESSAGE),
        ("gp_ucb_v1", OPTIMIZER_SHAPE_MESSAGE),
        ([], OPTIMIZER_SHAPE_MESSAGE),
        ({}, OPTIMIZER_SHAPE_MESSAGE),
        ({"model": "gp_ucb_v1"}, OPTIMIZER_SHAPE_MESSAGE),
        ({"budget": 4}, OPTIMIZER_SHAPE_MESSAGE),
        ({**SEARCH, "reveal": True}, OPTIMIZER_SHAPE_MESSAGE),
        ({**SEARCH, "seed": 7}, OPTIMIZER_SHAPE_MESSAGE),
        ({"model": "gp_ucb_v2", "budget": 4}, OPTIMIZER_MODEL_MESSAGE),
        ({"model": None, "budget": 4}, OPTIMIZER_MODEL_MESSAGE),
        ({**SEARCH, "budget": True}, OPTIMIZER_BUDGET_MESSAGE),
        ({**SEARCH, "budget": 4.0}, OPTIMIZER_BUDGET_MESSAGE),
        ({**SEARCH, "budget": "4"}, OPTIMIZER_BUDGET_MESSAGE),
        ({**SEARCH, "budget": 0}, OPTIMIZER_BUDGET_MESSAGE),
        ({**SEARCH, "budget": -1}, OPTIMIZER_BUDGET_MESSAGE),
        ({**SEARCH, "budget": 65}, OPTIMIZER_BUDGET_MESSAGE),
    ],
)
def test_a_malformed_optimizer_is_refused_in_fixed_words_before_any_job_exists(home: Path, optimizer, message) -> None:
    csv, pack, stamps = _inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    payload = _sweep(pack, csv, stamps)
    payload["optimizer"] = optimizer
    status, body = _submit_job(app, csrf, session, payload)
    assert status == 400, body
    assert (body["code"], body["message"]) == ("invalid_optimizer", message)
    _no_job(app, home, csrf, session)


@pytest.mark.parametrize(
    "kind", [None, "research.backtest", "research.batch", "research.walk_forward", "research.portfolio"]
)
def test_an_optimizer_on_any_other_job_kind_is_refused_before_any_job_exists(home: Path, kind) -> None:
    csv, pack, stamps = _inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    payload = {**_sweep(pack, csv, stamps), "in_sample_bars": 6, "out_of_sample_bars": 4, "optimizer": SEARCH}
    payload.pop("kind")
    if kind is not None:
        payload["kind"] = kind
    status, body = _submit_job(app, csrf, session, payload)
    assert status == 400, body
    assert (body["code"], body["message"]) == ("invalid_optimizer", OPTIMIZER_SWEEP_ONLY_MESSAGE)
    _no_job(app, home, csrf, session)


def test_a_budget_whose_trials_would_pass_the_cap_is_refused_before_any_job_exists(home: Path) -> None:
    csv, pack, stamps = _inputs(home, GRID_64)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    status, body = _submit_job(app, csrf, session, _sweep(pack, csv, stamps, optimizer={**SEARCH, "budget": 22}))
    assert status == 400, body
    assert body["code"] == "sweep_too_large"
    assert body["message"] == (
        "This Bayesian search could run 66 trials (22 variants times 3 cost scenarios); at most 64 are allowed. "
        "Choose a smaller variant budget or list fewer cost scenarios."
    )
    _no_job(app, home, csrf, session)


def test_a_grid_too_large_to_sweep_runs_when_its_budget_fits_the_cap(home: Path) -> None:
    csv, pack, stamps = _inputs(home, GRID_64)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    # A full sweep of these 64 variants at 3 cost scenarios is 192 trials, over the cap of 64.
    status, body = _submit_job(app, csrf, session, _sweep(pack, csv, stamps))
    assert (status, body["code"]) == (400, "sweep_too_large"), body
    # Bayesian search runs 4 of them: 12 trials.
    job_id = _run(app, csrf, session, _sweep(pack, csv, stamps, optimizer=SEARCH))
    sweep = _view(app, csrf, session, job_id)["sweep"]
    assert sweep["complete"] is True and sweep["optimizer"]["candidates"] == 64
    assert len(sweep["optimizer"]["proposals"]) == 4 and len(sweep["trials"]) == 12
    assert {t["state"] for t in sweep["trials"]} == {"succeeded"}
    assert len({tuple(t["grid_position"]) for t in sweep["trials"]}) == 4


def test_a_grid_over_64_variants_is_refused_before_any_job_exists_whatever_the_budget(home: Path) -> None:
    csv, pack, stamps = _inputs(home, GRID_64)
    # Lint refuses this pack when a job runs; sizing must refuse it before one exists.
    declared = json.loads(pack.read_text(encoding="utf-8"))
    declared["parameters"].append({"path": "indicators.sma2.len", "type": "integer", "values": [2, 3]})
    pack.write_text(json.dumps(declared), encoding="utf-8")
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    status, body = _submit_job(app, csrf, session, _sweep(pack, csv, stamps, optimizer={**SEARCH, "budget": 2}))
    assert status == 400, body
    assert body["code"] == "sweep_too_large"
    assert body["message"] == (
        "This pack declares 128 parameter combinations; at most 64 are allowed, with or without Bayesian "
        "search. Declare fewer values."
    )
    _no_job(app, home, csrf, session)


@pytest.mark.parametrize(
    ("budget", "scenarios", "total"),
    [(64, 1, None), (32, 2, None), (16, 4, None), (13, 5, 65), (33, 2, 66)],
)
def test_a_search_may_run_exactly_64_trials_and_not_one_more(budget: int, scenarios: int, total) -> None:
    payload = {
        "selection_metric": "total_return_pct",
        "cost_scenarios": [{"fee_bps": fee, "slippage_bps": 0} for fee in range(scenarios)],
        "optimizer": {**SEARCH, "budget": budget},
    }
    refusal = sweep_size_refusal({"parameters": GRID_64}, payload)
    if total is None:
        assert refusal is None
        return
    assert refusal == {
        "code": "sweep_too_large",
        "message": (
            f"This Bayesian search could run {total} trials ({budget} variants times {scenarios} cost scenarios); "
            "at most 64 are allowed. Choose a smaller variant budget or list fewer cost scenarios."
        ),
    }


def test_a_budget_of_64_on_a_64_variant_grid_at_one_cost_scenario_is_accepted_and_runs(home: Path, monkeypatch) -> None:
    csv, pack, stamps = _inputs(home, GRID_64)
    # With no score yet the search proposes the earliest variant, account 10 and stop 2: hold it, then cancel.
    entered, release, _started = _hold_trial(monkeypatch, 2, 10)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    payload = _sweep(pack, csv, stamps, optimizer={**SEARCH, "budget": 64}, cost_scenarios=SCENARIOS[:1])
    try:
        status, job = _submit_job(app, csrf, session, payload)
        assert status == 200, job
        assert entered.wait(20)
        # The runner sized it again and runs it: 64 trials, one per variant.
        assert _get_job(app, csrf, session, job["id"])[1]["progress"] == {"done": 0, "total": 64, "unit": "trial"}
        _cancel_job(app, csrf, session, job["id"])
    finally:
        release.set()
    assert _wait_terminal(app, csrf, session, job["id"])["state"] == "cancelled"


def _spies(monkeypatch) -> dict:
    """Count holdout scoring, reveals and confirmation runs, and the last bar each backtest is handed."""

    calls: dict = {"scorer": 0, "reveals": 0, "confirmations": 0, "last_bars": []}
    scorer = JobManager._score_sweep_holdout
    reveal = jobs_module.record_holdout_reveal
    build = Backtester.__init__
    research = ResearchService.run

    def score(self, *args, **kwargs):
        calls["scorer"] += 1
        return scorer(self, *args, **kwargs)

    def record(*args, **kwargs):
        calls["reveals"] += 1
        return reveal(*args, **kwargs)

    def construct(self, *args, **kwargs):
        candles = kwargs["candles"] if "candles" in kwargs else args[1]
        calls["last_bars"].append(candles[-1].ts_ms)
        build(self, *args, **kwargs)

    def run(self, request, **kwargs):
        calls["confirmations"] += request.confirmation is True
        return research(self, request, **kwargs)

    monkeypatch.setattr(JobManager, "_score_sweep_holdout", score)
    monkeypatch.setattr(jobs_module, "record_holdout_reveal", record)
    monkeypatch.setattr(Backtester, "__init__", construct)
    monkeypatch.setattr(ResearchService, "run", run)
    return calls


def test_the_search_never_scores_or_reveals_the_lock_nor_hands_the_engine_a_holdout_bar(
    home: Path, monkeypatch
) -> None:
    csv, pack, stamps = _inputs(home)
    _lock(home, stamps[22], stamps[23])
    calls = _spies(monkeypatch)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _sweep(pack, csv, stamps, optimizer=SEARCH))
    sweep = _view(app, csrf, session, job_id)["sweep"]
    assert len(sweep["optimizer"]["proposals"]) == 4 and len(sweep["trials"]) == 12
    assert all(t["state"] == "succeeded" and t["label"] == "development" for t in sweep["trials"])
    assert sweep["holdout"] == DEVELOPMENT_HOLDOUT and sweep["best"] is not None
    assert (calls["scorer"], calls["reveals"], calls["confirmations"]) == (0, 0, 0)
    assert calls["last_bars"] and max(calls["last_bars"]) < stamps[22]
    assert _reveal_count(home) == 0
    assert app.state.krellbot.jobs.label_for(job_id)["label"] == "development"

    # The same spies see a full sweep score the lock once: they would have caught the search doing so.
    exhaustive = _run(app, csrf, session, _sweep(pack, csv, stamps))
    assert (calls["scorer"], calls["reveals"], calls["confirmations"]) == (1, 1, 1)
    assert max(calls["last_bars"]) == stamps[23]
    assert _reveal_count(home) == 1
    assert app.state.krellbot.jobs.sweep_for(exhaustive)["sweep"]["holdout"]["status"] == "scored"


def test_declared_holdout_bounds_are_locked_and_never_revealed(home: Path) -> None:
    csv, pack, stamps = _inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    payload = _sweep(pack, csv, stamps, optimizer=SEARCH, holdout_from_ms=stamps[22], holdout_to_ms=stamps[23])
    job_id = _run(app, csrf, session, payload)
    assert _view(app, csrf, session, job_id)["sweep"]["holdout"] == DEVELOPMENT_HOLDOUT
    (lock,) = holdout_locks_for_strategy(home, "sma-cross")
    assert (lock.holdout_from_ms, lock.holdout_to_ms, lock.reveal_count) == (stamps[22], stamps[23], 0)


def _rewrite_bars(source: Path, target: Path, bars: list[int], factor: str) -> Path:
    """``source`` with every price of ``bars`` (0-based rows) multiplied by ``factor``."""

    from decimal import Decimal

    lines = source.read_text(encoding="utf-8").splitlines()
    for bar in bars:
        cells = lines[bar + 1].split(",")
        cells[1:5] = [str(Decimal(cell) * Decimal(factor)) for cell in cells[1:5]]
        lines[bar + 1] = ",".join(cells)
    # Bytes, so every platform writes the same line endings.
    target.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    return target


def _scored_evidence(sweep: dict) -> tuple:
    """What the search proposed, every trial's identity and score, and the best: never a run id.

    A run id hashes the dataset's digest, which covers every bar of the file, the holdout's included.
    """

    kept = ("trial_id", "index", "parameters", "grid_position", "cost_scenario", "fee_bps", "slippage_bps")
    trials = [
        {key: t[key] for key in (*kept, "pack_sha256", "config_sha256", "state", "code", "metrics")}
        for t in sweep["trials"]
    ]
    best = {key: value for key, value in sweep["best"].items() if key != "run_id"}
    return sweep["optimizer"], trials, best


def test_changing_only_the_holdout_bars_leaves_every_proposal_and_trial_identical(home: Path) -> None:
    csv, pack, stamps = _inputs(home)
    _lock(home, stamps[22], stamps[23])
    holdout_changed = _rewrite_bars(csv, home / "inputs" / "holdout-changed.csv", [22, 23], "7")
    development_changed = _rewrite_bars(csv, home / "inputs" / "development-changed.csv", [8], "0.5")
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)

    def evidence(dataset: Path) -> tuple:
        job_id = _run(app, csrf, session, _sweep(pack, dataset, stamps, optimizer=SEARCH))
        return _scored_evidence(_view(app, csrf, session, job_id)["sweep"])

    base = evidence(csv)
    assert hashlib.sha256(holdout_changed.read_bytes()).digest() != hashlib.sha256(csv.read_bytes()).digest()
    assert evidence(holdout_changed) == base
    # A changed development bar changes what is scored and proposed: the comparison can tell.
    changed = evidence(development_changed)
    assert changed[0] != base[0] and changed[1] != base[1]
    assert _reveal_count(home) == 0


def test_the_same_inputs_give_identical_records_under_any_default_decimal_context(home: Path, monkeypatch) -> None:
    csv, pack, stamps = _inputs(home)
    _lock(home, stamps[22], stamps[23])

    def records() -> tuple:
        # A new manager starts new worker threads, which take the process's default context.
        app = _build_app(home)
        csrf, session = _bootstrap_session(app)
        job_id = _run(app, csrf, session, _sweep(pack, csv, stamps, optimizer=SEARCH))
        sweep = _view(app, csrf, session, job_id)["sweep"]
        # The ledger names the job as its experiment; everything else must match.
        ledger = [{key: value for key, value in record.items() if key != "experiment_id"} for record in sweep["ledger"]]
        return sweep["optimizer"], sweep["trials"], ledger, sweep["best"]

    baseline = records()
    # Only the rounding: the backtest engine itself reads the thread's precision (``propose`` ignores
    # every field of the caller's context: tests/test_bayesian_arithmetic.py).
    monkeypatch.setattr(DefaultContext, "rounding", ROUND_DOWN)
    assert records() == baseline
    assert _reveal_count(home) == 0


def test_a_cancel_mid_search_keeps_the_proposals_and_trials_done_and_proposes_nothing_more(
    home: Path, monkeypatch
) -> None:
    csv, pack, stamps = _inputs(home)
    _lock(home, stamps[22], stamps[23])
    # The second proposal on this 3 x 3 grid is the corner farthest from the first: stop 50, account 100.
    entered, release, started = _hold_trial(monkeypatch, 50, 100)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    try:
        status, job = _submit_job(app, csrf, session, _sweep(pack, csv, stamps, optimizer=SEARCH))
        assert status == 200, job
        job_id = job["id"]
        assert entered.wait(20)
        running = _view(app, csrf, session, job_id)
        assert running["state"] == "running"
        assert len(running["sweep"]["optimizer"]["proposals"]) == 2
        assert [t["state"] for t in running["sweep"]["trials"]] == ["succeeded"] * 3 + ["not_run"] * 3
        status, cancelling = _cancel_job(app, csrf, session, job_id)
        assert status == 200 and cancelling["state"] == "cancelling", cancelling
    finally:
        release.set()
    final = _wait_terminal(app, csrf, session, job_id)
    assert final["state"] == "cancelled" and final["progress"] == {"done": 3, "total": 12, "unit": "trial"}
    assert started[-1] == (50, 100)
    sweep = _view(app, csrf, session, job_id)["sweep"]
    assert len(sweep["optimizer"]["proposals"]) == 2
    assert [t["state"] for t in sweep["trials"]] == ["succeeded"] * 3 + ["cancelled"] * 3
    assert [r["state"] for r in sweep["ledger"]] == [t["state"] for t in sweep["trials"]]
    assert sweep["trials"][3]["message"] == "The sweep was cancelled before this trial's result was kept."
    assert sweep["complete"] is False and sweep["best"] is None
    assert sweep["holdout"] == DEVELOPMENT_HOLDOUT and _reveal_count(home) == 0


def test_the_wall_time_limit_stops_the_search_and_fails_the_job_in_fixed_words(home: Path, monkeypatch) -> None:
    csv, pack, stamps = _inputs(home)
    ticks = {"now": -200.0}

    def clock() -> float:
        ticks["now"] += 200.0
        return ticks["now"]

    # Proposal 1 is made at 200 s and its trials start at 400, 600 and 800 s; proposal 2 is not made at
    # 1000 s, past the 900 s limit.
    monkeypatch.setattr(jobs_module, "_sweep_clock", clock)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _sweep(pack, csv, stamps, optimizer=SEARCH), expect="failed")
    snap = _get_job(app, csrf, session, job_id)[1]
    assert snap["error"]["code"] == "sweep_time_limit"
    assert snap["progress"] == {"done": 3, "total": 12, "unit": "trial"}
    sweep = _view(app, csrf, session, job_id)["sweep"]
    assert len(sweep["optimizer"]["proposals"]) == 1
    assert [(t["state"], t["code"]) for t in sweep["trials"]] == [("succeeded", None)] * 3
    assert [(r["trial_id"], r["state"]) for r in sweep["ledger"]] == [
        (t["trial_id"], "succeeded") for t in sweep["trials"]
    ]
    # No holdout is locked on this home, and the entry says so.
    assert sweep["complete"] is False and sweep["best"] is None and sweep["holdout"] == NO_LOCK_HOLDOUT


def test_a_restart_mid_search_reads_interrupted_with_each_proposal_and_its_trials(home: Path, monkeypatch) -> None:
    csv, pack, stamps = _inputs(home)
    entered, release, _started = _hold_trial(monkeypatch, 50, 100)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    original = app.state.krellbot.jobs
    try:
        status, job = _submit_job(app, csrf, session, _sweep(pack, csv, stamps, optimizer=SEARCH))
        assert status == 200 and entered.wait(20), job
        job_id = job["id"]
        restored = JobManager(home=home, runner=lambda _req: pytest.fail("a restored job must never run"))
        assert restored.get(job_id).state == "interrupted"
        loaded = restored.sweep_for(job_id)
        assert loaded["state"] == "interrupted"
        sweep = loaded["sweep"]
        assert [step["trial_id"] for step in sweep["optimizer"]["proposals"]] == ["t01", "t04"]
        assert [t["state"] for t in sweep["trials"]] == ["succeeded"] * 3 + ["not_run"] * 3
        assert restored._jobs[job_id].member_runs == [t["run"] for t in sweep["trials"][:3]]
        original.cancel(job_id)
    finally:
        release.set()
    deadline = time.monotonic() + 20
    while original.get(job_id).state not in jobs_module.JOB_STATES_TERMINAL:
        assert time.monotonic() < deadline
        time.sleep(0.01)


def test_every_scored_trial_of_a_search_declares_its_fill_model(home: Path) -> None:
    csv, pack, stamps = _inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _sweep(pack, csv, stamps, optimizer=SEARCH))
    body = _view(app, csrf, session, job_id, models=True)
    rows = body["fill_models"]
    assert [row["run_id"] for row in rows] == [t["run_id"] for t in body["sweep"]["trials"]]
    assert all(row["model"]["id"] == "next_open" and row["model"]["size"] == "unknown" for row in rows)
    assert len(rows) == 12 and len(body["sweep"]["optimizer"]["proposals"]) == 4


@pytest.mark.parametrize("locked", [False, True], ids=["no_lock", "lock_past_the_window"])
def test_a_failing_trial_is_recorded_and_the_next_proposal_ignores_it(home: Path, monkeypatch, locked) -> None:
    csv, pack, stamps = _inputs(home)
    if locked:
        _lock(home, stamps[22], stamps[23])
    research = ResearchService.run

    def run(self, request, **kwargs):
        risk = (request.pack or {}).get("risk", {})
        if (risk.get("stop", {}).get("pct"), risk.get("max_account_pct")) == (2, 25):
            raise RuntimeError(f"boom in {home}")
        return research(self, request, **kwargs)

    monkeypatch.setattr(ResearchService, "run", run)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _sweep(pack, csv, stamps, optimizer=SEARCH))
    sweep = _view(app, csrf, session, job_id)["sweep"]
    first = sweep["trials"][0]
    assert (first["parameters"], first["state"], first["code"]) == (
        {"risk.stop.pct": 2, "risk.max_account_pct": 25},
        "failed",
        "job_failed",
    )
    assert [step["prior_scores"] for step in sweep["optimizer"]["proposals"]] == [0, 0, 1, 2]
    variants = [tuple(t["grid_position"]) for t in sweep["trials"][::3]]
    assert len(set(variants)) == 4 and variants[1] == (0, 1)
    assert "boom" not in json.dumps(sweep) and str(home) not in json.dumps(sweep)
    # Which bars the failed trial scored is unknown, so while a lock exists the search cannot show they missed it,
    # in the full sweep's words; with no lock there is nothing to miss, and the entry says none is locked.
    assert sweep["holdout"] == (
        _refused("best_trial_scored_holdout", unknown_scored_bars_message(MARKET)) if locked else NO_LOCK_HOLDOUT
    )
    assert _reveal_count(home) == 0


def test_a_metric_no_trial_has_a_value_for_steers_by_uncertainty_alone_and_picks_no_best(home: Path) -> None:
    csv, pack, stamps = _inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    # The window spans under a day, so no trial has a CAGR.
    job_id = _run(app, csrf, session, _sweep(pack, csv, stamps, optimizer=SEARCH, selection_metric="cagr_pct"))
    sweep = _view(app, csrf, session, job_id)["sweep"]
    proposals = sweep["optimizer"]["proposals"]
    assert [(p["prior_scores"], p["mean"], p["spread"]) for p in proposals] == [
        (0, "0.000000000000", "1.000000000000")
    ] * 4
    # A flat prior: the earliest variants in declared order.
    assert [tuple(t["grid_position"]) for t in sweep["trials"][::3]] == [(0, 0), (0, 1), (0, 2), (1, 0)]
    assert sweep["complete"] is True and sweep["best"] is None and sweep["holdout"] == NO_LOCK_HOLDOUT


def test_a_grid_smaller_than_the_budget_runs_every_variant_once_and_picks_the_full_sweeps_best(home: Path) -> None:
    csv, pack, stamps = _inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    searched = _view(
        app, csrf, session, _run(app, csrf, session, _sweep(pack, csv, stamps, optimizer={**SEARCH, "budget": 64}))
    )
    sweep = searched["sweep"]
    assert sweep["optimizer"]["candidates"] == 9 and len(sweep["optimizer"]["proposals"]) == 9
    assert sweep["complete"] is True and len(sweep["trials"]) == 27
    assert sorted(tuple(t["grid_position"]) for t in sweep["trials"][::3]) == sorted(
        itertools.product(range(3), repeat=2)
    )
    full = app.state.krellbot.jobs.sweep_for(_run(app, csrf, session, _sweep(pack, csv, stamps)))["sweep"]
    assert sweep["parameters"] == GRID
    # The same best score; on a tie the search's earliest trial may be another variant with that score.
    assert sweep["best"]["metric_value"] == full["best"]["metric_value"]
    tied = [
        t["parameters"]
        for t in full["trials"]
        if t["cost_scenario"] == 0 and t["metrics"]["total_return_pct"] == full["best"]["metric_value"]
    ]
    assert sweep["best"]["parameters"] in tied


def test_a_window_that_reaches_the_lock_refuses_every_trial_and_the_search_learns_nothing(home: Path) -> None:
    csv, pack, stamps = _inputs(home)
    # The setup's window (bars 3 to 21) reaches a holdout locked on bars 15 and 16.
    _lock(home, stamps[15], stamps[16])
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _sweep(pack, csv, stamps, optimizer={**SEARCH, "budget": 3}))
    sweep = _view(app, csrf, session, job_id)["sweep"]
    assert {(t["state"], t["code"]) for t in sweep["trials"]} == {("failed", "holdout_overlap")}
    assert len(sweep["trials"]) == 9
    assert [step["prior_scores"] for step in sweep["optimizer"]["proposals"]] == [0, 0, 0]
    assert sweep["best"] is None and sweep["holdout"] == DEVELOPMENT_HOLDOUT
    assert _reveal_count(home) == 0


MARKET = "sma-cross on kraken SUIUSD 1h"


def _refused(code: str, message: str) -> dict:
    return {**DEVELOPMENT_HOLDOUT, "status": "refused", "code": code, "message": message}


@pytest.mark.parametrize("optimizer", [SEARCH, None], ids=["search", "full_sweep"])
def test_a_lock_set_mid_search_over_bars_a_trial_scored_refuses_the_entry_as_a_full_sweep_does(
    home: Path, monkeypatch, optimizer
) -> None:
    csv, pack, stamps = _inputs(home)
    entered, release, _started = _hold_trial(monkeypatch, 50, 100)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    try:
        status, job = _submit_job(app, csrf, session, _sweep(pack, csv, stamps, optimizer=optimizer))
        assert status == 200, job
        assert entered.wait(20)
        # Another Krellbot locks bars 20 and 21, which every trial so far scored.
        _lock_elsewhere(home, stamps[20], stamps[21])
    finally:
        release.set()
    final = _wait_terminal(app, csrf, session, job["id"])
    assert final["state"] == "succeeded"
    status, body = _get(app, f"/api/v1/jobs/{job['id']}/sweep", _read_headers(csrf, session))
    assert status == 200, body
    sweep = body["sweep"]
    # Cost reruns after the lock were refused, so which bars they read is unknown: both answer in these words.
    holdout = sweep["holdout"]
    assert (holdout["status"], holdout["code"], holdout["message"]) == (
        "refused",
        "best_trial_scored_holdout",
        unknown_scored_bars_message(MARKET),
    )
    if optimizer:
        # The search's second proposal (t04) was held: proposal 1 had scored the bars now locked.
        assert [t["state"] for t in sweep["trials"][:3]] == ["succeeded"] * 3
        assert {(t["state"], t["code"]) for t in sweep["trials"][3:]} == {("failed", "holdout_overlap")}
        assert holdout == _refused("best_trial_scored_holdout", unknown_scored_bars_message(MARKET))
    assert _reveal_count(home) == 0


def test_a_lock_set_mid_search_is_flagged_when_a_cancel_ends_the_search(home: Path, monkeypatch) -> None:
    csv, pack, stamps = _inputs(home)
    entered, release, _started = _hold_trial(monkeypatch, 50, 100)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    try:
        status, job = _submit_job(app, csrf, session, _sweep(pack, csv, stamps, optimizer=SEARCH))
        assert status == 200, job
        assert entered.wait(20)
        _lock_elsewhere(home, stamps[20], stamps[21])
        _cancel_job(app, csrf, session, job["id"])
    finally:
        release.set()
    assert _wait_terminal(app, csrf, session, job["id"])["state"] == "cancelled"
    sweep = _view(app, csrf, session, job["id"])["sweep"]
    assert [t["state"] for t in sweep["trials"][:3]] == ["succeeded"] * 3
    assert sweep["holdout"] == _refused("best_trial_scored_holdout", trial_scored_holdout_message(MARKET))
    assert _reveal_count(home) == 0


def _limit_after_one_proposal(monkeypatch, at_limit) -> None:
    """The wall-time limit passes when proposal 2 would be made; ``at_limit()`` runs just before."""

    ticks = {"now": -200.0}

    def clock() -> float:
        ticks["now"] += 200.0
        if ticks["now"] == 1000.0:
            at_limit()
        return ticks["now"]

    monkeypatch.setattr(jobs_module, "_sweep_clock", clock)


@pytest.mark.parametrize(
    ("bars", "expected"),
    [
        ((20, 21), _refused("best_trial_scored_holdout", trial_scored_holdout_message(MARKET))),
        # A lock on bars no trial scored covers nothing a trial scored.
        ((22, 23), DEVELOPMENT_HOLDOUT),
    ],
    ids=["over_scored_bars", "past_the_window"],
)
def test_a_lock_set_mid_search_is_read_when_the_time_limit_ends_the_search(
    home: Path, monkeypatch, bars, expected
) -> None:
    csv, pack, stamps = _inputs(home)
    _limit_after_one_proposal(monkeypatch, lambda: _lock(home, stamps[bars[0]], stamps[bars[1]]))
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _sweep(pack, csv, stamps, optimizer=SEARCH), expect="failed")
    sweep = _view(app, csrf, session, job_id)["sweep"]
    assert [t["state"] for t in sweep["trials"]] == ["succeeded"] * 3
    assert sweep["holdout"] == expected
    assert _reveal_count(home) == 0


def test_a_lock_store_that_cannot_be_read_when_the_search_ends_refuses_the_entry(home: Path, monkeypatch) -> None:
    csv, pack, stamps = _inputs(home)
    _lock(home, stamps[22], stamps[23])
    _limit_after_one_proposal(monkeypatch, lambda: holdout_locks_path(home).write_text("{", encoding="utf-8"))
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _sweep(pack, csv, stamps, optimizer=SEARCH), expect="failed")
    sweep = _view(app, csrf, session, job_id)["sweep"]
    assert [t["state"] for t in sweep["trials"]] == ["succeeded"] * 3
    assert sweep["holdout"] == _refused("holdout_locks_unreadable", HOLDOUT_LOCKS_UNREADABLE_MESSAGE)
    assert holdout_locks_path(home).read_text(encoding="utf-8") == "{"


def test_with_no_lock_the_search_says_none_is_locked_with_the_full_sweeps_status_and_code(home: Path) -> None:
    csv, pack, stamps = _inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _sweep(pack, csv, stamps, optimizer=SEARCH))
    sweep = _view(app, csrf, session, job_id)["sweep"]
    assert all(t["state"] == "succeeded" for t in sweep["trials"]) and sweep["best"] is not None
    assert sweep["holdout"] == NO_LOCK_HOLDOUT
    assert not holdout_locks_path(home).exists()
    # A full sweep on the same home answers with the same status and code, in words about a full sweep.
    exhaustive = _run(app, csrf, session, _sweep(pack, csv, stamps))
    exhaustive = app.state.krellbot.jobs.sweep_for(exhaustive)["sweep"]["holdout"]
    assert (exhaustive["status"], exhaustive["code"], exhaustive["message"]) == (
        "no_lock",
        "holdout_not_locked",
        no_lock_message(MARKET),
    )
    assert not holdout_locks_path(home).exists()


def test_declared_bounds_no_trial_could_lock_read_as_no_lock(home: Path) -> None:
    csv, pack, stamps = _inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    # Bounds on bars 15 and 16, inside the window (bars 3 to 21): every trial is refused, so none writes the lock.
    payload = _sweep(
        pack, csv, stamps, optimizer={**SEARCH, "budget": 2}, holdout_from_ms=stamps[15], holdout_to_ms=stamps[16]
    )
    job_id = _run(app, csrf, session, payload)
    sweep = _view(app, csrf, session, job_id)["sweep"]
    assert {(t["state"], t["code"]) for t in sweep["trials"]} == {("failed", "holdout_overlap")}
    assert sweep["best"] is None and sweep["holdout"] == NO_LOCK_HOLDOUT
    assert not holdout_locks_path(home).exists()


@pytest.mark.parametrize("locked", [False, True], ids=["no_lock", "lock_past_the_window"])
def test_a_cancel_before_the_first_proposal_says_only_what_is_true_of_the_lock(home: Path, monkeypatch, locked) -> None:
    csv, pack, stamps = _inputs(home)
    if locked:
        _lock(home, stamps[22], stamps[23])
    held, go = threading.Event(), threading.Event()
    propose = bayesian_sweep.propose

    def held_propose(*args, **kwargs):
        held.set()
        assert go.wait(20)
        return propose(*args, **kwargs)

    monkeypatch.setattr(bayesian_sweep, "propose", held_propose)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    try:
        status, job = _submit_job(app, csrf, session, _sweep(pack, csv, stamps, optimizer=SEARCH))
        assert status == 200 and held.wait(20), job
        _cancel_job(app, csrf, session, job["id"])
    finally:
        go.set()
    assert _wait_terminal(app, csrf, session, job["id"])["state"] == "cancelled"
    sweep = _view(app, csrf, session, job["id"])["sweep"]
    assert sweep["trials"] == [] and sweep["optimizer"]["proposals"] == []
    # With a lock, no trial scored any bar it could cover; without one, none is locked.
    assert sweep["holdout"] == (DEVELOPMENT_HOLDOUT if locked else NO_LOCK_HOLDOUT)


def test_a_lock_store_that_cannot_be_read_from_the_start_refuses_every_trial_and_the_entry(home: Path) -> None:
    csv, pack, stamps = _inputs(home)
    holdout_locks_path(home).parent.mkdir(parents=True, exist_ok=True)
    holdout_locks_path(home).write_text("{", encoding="utf-8")
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _sweep(pack, csv, stamps, optimizer={**SEARCH, "budget": 2}))
    sweep = _view(app, csrf, session, job_id)["sweep"]
    assert {(t["state"], t["code"]) for t in sweep["trials"]} == {("failed", "holdout_locks_unreadable")}
    # No trial succeeded, and still the entry does not say whether a lock exists: it cannot be known.
    assert sweep["holdout"] == _refused("holdout_locks_unreadable", HOLDOUT_LOCKS_UNREADABLE_MESSAGE)
    assert holdout_locks_path(home).read_text(encoding="utf-8") == "{"


@pytest.mark.parametrize(
    ("locked_pair", "expected"),
    [("XRPUSD", DEVELOPMENT_HOLDOUT), ("SUIUSD", NO_LOCK_HOLDOUT)],
    ids=["lock_on_the_market_searched", "lock_on_the_packs_first_market"],
)
def test_the_search_reads_the_lock_of_the_market_it_ran_not_the_packs_first(home: Path, locked_pair, expected) -> None:
    csv, pack, stamps = _inputs(home)
    declared = json.loads(pack.read_text(encoding="utf-8"))
    declared["markets"] = [{"venue": "kraken", "pair": "SUIUSD"}, {"venue": "kraken", "pair": "XRPUSD"}]
    assert pack_lint.check(declared) == []
    pack.write_text(json.dumps(declared), encoding="utf-8")
    # A lock past the window (bars 22 and 23), which no trial's bars reach.
    record_holdout_lock(
        home,
        HoldoutLockKey("sma-cross", "kraken", locked_pair, "1h"),
        holdout_from_ms=stamps[22],
        holdout_to_ms=stamps[23],
        locked_at="2026-12-01T00:00:00Z",
        job_id="lock",
        run_id=None,
    )
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _sweep(pack, csv, stamps, optimizer={**SEARCH, "budget": 2}, pair="XRPUSD"))
    sweep = _view(app, csrf, session, job_id)["sweep"]
    assert [(t["state"], t["run"]["inputs"]["pair"]) for t in sweep["trials"]] == [("succeeded", "XRPUSD")] * 6
    assert sweep["holdout"] == expected


@pytest.mark.parametrize(
    ("pair", "locked"),
    [("DOGEUSD", False), ("DOGEUSD", True), ("", False)],
    ids=["no_lock", "lock_left_on_a_market_the_strategy_dropped", "an_empty_pair"],
)
def test_a_search_on_a_pair_its_strategy_has_no_market_for_says_whether_one_is_locked_there(
    home: Path, pair: str, locked: bool
) -> None:
    csv, pack, stamps = _inputs(home)
    if locked:
        # Locks are the strategy's: one set while it still named DOGEUSD stays after the pack drops that market.
        record_holdout_lock(
            home,
            HoldoutLockKey("sma-cross", "kraken", "DOGEUSD", "1h"),
            holdout_from_ms=stamps[22],
            holdout_to_ms=stamps[23],
            locked_at="2026-12-01T00:00:00Z",
            job_id="lock",
            run_id=None,
        )
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    job_id = _run(app, csrf, session, _sweep(pack, csv, stamps, optimizer={**SEARCH, "budget": 2}, pair=pair))
    sweep = _view(app, csrf, session, job_id)["sweep"]
    # The pack names only kraken SUIUSD: every trial is refused before it meets a lock or scores a bar.
    assert {(t["state"], t["code"]) for t in sweep["trials"]} == {("failed", "pack_has_no_market")}
    assert len(sweep["trials"]) == 6 and sweep["best"] is None
    assert sweep["holdout"] == (DEVELOPMENT_HOLDOUT if locked else NO_LOCK_HOLDOUT)


def test_a_search_sent_as_a_confirmation_is_refused_in_its_own_words_before_any_job_exists(home: Path) -> None:
    csv, pack, stamps = _inputs(home)
    app = _build_app(home)
    csrf, session = _bootstrap_session(app)
    status, body = _submit_job(
        app, csrf, session, _sweep(pack, csv, stamps, optimizer=SEARCH, confirmation=True, **_holdout(stamps))
    )
    assert (status, body["code"], body["message"]) == (400, "invalid_sweep", SEARCH_CONFIRMATION_MESSAGE)
    assert body["message"] == (
        "Bayesian search never scores a holdout, so it takes no confirmation. Send it without confirmation."
    )
    _no_job(app, home, csrf, session)
    # A full sweep sent as a confirmation keeps its own words.
    status, body = _submit_job(app, csrf, session, _sweep(pack, csv, stamps, confirmation=True, **_holdout(stamps)))
    assert (status, body["code"], body["message"]) == (400, "invalid_sweep", SWEEP_CONFIRMATION_MESSAGE)
    assert body["message"] == (
        "A sweep scores the locked holdout itself, once, for its best trial. Send it without confirmation."
    )
    _no_job(app, home, csrf, session)
