"""Bayesian search over a sweep's declared grid, on development data only (X-08, ADR 0712).

A ``research.sweep`` request may add ``"optimizer": {"model": "gp_ucb_v1",
"budget": B}`` (checked by ``research_sweep.optimizer_refusal``). The sweep
then runs at most ``B`` variants of the pack's declared grid instead of all of
them, each at every cost scenario, choosing one variant at a time:

  * The model is a Gaussian process on the variants' declared positions (the
    index of each value in its declared, ascending list). The covariance of
    two variants is ``CORRELATION`` to the power of their Manhattan distance
    in declared steps; the observation noise variance is ``NOISE``.
  * Only the first cost scenario's trial of a proposed variant informs the
    model, and only when it succeeded with a finite value of the selection
    metric (``research_sweep.metric_value``). Before each proposal those
    values are rescaled to [-1, 1] with the preferred direction positive
    (all equal: every one 0).
  * The next variant is the one not yet proposed with the largest upper
    bound: posterior mean plus ``EXPLORATION`` posterior standard deviations,
    the mean and the deviation each rounded to ``SCALE`` first. A tie goes to
    the earliest variant in declared order (the first parameter varies
    slowest). A proposed variant is never proposed again, whether its trials
    succeeded, failed or had no value.
  * Each proposal is recorded in ``results["optimizer"]["proposals"]`` (its
    first trial, how many scores informed it, the mean, the deviation and the
    upper bound) and saved, with its trials listed ``not_run``, before any of
    them runs. Its trials then run in cost-scenario order through
    ``research_sweep.run_sweep``, so a trial is scored, refused, cancelled and
    recorded exactly as in a full sweep, with the same cancel and wall-time
    checks before each trial. Trial ids are ``t01``, ``t02``, … in run order.
  * The cancel and wall-time checks also run before each proposal is
    recorded, so a stop between proposals proposes nothing more. A stop seen
    during a proposal's trials records the rest of them cancelled, as a full
    sweep records the trials it did not reach.

Every number is a ``Decimal`` in one fixed context (``_context``): no float
arithmetic, and nothing read from the caller's or the process's default
context. Candidates and scores are put in declared order before any
arithmetic, so neither dict nor set order, nor the order the scores arrived
in, changes a proposal. A metric value enters as ``Decimal(str(value))``.

The search never scores the locked holdout and records no reveal: the job
layer never calls its holdout scorer. When the search ends, however it ends,
the job layer reads the lock for its market once more and its entry says what
is then true. No lock: ``no_lock_holdout``, the full sweep's ``no_lock``
status and code in a search's words, also when declared bounds were never
locked because no trial succeeded. A lock file that cannot be read: refused
(``holdout_locks_unreadable``). Once a trial has succeeded, a lock set while
the search ran over bars a trial already scored, or a lock while some trial's
bars are unknown, gives the full sweep's refusal in its words
(``best_trial_scored_holdout``). Any other lock: ``development_holdout``. Its
best trial is the best of the variants it proposed, chosen from the same
development results that steered it, so it is a development figure only.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Context, Decimal, localcontext
from typing import Any

from krellbot.application.research_sweep import (
    CODE_HOLDOUT_NOT_LOCKED,
    CODE_SWEEP_TIME_LIMIT,
    CODE_TRIAL_CANCELLED,
    HOLDOUT_NO_LOCK,
    HOLDOUT_NOT_SCORED,
    OPTIMIZER_MODEL,
    SELECTION_COST_SCENARIO,
    SELECTION_HIGHER,
    SweepRun,
    SweepTrial,
    TrialOutcome,
    _trial_entry,
    holdout_entry,
    metric_value,
    run_sweep,
    trial_id_for,
)
from krellbot.domain.replay_arithmetic import replay_context

# Significant digits of every operation in the search.
PRECISION = 36
# The scale a proposal's mean and deviation are rounded to, recorded at and compared at.
SCALE = Decimal("1E-12")
# Covariance of two variants one declared step apart.
CORRELATION = Decimal("0.5")
# Observation noise variance, which also keeps every factorization positive definite.
NOISE = Decimal("0.01")
# How many posterior standard deviations the upper bound adds to the mean.
EXPLORATION = Decimal("1.5")

CODE_DEVELOPMENT_ONLY = "optimizer_development_only"
# A lock exists for the search's market and, when the search ended, covered no bars a succeeded trial scored.
DEVELOPMENT_ONLY_MESSAGE = (
    "A holdout is locked for this strategy on this market. Bayesian search chose its variants from "
    "development results, so it never scores the holdout and records no reveal. When the search ended, "
    "the lock covered no bars scored by a trial that succeeded."
)
# No lock exists for the search's market when it ended: the full sweep's no-lock words, said of a search,
# which would not score a lock either.
NO_LOCK_MESSAGE = (
    "No holdout is locked for this strategy on this market. Bayesian search never scores a holdout and "
    "records no reveal. Every trial here is in-sample."
)

Position = tuple[int, ...]


def _context() -> Context:
    """The search's own decimal context: every field fixed, none taken from the caller or the process."""

    context = replay_context()
    context.prec = PRECISION
    return context


def _fixed(value: Decimal) -> Decimal:
    """``value`` rounded half-even to ``SCALE``, with no negative zero."""

    rounded = value.quantize(SCALE)
    return rounded.copy_abs() if rounded.is_zero() else rounded


def _kernel(a: Position, b: Position) -> Decimal:
    return CORRELATION ** sum(abs(i - j) for i, j in zip(a, b, strict=True))


def _forward(factor: list[list[Decimal]], rhs: list[Decimal]) -> list[Decimal]:
    """Solve ``factor @ x = rhs`` for the lower-triangular ``factor``."""

    out: list[Decimal] = []
    for i, row in enumerate(factor):
        out.append((rhs[i] - sum((row[j] * out[j] for j in range(i)), Decimal(0))) / row[i])
    return out


@dataclass(frozen=True)
class Proposal:
    """The next variant to run: its declared position and the posterior that chose it."""

    position: Position
    prior_scores: int
    mean: Decimal
    spread: Decimal
    upper_bound: Decimal


def propose(candidates: Sequence[Position], scores: Mapping[Position, Any], *, higher: bool) -> Proposal | None:
    """The variant of ``candidates`` not in ``scores`` with the largest upper bound; ``None`` if none is left.

    ``scores`` maps each variant already proposed to its first cost
    scenario's value of the selection metric (an ``int`` or a finite
    ``float``), or ``None`` when it has none: such a variant informs nothing
    and is never proposed again. ``higher`` is whether higher values are
    better.
    """

    with localcontext(_context()):
        observed = sorted(position for position, value in scores.items() if value is not None)
        values = [Decimal(str(scores[position])) for position in observed]
        if values:
            high, low = max(values), min(values)
            span = high - low
            sign = Decimal(1) if higher else Decimal(-1)
            values = [Decimal(0) if span == 0 else sign * (2 * value - high - low) / span for value in values]
        factor: list[list[Decimal]] = []
        for i, position in enumerate(observed):
            row = _forward(factor, [_kernel(position, earlier) for earlier in observed[:i]])
            variance = Decimal(1) + NOISE - sum((x * x for x in row), Decimal(0))
            factor.append([*row, variance.sqrt()])
        weights = _forward(factor, values)
        best: Proposal | None = None
        for candidate in sorted(candidates):
            if candidate in scores:
                continue
            scaled = _forward(factor, [_kernel(candidate, position) for position in observed])
            mean = _fixed(sum((x * w for x, w in zip(scaled, weights, strict=True)), Decimal(0)))
            variance = Decimal(1) - sum((x * x for x in scaled), Decimal(0))
            spread = _fixed(max(variance, Decimal(0)).sqrt())
            bound = mean + EXPLORATION * spread
            if best is None or bound > best.upper_bound:
                best = Proposal(candidate, len(observed), mean, spread, bound)
        return best


def new_search_record(optimizer: dict, trials: Sequence[SweepTrial]) -> dict:
    """``results["optimizer"]`` before the first proposal: the request's model and budget, and the grid's size."""

    return {
        "model": OPTIMIZER_MODEL,
        "budget": optimizer["budget"],
        "candidates": len({trial.grid_position for trial in trials}),
        "proposals": [],
    }


def development_holdout() -> dict:
    """A Bayesian sweep's holdout entry when a lock exists and covers no bars a succeeded trial scored."""

    return holdout_entry(HOLDOUT_NOT_SCORED, code=CODE_DEVELOPMENT_ONLY, message=DEVELOPMENT_ONLY_MESSAGE)


def no_lock_holdout() -> dict:
    """A Bayesian sweep's holdout entry when no holdout is locked for its market: the full sweep's status and code."""

    return holdout_entry(HOLDOUT_NO_LOCK, code=CODE_HOLDOUT_NOT_LOCKED, message=NO_LOCK_MESSAGE)


def _text(value: Decimal) -> str:
    with localcontext(_context()):
        return format(value, "f")


def search(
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
    """Propose and run up to the budget's variants of ``trials``' grid, one at a time, as ``run_sweep`` runs a grid.

    ``trials`` is the whole planned grid (``research_sweep.plan_trials``);
    ``results`` holds ``new_search_record``'s record under ``optimizer``.
    The arguments are ``run_sweep``'s, and so is the return: the sweep stops
    at a cancel or the wall-time limit seen before a proposal is recorded (no
    proposal is made), or at the first proposal whose trials were cut short,
    with its ``stopped`` code. ``report(done, total)`` counts trials against
    the budgeted total.
    """

    width = len(results["cost_scenarios"])
    variants: dict[Position, list[SweepTrial]] = {}
    for trial in trials:
        variants.setdefault(trial.grid_position, []).append(trial)
    record = results["optimizer"]
    steps = min(record["budget"], len(variants))
    selection = results["selection"]
    higher = selection["direction"] == SELECTION_HIGHER
    scores: dict[Position, Any] = {}
    sweep = SweepRun(ledger=ledger, results=results)
    for step in range(steps):
        proposal = propose(list(variants), scores, higher=higher)
        if proposal is None:
            break
        # A stop seen before a proposal is recorded ends the search there: no variant is proposed that never runs.
        if stop_requested is not None and stop_requested():
            sweep.stopped = CODE_TRIAL_CANCELLED
        elif deadline_passed is not None and deadline_passed():
            sweep.stopped = CODE_SWEEP_TIME_LIMIT
        if sweep.stopped is not None:
            results["complete"] = False
            if report is not None:
                report(step * width, steps * width)
            return sweep
        first = step * width
        ordered = sorted(variants[proposal.position], key=lambda trial: trial.cost_scenario)
        chosen = [
            replace(trial, trial_id=trial_id_for(first + offset), index=first + offset)
            for offset, trial in enumerate(ordered)
        ]
        record["proposals"].append(
            {
                "trial_id": chosen[0].trial_id,
                "prior_scores": proposal.prior_scores,
                "mean": _text(proposal.mean),
                "spread": _text(proposal.spread),
                "upper_bound": _text(proposal.upper_bound),
            }
        )
        results["complete"] = False
        results["trials"].update({trial.trial_id: _trial_entry(trial) for trial in chosen})
        results["trial_count"] = len(results["trials"])
        if on_trial is not None:
            # The proposal and its trials are on record before any of them runs.
            on_trial(sweep)
        sweep = run_sweep(
            chosen,
            ledger=ledger,
            results=results,
            run_trial=run_trial,
            not_reached=not_reached,
            stop_requested=stop_requested,
            deadline_passed=deadline_passed,
            report=None if report is None else (lambda done, _total, first=first: report(first + done, steps * width)),
            on_trial=on_trial,
        )
        if sweep.stopped is not None:
            return sweep
        guide = results["trials"][chosen[SELECTION_COST_SCENARIO].trial_id]
        scores[proposal.position] = metric_value(guide, selection["metric"])
    return sweep


__all__ = [
    "CODE_DEVELOPMENT_ONLY",
    "CORRELATION",
    "DEVELOPMENT_ONLY_MESSAGE",
    "EXPLORATION",
    "NOISE",
    "NO_LOCK_MESSAGE",
    "PRECISION",
    "SCALE",
    "Proposal",
    "development_holdout",
    "new_search_record",
    "no_lock_holdout",
    "propose",
    "search",
]
