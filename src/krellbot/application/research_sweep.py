"""Parameter and cost sweep with a complete trial ledger (F24).

A ``research.sweep`` request runs one pack or revision over a bounded grid:
every variant of the pack's declared ``parameters``
(`krellbot.pack.parameters.variants`, M29.8) crossed with an optional
``cost_scenarios`` list of 1 to ``MAX_COST_SCENARIOS`` distinct
``{fee_bps, slippage_bps}`` pairs. Without the list the sweep has one cost
scenario: the request's own ``fee_bps`` and ``slippage_bps`` (the engine's
defaults when it sends none). A pack without ``parameters`` is a grid of one
variant, the pack itself, so its sweep varies the costs only.

This module owns the sweep's shape, its trials, its selection and its files;
the job layer (``krellbot.api.jobs``) owns the job, the runs and the route.

The caps:

  * At most ``MAX_SWEEP_TRIALS`` (64, M29.8's ``parameters.MAX_VARIANTS``)
    trials: declared variants times cost scenarios. A larger sweep is refused
    with 400 ``sweep_too_large`` before any job exists
    (``sweep_size_refusal``), and again before its first trial if the pack
    grew in between.
  * One trial at a time, inside the one running job: a sweep is one job, so
    the job queue's limits are unchanged. With research workers the job
    layer scores a grid's trials in a few processes, ahead of the one it
    records (``krellbot.api.trial_workers``, ADR 1159), and still records
    them here one at a time, in order, as one worker does.
  * ``SWEEP_WALL_TIME_LIMIT_S`` (15 minutes) of wall time, checked before
    each trial starts. A trial that has started runs to its end, because a
    backtest is never cut short, and the holdout run follows a sweep that
    ran every trial, so a sweep can pass the limit by at most one trial plus
    its holdout run. A sweep that reaches the limit records every trial it
    did not reach as cancelled (``sweep_time_limit``), chooses no best
    trial, scores no holdout, and fails with ``sweep_time_limit``.

The trials, in order: the variants in declared order (the first declared
parameter varies slowest), and for each variant its cost scenarios in the
order the request lists them. A trial's id is ``t01``, ``t02``, … in that
order. A variant's trial at the first cost scenario is an ordinary research
run of that variant; its trials at the other scenarios are M28.9's cost
reruns of it (``ResearchService.cost_rerun``), so the sweep adds no second
way to rerun at other costs. Every trial scores the dataset bytes the sweep
read when it started: a trial that read other bytes keeps no result
(``dataset_changed``). Each trial lints its variant with
``expand_parameters=False``; the sweep lints the whole grid once, first.

The ledger: every trial is written to ``<home>/research-sweeps/<job_id>/``
in two files, each rewritten whole by an atomic write as each trial ends
(the ledger first):

  * ``ledger.json`` holds the trials' ``research.experiments.record_trial``
    records, unchanged: four fields each (``experiment_id`` is the job id),
    with ``DuplicateTrial`` refusing a repeated trial id, and no ``equity``,
    ``return_pct`` or ``pnl``.
  * ``results.json`` holds each trial's run record (M29.1, with its run id)
    and its receipt metrics, keyed by trial id, with the declared grid, the
    cost scenarios, the selection, the best trial and the holdout.

Every trial is recorded, none dropped: ``succeeded`` with its metrics,
``failed`` with its refusal code, or ``cancelled``. A cancel stops between
trials (M29.4); the trial in flight then keeps no result, and every trial not
reached is recorded ``cancelled`` too, with a run record of the inputs the
sweep resolved for it, so every trial counts toward M29.1's variants tried.
Messages are fixed text chosen by code (``trial_message``), never a service
or exception message, so no path or exception text reaches the files.

Selection: the request names one receipt metric before the run
(``SELECTION_METRICS``). The best trial is chosen among the trials at the
first cost scenario, the costs the sweep is selected under; choosing across
scenarios would only pick the cheapest costs. Higher is better for every
selectable metric but ``max_drawdown_pct`` (the drop, as a positive
percentage), where lower is. A trial that did not succeed, or whose value is
null (``cagr_pct`` under a day, ``return_to_dd`` with no drawdown), is never
best. Ties go to the earliest trial. The other scenarios show which
parameters would win under them (``best_by_cost_scenario``), chosen the same
way, and the neighbour view lists the trials one declared step away from the
best on each parameter: the values next to the best one in the declared,
ascending list, at the best trial's cost scenario. A best trial, its
neighbours and the bests per scenario exist only for a sweep that ran every
trial.

Every trial scores in-sample data only: a trial meets the strategy's
holdout lock (M29.6) as any research run does, so one whose window touches
the locked holdout is refused ``holdout_overlap``. Once every trial has run,
the job layer scores the locked holdout exactly once, for the best trial: a
confirmation run of its variant at its costs over the lock's own bounds,
recorded as a reveal through M29.6's store and labelled a confirmation
(``research.run_label``). A strategy with no lock gets no holdout run and no
reveal, and the sweep says so (``HOLDOUT_NO_LOCK``). A lock another Krellbot
on the same home set while the sweep ran can cover bars the trials already
scored (any trial's bars, whatever bytes it read), or the bars a trial
scored cannot be known: then the holdout is refused before any run
(``best_trial_scored_holdout``), with no reveal and no confirmation label.
A cancel that lands after the reveal was recorded stops nothing (no
checkpoint is left): the job reads cancelled, and the sweep says the cancel
came after the holdout was scored (``sweep_view``'s ``note``).

Every figure is a backtest, never market performance: the files say so in
``basis`` and ``labels``.

Bayesian search: a request with ``optimizer`` (``optimizer_refusal``) runs at
most its budget of variants, chosen one at a time from the development
results so far (``application.bayesian_sweep``), each at every cost scenario.
Only proposed variants are trials, in run order; ``results.json`` adds the
search's record under ``optimizer``. It never scores the locked holdout.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from krellbot.backtest.receipt import pack_sha256
from krellbot.pack import parameters as pack_parameters
from krellbot.research.experiments import record_trial
from krellbot.research.run_label import run_label
from krellbot.strategy_ir.v1 import strip_editor

SWEEP_SCHEMA_VERSION = "1"

# The trial cap: the pack format's grid cap, so a declared grid fits one sweep
# at a single cost scenario (M29.8 asks that it not be defined twice).
MAX_SWEEP_TRIALS = pack_parameters.MAX_VARIANTS
MAX_COST_SCENARIOS = 9
# A cost scenario's fee and slippage, each in whole basis points: 0 to 10%.
MAX_SCENARIO_BPS = 1000
# Wall time a sweep may start trials in: 15 minutes (see the module docstring).
SWEEP_WALL_TIME_LIMIT_S = 900
SWEEP_WALL_TIME_LIMIT_WORDS = "15 minutes"
# A sweep job's progress counts its trials.
SWEEP_PROGRESS_UNIT = "trial"

SWEEP_BASIS = "backtest"
SWEEP_LABELS: tuple[str, ...] = ("simulated",)

LEDGER_FILENAME = "ledger.json"
RESULTS_FILENAME = "results.json"

TRIAL_SUCCEEDED = "succeeded"
TRIAL_FAILED = "failed"
TRIAL_CANCELLED = "cancelled"
# Listed but not yet run: only while the sweep runs, or after a restart cut it short.
TRIAL_NOT_RUN = "not_run"

CODE_INVALID_SWEEP = "invalid_sweep"
CODE_INVALID_SELECTION_METRIC = "invalid_selection_metric"
CODE_SWEEP_TOO_LARGE = "sweep_too_large"
CODE_SWEEP_TIME_LIMIT = "sweep_time_limit"
CODE_SWEEP_NOT_SAVED = "sweep_not_saved"
CODE_DATASET_CHANGED = "dataset_changed"
# A trial whose run raised: recorded with this code and never the exception's text.
CODE_TRIAL_FAILED = "job_failed"
CODE_TRIAL_CANCELLED = "cancelled"
CODE_NO_BEST_TRIAL = "no_best_trial"
CODE_HOLDOUT_NOT_LOCKED = "holdout_not_locked"
# A lock set while the sweep ran covers bars the best trial already scored.
CODE_BEST_TRIAL_SCORED_HOLDOUT = "best_trial_scored_holdout"

# The receipt's metric keys (``backtest.receipt.build_receipt``), all of them.
RECEIPT_METRIC_KEYS: tuple[str, ...] = (
    "total_return_pct",
    "cagr_pct",
    "max_drawdown_pct",
    "return_to_dd",
    "per_year",
    "trade_count",
    "exposure_pct",
    "buy_and_hold",
)
SELECTION_HIGHER = "higher"
SELECTION_LOWER = "lower"
# The receipt metrics a sweep can pick its best trial by, with the direction
# that is better. ``per_year`` and ``buy_and_hold`` are not one number, and
# ``trade_count`` and ``exposure_pct`` have no better direction.
SELECTION_METRICS: dict[str, str] = {
    "total_return_pct": SELECTION_HIGHER,
    "cagr_pct": SELECTION_HIGHER,
    "max_drawdown_pct": SELECTION_LOWER,
    "return_to_dd": SELECTION_HIGHER,
}
# The cost scenario the best trial is chosen under: the first one listed.
SELECTION_COST_SCENARIO = 0
SELECTION_RULE = (
    "The best trial has the best value of the selection metric among the trials at the first cost "
    "scenario that succeeded with a value for it (higher is better, or lower for max_drawdown_pct); "
    "a tie goes to the earliest trial."
)

SWEEP_STRATEGY_MESSAGE = "A sweep runs one strategy: give a pack_path or a revision_id, not both."
SWEEP_PIN_MESSAGE = "A sweep cannot pin a window. Run it without a pin id."
SWEEP_CONFIRMATION_MESSAGE = (
    "A sweep scores the locked holdout itself, once, for its best trial. Send it without confirmation."
)
SWEEP_COSTS_TWICE_MESSAGE = "Name the costs in cost_scenarios or at the top of the request, not both."
SWEEP_SCENARIOS_COUNT_MESSAGE = (
    f"cost_scenarios must be a list of 1 to {MAX_COST_SCENARIOS} scenarios, each {{fee_bps, slippage_bps}}."
)
SWEEP_SCENARIOS_REPEAT_MESSAGE = "Each cost scenario must differ from the others."
SELECTION_METRIC_MESSAGE = (
    "Name the selection metric before the run: one of the receipt's metrics " + ", ".join(SELECTION_METRICS) + "."
)

# Bayesian search, an optional research.sweep field (``optimizer_refusal``, ``application.bayesian_sweep``).
SWEEP_KIND = "research.sweep"
OPTIMIZER_MODEL = "gp_ucb_v1"
CODE_INVALID_OPTIMIZER = "invalid_optimizer"
OPTIMIZER_SWEEP_ONLY_MESSAGE = "Bayesian search (optimizer) runs on research.sweep only. Remove optimizer to run this."
OPTIMIZER_SHAPE_MESSAGE = "optimizer must be an object with exactly two fields: model and budget."
OPTIMIZER_MODEL_MESSAGE = f"The only optimizer model is {OPTIMIZER_MODEL}."
OPTIMIZER_BUDGET_MESSAGE = f"The optimizer budget must be a whole number of variants from 1 to {MAX_SWEEP_TRIALS}."
# A full sweep scores the locked holdout itself (``SWEEP_CONFIRMATION_MESSAGE``); a search never scores one.
SEARCH_CONFIRMATION_MESSAGE = (
    "Bayesian search never scores a holdout, so it takes no confirmation. Send it without confirmation."
)

HOLDOUT_SCORED = "scored"
HOLDOUT_REFUSED = "refused"
HOLDOUT_NO_LOCK = "no_lock"
HOLDOUT_NOT_SCORED = "not_scored"

# A trial's words, by its code. Fixed text only: never the service's message,
# which can name a file path, nor an exception's.
_TRIAL_MESSAGES: dict[str, str] = {
    "missing_pack": "The strategy's pack file was not found.",
    "invalid_pack": "This variant of the strategy did not pass validation.",
    "legacy_pack_not_runnable": "Legacy packs cannot run in research.",
    "pack_has_no_market": "The strategy has no market for this venue and pair.",
    "pack_has_several_markets": "The strategy trades on several markets; name one.",
    "not_found": "The strategy revision was not found.",
    "unknown_venue": "This venue is not a research venue.",
    "unsupported_timeframe": "This timeframe is not supported.",
    "invalid_dataset": "The dataset could not be found or read.",
    "no_dataset_and_no_fetch": "The sweep names no dataset.",
    "empty_dataset": "No candles fall inside this window.",
    "gapped_data": "The data for this window has gaps.",
    "invalid_holdout": "The holdout bounds must be two whole numbers, the start on or before the end.",
    "holdout_overlap": "This window overlaps the holdout, which no trial may score.",
    "holdout_lock_changed": "The holdout for this market is locked to other dates. Leave it blank or send the locked one.",
    "holdout_locks_unreadable": "Krellbot cannot read the holdout lock file, so it refuses research runs until it is restored.",
    "holdout_lock_not_saved": "Krellbot could not save the holdout lock or reveal for this run, so it kept no result for it.",
    "holdout_not_locked": "No holdout is locked for this strategy on this market.",
    "confirmation_outside_holdout": "This run's window does not reach the locked holdout.",
    "future_data": "The strategy read a bar after the one it decided on.",
    "invalid_nodes": "The strategy's nodes are not a list.",
    "numeric_out_of_range": "The backtest left the supported numeric range.",
    "invalid_starting_cash": "Starting cash must be a number greater than zero.",
    CODE_DATASET_CHANGED: "The dataset changed while the sweep ran, so this result was not kept.",
    CODE_TRIAL_FAILED: "This run failed.",
    CODE_TRIAL_CANCELLED: "The sweep was cancelled before this trial's result was kept.",
    CODE_SWEEP_TIME_LIMIT: "The sweep reached its time limit before this trial ran.",
    CODE_BEST_TRIAL_SCORED_HOLDOUT: "The best trial already scored bars of the locked holdout.",
}
_TRIAL_REFUSED_MESSAGE = "This trial was refused."
NOT_REACHED_CANCELLED_MESSAGE = "The sweep was cancelled before this trial ran."

# The sweep job's own words, by the code it failed with.
_SWEEP_MESSAGES: dict[str, str] = {
    CODE_SWEEP_TIME_LIMIT: (
        f"The sweep stopped at its time limit of {SWEEP_WALL_TIME_LIMIT_WORDS}. The trials it ran are on record; "
        "no best trial was chosen and the holdout was not scored."
    ),
    CODE_SWEEP_NOT_SAVED: "Krellbot could not save this sweep's trials, so the sweep did not finish.",
    "missing_pack": "The strategy's pack file was not found, so no trial ran.",
    "invalid_pack": "The strategy's pack or its declared parameters did not pass validation, so no trial ran.",
    "legacy_pack_not_runnable": "Legacy packs cannot run in research, so no trial ran.",
    "not_found": "The strategy revision was not found, so no trial ran.",
    "revision_changed": (
        "The saved revision's file has changed since it was saved, so no trial ran. Move <revision SHA-256>.json out "
        "of the drafts folder in the Krellbot home (keep it if you want to look at it), then save it again as a new "
        "draft and run that."
    ),
    "pack_has_no_market": "The strategy has no market for this venue and pair, so no trial ran.",
    "pack_has_several_markets": "The strategy trades on several markets; name one. No trial ran.",
    "invalid_dataset": "The dataset could not be found or read, so no trial ran.",
    "no_dataset_and_no_fetch": "The sweep names no dataset, so no trial ran.",
    "invalid_starting_cash": "Starting cash must be a number greater than zero. No trial ran.",
}
_SWEEP_FAILED_MESSAGE = "The sweep failed before any trial ran."


def trial_message(code: str | None) -> str:
    """The fixed words for a trial (or the holdout run) that did not succeed, by its ``code``."""

    return _TRIAL_MESSAGES.get(code or "", _TRIAL_REFUSED_MESSAGE)


def sweep_message(code: str | None) -> str:
    """The fixed words for a sweep job that failed with ``code``."""

    return _SWEEP_MESSAGES.get(code or "", _SWEEP_FAILED_MESSAGE)


def _refusal(message: str, code: str = CODE_INVALID_SWEEP) -> dict:
    return {"code": code, "message": message}


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and value != ""


def _is_bps(value: Any) -> bool:
    return type(value) is int and 0 <= value <= MAX_SCENARIO_BPS


def _bps_message(name: str) -> str:
    return f"{name} must be a whole number of basis points from 0 to {MAX_SCENARIO_BPS}."


def _scenario_refusal(number: int, scenario: Any) -> dict | None:
    if not isinstance(scenario, dict) or set(scenario) != {"fee_bps", "slippage_bps"}:
        return _refusal(f"Cost scenario {number} must be an object with fee_bps and slippage_bps only.")
    for key in ("fee_bps", "slippage_bps"):
        if not _is_bps(scenario[key]):
            return _refusal(f"Cost scenario {number} {_bps_message(key)}")
    return None


def optimizer_refusal(payload: Any) -> dict | None:
    """Why ``payload``'s ``optimizer`` cannot run, as ``{"code", "message"}``; ``None`` when it sends none.

    Bayesian search (``application.bayesian_sweep``) is a ``research.sweep``
    option only. Any other kind that carries the key, a value that is not
    an object of exactly ``model`` and ``budget`` (``null`` included), an
    unknown model and a budget that is not a whole number from 1 to
    ``MAX_SWEEP_TRIALS`` are refused ``invalid_optimizer`` before any job
    exists, so a request is never run without the search it asked for.
    """

    if not isinstance(payload, dict) or "optimizer" not in payload:
        return None
    optimizer = payload["optimizer"]
    if payload.get("kind") != SWEEP_KIND:
        return _refusal(OPTIMIZER_SWEEP_ONLY_MESSAGE, CODE_INVALID_OPTIMIZER)
    if not isinstance(optimizer, dict) or set(optimizer) != {"model", "budget"}:
        return _refusal(OPTIMIZER_SHAPE_MESSAGE, CODE_INVALID_OPTIMIZER)
    if optimizer["model"] != OPTIMIZER_MODEL:
        return _refusal(OPTIMIZER_MODEL_MESSAGE, CODE_INVALID_OPTIMIZER)
    budget = optimizer["budget"]
    if type(budget) is not int or not 1 <= budget <= MAX_SWEEP_TRIALS:
        return _refusal(OPTIMIZER_BUDGET_MESSAGE, CODE_INVALID_OPTIMIZER)
    return None


def sweep_request_refusal(payload: Any) -> dict | None:
    """Why ``payload`` is not a sweep that can run, as ``{"code", "message"}``, or ``None``.

    The API calls this before a job exists and answers 400 with it; the
    runner calls it again. The message is fixed text with at most a scenario
    number and a field name in it, never a value from the request. The
    grid's size needs the pack: see ``sweep_size_refusal``.
    """

    if not isinstance(payload, dict):
        return _refusal(SWEEP_STRATEGY_MESSAGE)
    refusal = optimizer_refusal(payload)
    if refusal is not None:
        return refusal
    if payload.get("pin_id") is not None:
        return _refusal(SWEEP_PIN_MESSAGE)
    if payload.get("confirmation") is True:
        # A well-formed optimizer is a Bayesian search here (``optimizer_refusal`` passed it).
        return _refusal(SEARCH_CONFIRMATION_MESSAGE if "optimizer" in payload else SWEEP_CONFIRMATION_MESSAGE)
    if sum(_is_text(payload.get(key)) for key in ("pack_path", "revision_id")) != 1:
        return _refusal(SWEEP_STRATEGY_MESSAGE)
    metric = payload.get("selection_metric")
    if not isinstance(metric, str) or metric not in SELECTION_METRICS:
        return _refusal(SELECTION_METRIC_MESSAGE, CODE_INVALID_SELECTION_METRIC)
    scenarios = payload.get("cost_scenarios")
    if scenarios is None:
        for key in ("fee_bps", "slippage_bps"):
            if payload.get(key) is not None and not _is_bps(payload[key]):
                return _refusal(_bps_message(key))
        return None
    if payload.get("fee_bps") is not None or payload.get("slippage_bps") is not None:
        return _refusal(SWEEP_COSTS_TWICE_MESSAGE)
    if not isinstance(scenarios, list) or not 1 <= len(scenarios) <= MAX_COST_SCENARIOS:
        return _refusal(SWEEP_SCENARIOS_COUNT_MESSAGE)
    seen: set[tuple[int, int]] = set()
    for number, scenario in enumerate(scenarios, start=1):
        refusal = _scenario_refusal(number, scenario)
        if refusal is not None:
            return refusal
        pair = (scenario["fee_bps"], scenario["slippage_bps"])
        if pair in seen:
            return _refusal(SWEEP_SCENARIOS_REPEAT_MESSAGE)
        seen.add(pair)
    return None


def cost_scenarios(payload: dict) -> list[dict]:
    """The sweep's cost scenarios, ``{index, fee_bps, slippage_bps}`` each, in the request's order.

    Without ``cost_scenarios`` there is one: the request's own costs, each
    ``None`` when it sends none (the engine's default, which each trial's run
    record then names).
    """

    listed = payload.get("cost_scenarios")
    if not isinstance(listed, list):
        fee, slippage = payload.get("fee_bps"), payload.get("slippage_bps")
        return [
            {
                "index": 0,
                "fee_bps": fee if type(fee) is int else None,
                "slippage_bps": slippage if type(slippage) is int else None,
            }
        ]
    return [
        {"index": index, "fee_bps": scenario["fee_bps"], "slippage_bps": scenario["slippage_bps"]}
        for index, scenario in enumerate(listed)
    ]


def declared_grid_size(pack: Any) -> int | None:
    """How many variants ``pack``'s declared parameters make; ``None`` when the declaration is malformed.

    A pack without ``parameters`` is one variant, itself. A malformed
    declaration is lint's to refuse, by its own words, when the sweep runs.
    """

    if not isinstance(pack, dict):
        return None
    declared = pack.get(pack_parameters.PARAMETERS_KEY)
    if declared is None:
        return 1
    if not isinstance(declared, list):
        return None
    size = 1
    for entry in declared:
        values = entry.get("values") if isinstance(entry, dict) else None
        if not isinstance(values, list):
            return None
        size *= len(values)
    return size


def sweep_size_refusal(pack: Any, payload: dict) -> dict | None:
    """``sweep_too_large`` when the grid times the cost scenarios passes ``MAX_SWEEP_TRIALS``; else ``None``.

    A Bayesian search counts the variants it can run, the smaller of the grid
    and its budget, and is refused a grid lint would refuse (over
    ``MAX_VARIANTS``) whatever its budget.
    """

    grid = declared_grid_size(pack)
    if grid is None:
        return None
    scenarios = len(cost_scenarios(payload))
    optimizer = payload.get("optimizer")
    if isinstance(optimizer, dict):
        if grid > pack_parameters.MAX_VARIANTS:
            # Lint refuses such a pack when the job runs; a full sweep's size check refuses it here.
            return _refusal(
                f"This pack declares {grid} parameter combinations; at most {pack_parameters.MAX_VARIANTS} are "
                "allowed, with or without Bayesian search. Declare fewer values.",
                CODE_SWEEP_TOO_LARGE,
            )
        # Bayesian search runs at most its budget of variants, each at every scenario.
        variants = min(grid, optimizer["budget"])
        total = variants * scenarios
        if total <= MAX_SWEEP_TRIALS:
            return None
        return _refusal(
            f"This Bayesian search could run {total} trials ({variants} variants times {scenarios} cost "
            f"scenarios); at most {MAX_SWEEP_TRIALS} are allowed. Choose a smaller variant budget or list fewer "
            "cost scenarios.",
            CODE_SWEEP_TOO_LARGE,
        )
    total = grid * scenarios
    if total <= MAX_SWEEP_TRIALS:
        return None
    return _refusal(
        f"This sweep would run {total} trials ({grid} parameter combinations times {scenarios} cost "
        f"scenarios); at most {MAX_SWEEP_TRIALS} are allowed. Declare fewer values or list fewer cost scenarios.",
        CODE_SWEEP_TOO_LARGE,
    )


# ---------------------------------------------------------------------------
# Trials
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SweepTrial:
    """One trial: a variant of the declared grid at one cost scenario.

    ``pack`` is the variant itself (the pack with each declared number set to
    this trial's value, ``parameters`` kept), ``pack_sha256`` its receipt
    identity, and ``grid_position`` the index of each value in its declared,
    ascending list. ``config_sha256`` is the sha256 of the canonical JSON of
    the variant's identity, values and costs: the ledger's record of what the
    trial was.
    """

    trial_id: str
    index: int
    parameters: dict[str, Any]
    grid_position: tuple[int, ...]
    cost_scenario: int
    fee_bps: int | None
    slippage_bps: int | None
    pack: dict = field(repr=False)
    pack_sha256: str = ""
    config_sha256: str = ""


def _canonical_sha256(value: dict) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def trial_id_for(index: int) -> str:
    return f"t{index + 1:02d}"


def plan_trials(pack: dict, payload: dict) -> list[SweepTrial]:
    """Every trial of the sweep, in run order.

    ``pack`` must be a pack ``lint.check`` passed in full (its declared grid
    included); ``parameters.variants`` refuses anything else.
    """

    declared = pack.get(pack_parameters.PARAMETERS_KEY) or []
    scenarios = cost_scenarios(payload)
    positions = itertools.product(*(range(len(entry["values"])) for entry in declared))
    trials: list[SweepTrial] = []
    for (assignment, variant), position in zip(pack_parameters.variants(pack), positions, strict=True):
        identity = pack_sha256(strip_editor(variant))
        for scenario in scenarios:
            index = len(trials)
            config = {
                "pack_sha256": identity,
                "parameters": assignment,
                "fee_bps": scenario["fee_bps"],
                "slippage_bps": scenario["slippage_bps"],
            }
            trials.append(
                SweepTrial(
                    trial_id=trial_id_for(index),
                    index=index,
                    parameters=dict(assignment),
                    grid_position=tuple(position),
                    cost_scenario=scenario["index"],
                    fee_bps=scenario["fee_bps"],
                    slippage_bps=scenario["slippage_bps"],
                    pack=variant,
                    pack_sha256=identity,
                    config_sha256=_canonical_sha256(config),
                )
            )
    return trials


@dataclass(frozen=True)
class TrialOutcome:
    """What one trial's run left: its state, its code when it did not succeed, its record and metrics."""

    state: str
    code: str | None = None
    run: dict | None = None
    metrics: dict | None = None
    coverage: dict | None = None


def _trial_entry(trial: SweepTrial) -> dict:
    """A trial as ``results.json`` lists it before it runs."""

    return {
        "trial_id": trial.trial_id,
        "index": trial.index,
        "parameters": dict(trial.parameters),
        "grid_position": list(trial.grid_position),
        "cost_scenario": trial.cost_scenario,
        "fee_bps": trial.fee_bps,
        "slippage_bps": trial.slippage_bps,
        "pack_sha256": trial.pack_sha256,
        "config_sha256": trial.config_sha256,
        "state": TRIAL_NOT_RUN,
        "code": None,
        "message": None,
        "run_id": None,
        "run": None,
        "metrics": None,
    }


def _recorded_entry(trial: SweepTrial, outcome: TrialOutcome, *, message: str | None = None) -> dict:
    entry = _trial_entry(trial)
    succeeded = outcome.state == TRIAL_SUCCEEDED and isinstance(outcome.metrics, dict)
    state = TRIAL_SUCCEEDED if succeeded else (outcome.state if outcome.state != TRIAL_SUCCEEDED else TRIAL_FAILED)
    code = None if succeeded else (outcome.code if _is_text(outcome.code) else CODE_TRIAL_FAILED)
    run = outcome.run if isinstance(outcome.run, dict) else None
    run_id = run.get("run_id") if run is not None else None
    entry.update(
        {
            "state": state,
            "code": code,
            "message": None if succeeded else (message or trial_message(code)),
            "run_id": run_id if isinstance(run_id, str) else None,
            "run": run,
            "metrics": outcome.metrics if succeeded else None,
        }
    )
    return entry


def new_results_document(job_id: str, pack: dict, payload: dict, trials: list[SweepTrial]) -> dict:
    """``results.json`` before any trial has run: every trial ``not_run``."""

    declared = pack.get(pack_parameters.PARAMETERS_KEY) or []
    metric = payload["selection_metric"]
    return {
        "schema_version": SWEEP_SCHEMA_VERSION,
        "job_id": job_id,
        "basis": SWEEP_BASIS,
        "labels": list(SWEEP_LABELS),
        "selection": {
            "metric": metric,
            "direction": SELECTION_METRICS[metric],
            "cost_scenario": SELECTION_COST_SCENARIO,
            "rule": SELECTION_RULE,
        },
        "parameters": [
            {"path": entry["path"], "type": entry["type"], "values": list(entry["values"])} for entry in declared
        ],
        "cost_scenarios": cost_scenarios(payload),
        "trial_count": len(trials),
        "complete": False,
        "trials": {trial.trial_id: _trial_entry(trial) for trial in trials},
        "best": None,
        "neighbours": [],
        "best_by_cost_scenario": [],
        "holdout": None,
        "coverage": None,
    }


def new_ledger_document(job_id: str) -> dict:
    """``ledger.json`` before any trial has ended: no records."""

    return {"schema_version": SWEEP_SCHEMA_VERSION, "job_id": job_id, "records": []}


@dataclass
class SweepRun:
    """The sweep's two documents as the run left them, and why it stopped early, if it did."""

    ledger: dict
    results: dict
    stopped: str | None = None


def run_sweep(
    trials: list[SweepTrial],
    *,
    ledger: dict,
    results: dict,
    run_trial: Callable[[SweepTrial], TrialOutcome],
    not_reached: Callable[[SweepTrial], dict | None],
    stop_requested: Callable[[], bool] | None = None,
    deadline_passed: Callable[[], bool] | None = None,
    report: Callable[[int, int], Any] | None = None,
    on_trial: Callable[[SweepRun], Any] | None = None,
) -> SweepRun:
    """Run ``trials`` in order, one at a time, and record every one.

    ``run_trial`` runs one trial and returns its ``TrialOutcome``; one that
    raises is recorded ``failed`` with ``CODE_TRIAL_FAILED``. Before each
    trial ``stop_requested`` (a cancel) and then ``deadline_passed`` (the
    wall-time limit) are checked; once either is true no further trial
    starts. A trial ``run_trial`` reports ``cancelled`` (the cancel came
    while it ran) stops the sweep there too. Every trial not reached is then
    recorded ``cancelled``, with ``not_reached(trial)`` as its run record,
    with code ``cancelled`` or ``sweep_time_limit``. ``report(done, total)``
    is called before the first trial and after each trial but the last.
    ``on_trial(sweep)`` is called after each trial is recorded, and once
    more after the trials not reached are. Each trial's ledger record is
    added through ``research.experiments.record_trial``.
    """

    sweep = SweepRun(ledger=ledger, results=results)
    total = len(trials)
    experiment_id = str(results.get("job_id") or "")
    if report is not None:
        report(0, total)
    reached = 0
    for trial in trials:
        if stop_requested is not None and stop_requested():
            sweep.stopped = CODE_TRIAL_CANCELLED
            break
        if deadline_passed is not None and deadline_passed():
            sweep.stopped = CODE_SWEEP_TIME_LIMIT
            break
        try:
            outcome = run_trial(trial)
        except Exception:  # noqa: BLE001 — recorded with a closed code, never its text
            outcome = TrialOutcome(state=TRIAL_FAILED, code=CODE_TRIAL_FAILED)
        entry = _recorded_entry(trial, outcome)
        record_trial(
            ledger["records"],
            experiment_id=experiment_id,
            trial_id=trial.trial_id,
            state=entry["state"],
            config_sha256=trial.config_sha256,
        )
        results["trials"][trial.trial_id] = entry
        if results.get("coverage") is None and isinstance(outcome.coverage, dict):
            results["coverage"] = outcome.coverage
        reached += 1
        if on_trial is not None:
            on_trial(sweep)
        if entry["state"] == TRIAL_CANCELLED:
            sweep.stopped = CODE_TRIAL_CANCELLED
            break
        if report is not None and reached < total:
            report(reached, total)
    if sweep.stopped is not None:
        code = sweep.stopped
        message = NOT_REACHED_CANCELLED_MESSAGE if code == CODE_TRIAL_CANCELLED else trial_message(code)
        for trial in trials[reached:]:
            outcome = TrialOutcome(state=TRIAL_CANCELLED, code=code, run=not_reached(trial))
            record_trial(
                ledger["records"],
                experiment_id=experiment_id,
                trial_id=trial.trial_id,
                state=TRIAL_CANCELLED,
                config_sha256=trial.config_sha256,
            )
            results["trials"][trial.trial_id] = _recorded_entry(trial, outcome, message=message)
        if on_trial is not None and reached < total:
            on_trial(sweep)
    else:
        results["complete"] = True
    return sweep


# ---------------------------------------------------------------------------
# Selection, neighbours and the best per cost scenario
# ---------------------------------------------------------------------------


def ordered_trials(results: dict) -> list[dict]:
    """``results.json``'s trials, in run order."""

    trials = results.get("trials") if isinstance(results, dict) else None
    if not isinstance(trials, dict):
        return []
    entries = [entry for entry in trials.values() if isinstance(entry, dict) and type(entry.get("index")) is int]
    return sorted(entries, key=lambda entry: entry["index"])


def metric_value(entry: dict, metric: str) -> float | int | None:
    """A succeeded trial's value of ``metric``; ``None`` when it has none to rank."""

    if entry.get("state") != TRIAL_SUCCEEDED:
        return None
    metrics = entry.get("metrics")
    value = metrics.get(metric) if isinstance(metrics, dict) else None
    if type(value) not in (int, float) or not math.isfinite(value):
        return None
    return value


def best_trial(entries: list[dict], metric: str, scenario: int) -> dict | None:
    """The best of ``entries`` at cost scenario ``scenario`` by ``metric`` (see the module docstring)."""

    direction = SELECTION_METRICS[metric]
    best: dict | None = None
    best_value: float | int | None = None
    for entry in entries:
        if entry.get("cost_scenario") != scenario:
            continue
        value = metric_value(entry, metric)
        if value is None:
            continue
        better = best_value is None or (value > best_value if direction == SELECTION_HIGHER else value < best_value)
        if better:
            best, best_value = entry, value
    return best


def _reference(entry: dict, metric: str) -> dict:
    """A trial as the selection views name it."""

    return {
        "trial_id": entry["trial_id"],
        "parameters": dict(entry.get("parameters") or {}),
        "cost_scenario": entry.get("cost_scenario"),
        "state": entry.get("state"),
        "code": entry.get("code"),
        "metric_value": metric_value(entry, metric),
        "run_id": entry.get("run_id"),
    }


def neighbour_view(entries: list[dict], declared: list[dict], best: dict, metric: str) -> list[dict]:
    """For each declared parameter, the trials one declared step below and above the best.

    A neighbour has every other parameter at the best trial's value and the
    best trial's cost scenario; the step is to the value next to the best's
    in the declared, ascending list. ``None`` where the best value is the
    first or last one listed.
    """

    by_place = {(tuple(entry.get("grid_position") or ()), entry.get("cost_scenario")): entry for entry in entries}
    position = list(best.get("grid_position") or ())
    out: list[dict] = []
    for axis, entry in enumerate(declared):
        values = entry["values"]
        at = position[axis]

        def step(to: int, axis: int = axis, values: list = values) -> dict | None:
            if not 0 <= to < len(values):
                return None
            place = list(position)
            place[axis] = to
            neighbour = by_place.get((tuple(place), best.get("cost_scenario")))
            if neighbour is None:
                return None
            return {**_reference(neighbour, metric), "value": values[to]}

        out.append({"path": entry["path"], "best_value": values[at], "lower": step(at - 1), "higher": step(at + 1)})
    return out


def best_by_cost_scenario(entries: list[dict], scenarios: list[dict], metric: str) -> list[dict]:
    """The best trial under each cost scenario, chosen as the sweep's best is; ``None`` where none ranks."""

    out: list[dict] = []
    for scenario in scenarios:
        best = best_trial(entries, metric, scenario["index"])
        out.append({**scenario, "best": None if best is None else _reference(best, metric)})
    return out


def select(results: dict) -> dict | None:
    """Choose the best trial of a sweep that ran every trial; fill its views; return its entry.

    Writes ``best``, ``neighbours`` and ``best_by_cost_scenario`` into
    ``results``. A sweep that did not run every trial chooses nothing.
    """

    if results.get("complete") is not True:
        return None
    metric = results["selection"]["metric"]
    entries = ordered_trials(results)
    best = best_trial(entries, metric, SELECTION_COST_SCENARIO)
    results["best_by_cost_scenario"] = best_by_cost_scenario(entries, results["cost_scenarios"], metric)
    if best is None:
        results["best"] = None
        results["neighbours"] = []
        return None
    results["best"] = _reference(best, metric)
    results["neighbours"] = neighbour_view(entries, results["parameters"], best, metric)
    return best


def holdout_entry(
    status: str,
    *,
    code: str | None = None,
    message: str | None = None,
    trial_id: str | None = None,
    window: dict | None = None,
    run: dict | None = None,
    metrics: dict | None = None,
    reveal: dict | None = None,
) -> dict:
    """``results.json``'s ``holdout``: whether the best trial's holdout was scored, and how."""

    return {
        "status": status,
        "code": code,
        "message": message if message is not None else (None if code is None else trial_message(code)),
        "trial_id": trial_id,
        "window": window,
        "run_id": run.get("run_id") if isinstance(run, dict) else None,
        "run": run,
        "metrics": metrics,
        "reveal": reveal,
    }


def no_lock_message(market: str) -> str:
    return (
        f"No holdout is locked for {market}, so no holdout was scored and no reveal was recorded. "
        "Every trial here is in-sample."
    )


def best_scored_holdout_message(market: str) -> str:
    return (
        f"The holdout locked for {market} covers bars the best trial already scored: it was locked while this "
        "sweep ran. The holdout was not scored and no reveal was recorded, and the best trial is not in-sample "
        "for that lock."
    )


def trial_scored_holdout_message(market: str) -> str:
    return (
        f"The holdout locked for {market} covers bars a trial of this sweep already scored: it was locked while "
        "the sweep ran. The holdout was not scored and no reveal was recorded, and the selection is not in-sample "
        "for that lock."
    )


def unknown_scored_bars_message(market: str) -> str:
    return (
        "Krellbot cannot tell which bars every trial of this sweep scored (a trial failed, or the dataset changed "
        f"while the sweep ran), so it cannot show they missed the holdout locked for {market}. The holdout was not "
        "scored and no reveal was recorded."
    )


# Why a cancelled sweep holds a scored holdout: the cancel came after the reveal was recorded.
CANCELLED_AFTER_HOLDOUT_NOTE = (
    "The cancel arrived after the holdout was scored and its reveal recorded, so it stopped nothing: "
    "every trial and the holdout result are on record."
)


def not_scored_message(code: str) -> str:
    if code == CODE_NO_BEST_TRIAL:
        return (
            "No trial at the first cost scenario has a value for the selection metric, so the holdout was not scored."
        )
    if code == CODE_SWEEP_TIME_LIMIT:
        return "The sweep stopped at its time limit before every trial ran, so the holdout was not scored."
    return "The sweep was cancelled before its holdout was scored."


def run_records(results: Any) -> list[dict]:
    """The run records a sweep's ``results.json`` holds: every trial's, then the holdout run's."""

    records = [entry["run"] for entry in ordered_trials(results) if isinstance(entry.get("run"), dict)]
    holdout = results.get("holdout") if isinstance(results, dict) else None
    if isinstance(holdout, dict) and isinstance(holdout.get("run"), dict):
        records.append(holdout["run"])
    return records


def _labelled(entry: dict) -> dict:
    """``entry`` with its run's development or confirmation label (``research.run_label``), derived on read."""

    run = entry.get("run")
    label = run_label(run, error_code=entry.get("code")) if isinstance(run, dict) else None
    return {**entry, "label": label}


def sweep_view(ledger: dict, results: dict, *, state: str | None = None) -> dict:
    """What ``GET /api/v1/jobs/{id}/sweep`` serves from a sweep's two files.

    Every trial in run order, each with its label; the total trial count
    beside the best trial; the neighbour view; the best parameters under
    each cost scenario; the holdout, labelled; and the ledger's records.
    Labels are derived here on every read and never written. ``note`` is
    plain words for a job ``state`` its record would otherwise contradict: a
    sweep whose job reads cancelled though its holdout was scored, because
    the cancel came after the reveal (``CANCELLED_AFTER_HOLDOUT_NOTE``);
    ``None`` otherwise.
    """

    holdout = results.get("holdout")
    records = ledger.get("records")
    scored = isinstance(holdout, dict) and holdout.get("status") == HOLDOUT_SCORED
    note = CANCELLED_AFTER_HOLDOUT_NOTE if state == TRIAL_CANCELLED and scored else None
    return {
        **({"optimizer": results["optimizer"]} if "optimizer" in results else {}),
        "basis": results.get("basis"),
        "labels": results.get("labels"),
        "selection": results.get("selection"),
        "parameters": results.get("parameters"),
        "cost_scenarios": results.get("cost_scenarios"),
        "complete": results.get("complete") is True,
        "trial_count": results.get("trial_count"),
        "best": results.get("best"),
        "neighbours": results.get("neighbours"),
        "best_by_cost_scenario": results.get("best_by_cost_scenario"),
        "holdout": _labelled(holdout) if isinstance(holdout, dict) else None,
        "coverage": results.get("coverage"),
        "trials": [_labelled(entry) for entry in ordered_trials(results)],
        "ledger": records if isinstance(records, list) else [],
        "note": note,
    }


__all__ = [
    "CANCELLED_AFTER_HOLDOUT_NOTE",
    "CODE_BEST_TRIAL_SCORED_HOLDOUT",
    "CODE_DATASET_CHANGED",
    "CODE_INVALID_OPTIMIZER",
    "CODE_INVALID_SELECTION_METRIC",
    "CODE_INVALID_SWEEP",
    "CODE_NO_BEST_TRIAL",
    "CODE_SWEEP_NOT_SAVED",
    "CODE_SWEEP_TIME_LIMIT",
    "CODE_SWEEP_TOO_LARGE",
    "CODE_TRIAL_CANCELLED",
    "CODE_TRIAL_FAILED",
    "HOLDOUT_NOT_SCORED",
    "HOLDOUT_NO_LOCK",
    "HOLDOUT_REFUSED",
    "HOLDOUT_SCORED",
    "LEDGER_FILENAME",
    "MAX_COST_SCENARIOS",
    "MAX_SWEEP_TRIALS",
    "RECEIPT_METRIC_KEYS",
    "RESULTS_FILENAME",
    "SELECTION_METRICS",
    "SWEEP_PROGRESS_UNIT",
    "SWEEP_WALL_TIME_LIMIT_S",
    "SweepRun",
    "SweepTrial",
    "TrialOutcome",
    "best_scored_holdout_message",
    "best_trial",
    "cost_scenarios",
    "declared_grid_size",
    "holdout_entry",
    "new_ledger_document",
    "new_results_document",
    "optimizer_refusal",
    "plan_trials",
    "run_records",
    "run_sweep",
    "select",
    "sweep_message",
    "sweep_request_refusal",
    "sweep_size_refusal",
    "sweep_view",
    "trial_message",
    "trial_scored_holdout_message",
    "unknown_scored_bars_message",
]
