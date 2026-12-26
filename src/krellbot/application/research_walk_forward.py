"""Walk-forward evaluation over the sweep's grid (M29.10).

A ``research.walk_forward`` request runs one pack or revision through rolling
in-sample / out-of-sample folds. Each fold runs the M29.9 sweep grid
(``application.research_sweep``: the pack's declared parameters crossed with
its cost scenarios) on the fold's in-sample window, chooses a variant by
M29.9's selection rule, and scores that variant once on the fold's
out-of-sample window. The walk-forward reports each fold's chosen parameters,
its in-sample and out-of-sample metrics and the gap between them, and the
out-of-sample metrics over every fold.

This module owns the fold plan, the request's own checks, the documents and
the arithmetic. The job layer (``krellbot.api.jobs``) runs each fold's
trials and its out-of-sample run through the very paths a sweep trial runs
through, and serves the route.

Folds, in bars. The window is the request's ``from_ms`` and ``to_ms`` (the
whole dataset when it sends none); its bars are the distinct bar timestamps
in it, in time order (``bar_stamps``), so a repeated timestamp is one bar and
two windows can never split it. With ``in_sample_bars`` I and
``out_of_sample_bars`` O, fold k (from 1) has the I bars starting at bar
(k - 1) * O as its in-sample window and the O bars right after them as its
out-of-sample window: it starts at the first bar after its in-sample window
ends, so the two share no bar (``research.holdout.assert_disjoint``, closed
intervals, holds for every fold; ``plan_folds`` checks it). Folds roll: each
starts O bars after the one before, so the out-of-sample windows abut and
never overlap. A window of N bars makes (N - I) // O folds. The last partial
fold is not run: bars after the last full out-of-sample window, fewer than O
of them, are left unused, and the plan says how many and where
(``unused_bars``).

The caps:

  * At most ``MAX_WALK_FORWARD_FOLDS`` (8, a batch's window cap) folds, and
    at least one; a request outside that is refused before any job exists,
    with the arithmetic (``fold_plan_refusal``).
  * Each fold's grid is a sweep's: at most ``research_sweep.MAX_SWEEP_TRIALS``
    (64, the pack format's ``MAX_VARIANTS``) trials, declared variants times
    cost scenarios (``walk_forward_size_refusal``), and at most
    ``research_sweep.MAX_COST_SCENARIOS`` scenarios. So one walk-forward runs
    at most 8 * 64 = 512 in-sample trials and 8 out-of-sample runs.
  * One run at a time inside the one job, and ``SWEEP_WALL_TIME_LIMIT_S``
    (15 minutes) of wall time for the whole walk-forward, checked before
    each trial and before each out-of-sample run; a run already started
    finishes, because a backtest is never cut short.
  * The opt-in ``expanded_v1`` profile (``EXPANDED_PROFILE``, ADR 0710)
    raises only the first two caps: ``EXPANDED_FOLDS`` (16) folds and
    ``EXPANDED_TRIALS`` (256) trials a fold. The pack still declares at most
    64 variants, so the extra trials come from cost scenarios. Selection,
    the time limit, the windows and the holdout rules stay the same. A
    request without ``profile`` reads and writes exactly as before.

The locked holdout (M29.6): no fold may touch it. A request whose fold
windows overlap the strategy's lock, or the holdout bounds it declares, is
refused before any job exists (``holdout_overlap``), and again before the
first trial. Before each fold's out-of-sample run the lock is read again: a
lock another Krellbot on the same home set while the walk-forward ran stops
it when it covers any bar of a window a run has started on, or any bar a
remaining fold would score (``holdout_guard``). A run scores only bars
inside its own request window, whatever bytes it read and however it ends
(the research service keeps ``from_ms <= ts_ms <= to_ms`` before it
backtests), and every walk-forward run's window is a fold window, so the
guard reads those windows: what any run scored is always known, and a run
that failed never stops the walk-forward. Then no further out-of-sample
window is scored and the job fails ``holdout_locked_mid_run``, in the
guard's own words.
A walk-forward never scores the holdout and never records a reveal: it
refuses ``confirmation``, and none of its runs asks for one.

Labels. A fold's out-of-sample figures are walk-forward out-of-sample
(simulated): backtests of the bars after its in-sample window. They are not
a holdout confirmation and record no reveal, so every run of a walk-forward
is labelled ``development`` (``research.run_label``), and the pack evidence
record (M29.11), which classes a run out-of-sample only when its holdout
reveal is in the lock file, never counts them as out-of-sample. Every
figure is a backtest, never market performance.

Files: the walk-forward lives in the sweep store, ``<home>/research-sweeps/
<job_id>/``. ``ledger.json`` is M29.9's ledger document: one unchanged
``research.experiments.record_trial`` record per in-sample trial of every
fold, ids ``f01-t01``, ``f01-t02``, ... (``DuplicateTrial`` refuses a
repeat). ``walk-forward.json`` holds the plan and, per fold, its windows, its
in-sample sweep as an M29.9 results document, the trial it chose, its
out-of-sample run and the gap. Both are rewritten whole, the ledger first, as
each trial and each out-of-sample run ends. An ``expanded_v1`` fold writes one
small progress file after each trial instead, and both in full at each fold
boundary (``krellbot.api.fold_progress``).

Arithmetic, in ``Decimal`` under M29.3's fixed 28-digit context
(``backtest.metrics.RISK_CONTEXT``), from each receipt metric's shortest
decimal spelling, and sent as exact decimal text:

  * A fold's gap, for each selectable metric, is its chosen trial's
    in-sample value less its out-of-sample value; ``None`` when either is
    not a number.
  * The aggregate, for each selectable metric, is over the folds whose
    out-of-sample run scored and that have both values: the in-sample
    mean, the out-of-sample mean, and the gap's mean, which is the first
    mean less the second. It exists only for a walk-forward that ran every
    fold.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal, localcontext
from typing import Any

from krellbot.application.research_batch import MAX_BATCH_MEMBERS
from krellbot.application.research_sweep import (
    CODE_INVALID_SWEEP,
    CODE_NO_BEST_TRIAL,
    CODE_SWEEP_TIME_LIMIT,
    CODE_TRIAL_CANCELLED,
    MAX_SWEEP_TRIALS,
    SELECTION_COST_SCENARIO,
    SELECTION_METRICS,
    SELECTION_RULE,
    SWEEP_PROGRESS_UNIT,
    SWEEP_WALL_TIME_LIMIT_WORDS,
    SweepTrial,
    TrialOutcome,
    cost_scenarios,
    declared_grid_size,
    new_results_document,
    plan_trials,
    run_records,
    run_sweep,
    sweep_message,
    sweep_request_refusal,
    sweep_view,
    trial_message,
)
from krellbot.backtest.metrics import RISK_CONTEXT
from krellbot.research.holdout import HoldoutOverlap, assert_disjoint
from krellbot.research.run_label import run_label

WALK_FORWARD_SCHEMA_VERSION = "1"

# The fold cap: a batch's window cap, so a walk-forward is no wider than a batch.
MAX_WALK_FORWARD_FOLDS = MAX_BATCH_MEMBERS
# The opt-in profile (ADR 0710): more folds and more trials a fold, nothing else.
EXPANDED_PROFILE = "expanded_v1"
EXPANDED_FOLDS = 16
EXPANDED_TRIALS = 256
# A fold's in-sample or out-of-sample length, in bars.
MAX_FOLD_BARS = 1_000_000
# A walk-forward job's progress counts the in-sample trials of every fold.
WALK_FORWARD_PROGRESS_UNIT = SWEEP_PROGRESS_UNIT

WALK_FORWARD_BASIS = "backtest"
WALK_FORWARD_LABELS: tuple[str, ...] = ("simulated",)
WALK_FORWARD_FILENAME = "walk-forward.json"

# What a fold's out-of-sample figures are, in the API and on screen.
OUT_OF_SAMPLE_KIND = "walk_forward_out_of_sample"
OUT_OF_SAMPLE_LABEL = "walk-forward out-of-sample (simulated)"
OUT_OF_SAMPLE_NOTE = (
    "Walk-forward out-of-sample figures are simulated backtests of the bars right after each fold's "
    "in-sample window. They are not a holdout confirmation, no reveal is recorded for them, and they "
    "are never market performance."
)
FOLD_RULE = (
    "Each fold chooses its variant on its in-sample bars and is then scored on the out-of-sample bars that "
    "follow, starting at the first bar after its in-sample window, so the two share no bar. Each fold starts "
    "out_of_sample_bars bars after the one before. Bars after the last full out-of-sample window are not used."
)
GAP_RULE = "The gap is the chosen trial's in-sample value less its out-of-sample value."
# Why a cancelled walk-forward holds every fold and an aggregate: the cancel came after the last fold.
CANCELLED_AFTER_COMPLETE_NOTE = (
    "The cancel arrived after every fold had run, so it stopped nothing: every fold and the aggregate are on record."
)
AGGREGATE_RULE = (
    "Each mean is over the folds whose out-of-sample run scored and that have both values for the metric; "
    "the gap's mean is the in-sample mean less the out-of-sample mean."
)

PART_IN_SAMPLE = "in_sample"
PART_OUT_OF_SAMPLE = "out_of_sample"

CODE_INVALID_WALK_FORWARD = "invalid_walk_forward"
CODE_WALK_FORWARD_TOO_LARGE = "walk_forward_too_large"
CODE_WALK_FORWARD_TOO_MANY_FOLDS = "walk_forward_too_many_folds"
CODE_WALK_FORWARD_TOO_SHORT = "walk_forward_too_short"
CODE_WALK_FORWARD_TIME_LIMIT = "walk_forward_time_limit"
CODE_WALK_FORWARD_NOT_SAVED = "walk_forward_not_saved"
CODE_WALK_FORWARD_DATASET_CHANGED = "dataset_changed"
# M29.6's code: a fold window overlaps the holdout.
CODE_HOLDOUT_OVERLAP = "holdout_overlap"
# A lock set while the walk-forward ran covers bars it scored or would score.
CODE_HOLDOUT_LOCKED_MID_RUN = "holdout_locked_mid_run"

# A fold's out-of-sample run, by status.
OUT_OF_SAMPLE_NOT_RUN = "not_run"
OUT_OF_SAMPLE_SCORED = "scored"
OUT_OF_SAMPLE_REFUSED = "refused"
OUT_OF_SAMPLE_NOT_SCORED = "not_scored"

# Why ``holdout_guard`` stops a walk-forward.
GUARD_SCORED = "scored"
GUARD_PLANNED = "planned"

WALK_FORWARD_STRATEGY_MESSAGE = "A walk-forward runs one strategy: give a pack_path or a revision_id, not both."
WALK_FORWARD_PIN_MESSAGE = (
    "A walk-forward cannot pin a window: its folds set their own windows. Run it without a pin id."
)
WALK_FORWARD_CONFIRMATION_MESSAGE = "A walk-forward never scores the locked holdout. Send it without confirmation."
WALK_FORWARD_STEP_MESSAGE = (
    "A walk-forward steps forward by its out-of-sample bars. Leave step_bars out, or set it to out_of_sample_bars."
)
WALK_FORWARD_PACK_UNREADABLE_MESSAGE = (
    "The strategy's pack could not be read as a JSON object, so the walk-forward cannot be sized. "
    "Check the pack path or open the saved revision again."
)
WALK_FORWARD_PACK_INVALID_MESSAGE = (
    "The strategy's pack or its declared parameters did not pass validation, so the walk-forward cannot run. "
    "Fix the pack and submit it again."
)

# The codes the shared setup (strategy, dataset, market, starting cash) can
# fail with before any fold runs: their words are the sweep's, which say no
# trial ran.
_SETUP_CODES = frozenset(
    {
        "missing_pack",
        "invalid_pack",
        "legacy_pack_not_runnable",
        "not_found",
        "revision_changed",
        "pack_has_no_market",
        "pack_has_several_markets",
        "invalid_dataset",
        "no_dataset_and_no_fetch",
        "invalid_starting_cash",
    }
)
_WALK_FORWARD_MESSAGES: dict[str, str] = {
    CODE_WALK_FORWARD_TIME_LIMIT: (
        f"The walk-forward stopped at its time limit of {SWEEP_WALL_TIME_LIMIT_WORDS}. The folds and trials it ran "
        "are on record; no aggregate was computed."
    ),
    CODE_WALK_FORWARD_NOT_SAVED: "Krellbot could not save this walk-forward's folds, so the walk-forward did not finish.",
    CODE_WALK_FORWARD_DATASET_CHANGED: "The dataset changed while the walk-forward read it, so no fold ran.",
    CODE_HOLDOUT_LOCKED_MID_RUN: (
        "A holdout was locked while this walk-forward ran, over bars it scored or would score. Krellbot scored "
        "no further out-of-sample window and recorded no reveal; the folds it ran are on record."
    ),
}
_WALK_FORWARD_FAILED_MESSAGE = "The walk-forward failed before any fold ran."

# A fold's out-of-sample result in words, by code, where it is the walk-forward's own.
_OUT_OF_SAMPLE_MESSAGES: dict[str, str] = {
    CODE_NO_BEST_TRIAL: (
        "No in-sample trial at the first cost scenario has a value for the selection metric, so this fold "
        "chose no variant and scored no out-of-sample window."
    ),
    CODE_TRIAL_CANCELLED: "The walk-forward was cancelled before this fold's out-of-sample window was scored.",
    CODE_SWEEP_TIME_LIMIT: (
        "The walk-forward reached its time limit before this fold's out-of-sample window was scored."
    ),
}


def walk_forward_message(code: str | None) -> str:
    """The fixed words for a walk-forward job that failed with ``code``."""

    if code in _WALK_FORWARD_MESSAGES:
        return _WALK_FORWARD_MESSAGES[code]
    if code in _SETUP_CODES:
        return sweep_message(code)
    return _WALK_FORWARD_FAILED_MESSAGE


def out_of_sample_message(code: str | None) -> str:
    """The fixed words for a fold's out-of-sample run that was not scored, by ``code``."""

    return _OUT_OF_SAMPLE_MESSAGES.get(code or "") or trial_message(code)


def _refusal(message: str, code: str = CODE_INVALID_WALK_FORWARD) -> dict:
    return {"code": code, "message": message}


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and value != ""


def _is_bars(value: Any) -> bool:
    return type(value) is int and 1 <= value <= MAX_FOLD_BARS


def _bars_message(name: str) -> str:
    return f"{name} must be a whole number of bars from 1 to {MAX_FOLD_BARS}."


def walk_forward_request_refusal(payload: Any) -> dict | None:
    """Why ``payload`` is not a walk-forward that can run, as ``{"code", "message"}``, or ``None``.

    The API calls this before a job exists and answers 400 with it; the
    runner calls it again. The selection metric and the cost scenarios are a
    sweep's (``research_sweep.sweep_request_refusal``), in its words. The
    fold plan needs the dataset and the grid's size the pack: see
    ``fold_plan_refusal`` and ``walk_forward_size_refusal``.
    """

    if not isinstance(payload, dict):
        return _refusal(WALK_FORWARD_STRATEGY_MESSAGE)
    if "profile" in payload and payload["profile"] != EXPANDED_PROFILE:
        return _refusal(f"The only optional walk-forward profile is {EXPANDED_PROFILE}.")
    if payload.get("pin_id") is not None:
        return _refusal(WALK_FORWARD_PIN_MESSAGE)
    if payload.get("confirmation") is True:
        return _refusal(WALK_FORWARD_CONFIRMATION_MESSAGE)
    if sum(_is_text(payload.get(key)) for key in ("pack_path", "revision_id")) != 1:
        return _refusal(WALK_FORWARD_STRATEGY_MESSAGE)
    for key in ("in_sample_bars", "out_of_sample_bars"):
        if not _is_bars(payload.get(key)):
            return _refusal(_bars_message(key))
    step = payload.get("step_bars")
    if step is not None and (type(step) is not int or step != payload["out_of_sample_bars"]):
        return _refusal(WALK_FORWARD_STEP_MESSAGE)
    shared = sweep_request_refusal(payload)
    if shared is not None:
        code = CODE_INVALID_WALK_FORWARD if shared["code"] == CODE_INVALID_SWEEP else shared["code"]
        return {"code": code, "message": shared["message"]}
    return None


def walk_forward_size_refusal(pack: Any, payload: dict) -> dict | None:
    """``walk_forward_too_large`` when one fold's grid times its cost scenarios passes the sweep cap; else ``None``."""

    grid = declared_grid_size(pack)
    if grid is None:
        return None
    scenarios = len(cost_scenarios(payload))
    per_fold = grid * scenarios
    limit = EXPANDED_TRIALS if payload.get("profile") == EXPANDED_PROFILE else MAX_SWEEP_TRIALS
    if per_fold <= limit:
        return None
    return _refusal(
        f"Each fold of this walk-forward would run {per_fold} trials ({grid} parameter combinations times "
        f"{scenarios} cost scenarios); at most {limit} are allowed. Declare fewer values or list fewer "
        "cost scenarios.",
        CODE_WALK_FORWARD_TOO_LARGE,
    )


# ---------------------------------------------------------------------------
# The fold plan
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FoldWindow:
    """One fold: its number (from 1) and its two windows, as closed bar-timestamp intervals."""

    fold: int
    in_sample_from_ms: int
    in_sample_to_ms: int
    out_of_sample_from_ms: int
    out_of_sample_to_ms: int

    def parts(self) -> tuple[tuple[str, int, int], tuple[str, int, int]]:
        return (
            (PART_IN_SAMPLE, self.in_sample_from_ms, self.in_sample_to_ms),
            (PART_OUT_OF_SAMPLE, self.out_of_sample_from_ms, self.out_of_sample_to_ms),
        )


@dataclass(frozen=True)
class FoldPlan:
    """The folds a window of ``window_bars`` bars makes; ``folds`` is built only when it is within the caps."""

    in_sample_bars: int
    out_of_sample_bars: int
    window_bars: int
    fold_count: int
    folds: tuple[FoldWindow, ...]
    unused_bars: int
    unused_from_ms: int | None
    unused_to_ms: int | None
    limit: int = MAX_WALK_FORWARD_FOLDS

    @property
    def step_bars(self) -> int:
        return self.out_of_sample_bars

    def to_dict(self) -> dict:
        return {
            "in_sample_bars": self.in_sample_bars,
            "out_of_sample_bars": self.out_of_sample_bars,
            "step_bars": self.step_bars,
            "window_bars": self.window_bars,
            "fold_count": self.fold_count,
            "unused_bars": self.unused_bars,
            "unused_from_ms": self.unused_from_ms,
            "unused_to_ms": self.unused_to_ms,
            "rule": FOLD_RULE,
        }


def bar_stamps(candles: Iterable[Any], *, from_ms: int | None, to_ms: int | None) -> list[int]:
    """The window's bars: the distinct ``ts_ms`` of ``candles`` from ``from_ms`` to ``to_ms`` (both kept), in order.

    The research service keeps a candle when ``from_ms <= ts_ms <= to_ms``,
    so a fold window from one of these stamps to another scores exactly the
    candles between them, a repeated timestamp's included.
    """

    return sorted(
        {
            candle.ts_ms
            for candle in candles
            if (from_ms is None or candle.ts_ms >= from_ms) and (to_ms is None or candle.ts_ms <= to_ms)
        }
    )


def plan_folds(
    stamps: Sequence[int], *, in_sample_bars: int, out_of_sample_bars: int, expanded: bool = False
) -> FoldPlan:
    """The rolling folds over ``stamps`` (distinct, in order; see the module docstring)."""

    count = len(stamps)
    folds_possible = (
        (count - in_sample_bars) // out_of_sample_bars if count >= in_sample_bars + out_of_sample_bars else 0
    )
    folds: list[FoldWindow] = []
    unused, unused_from, unused_to = 0, None, None
    limit = EXPANDED_FOLDS if expanded else MAX_WALK_FORWARD_FOLDS
    if 1 <= folds_possible <= limit:
        for index in range(folds_possible):
            start = index * out_of_sample_bars
            in_sample_last = start + in_sample_bars - 1
            out_first = in_sample_last + 1
            out_last = out_first + out_of_sample_bars - 1
            fold = FoldWindow(
                fold=index + 1,
                in_sample_from_ms=stamps[start],
                in_sample_to_ms=stamps[in_sample_last],
                out_of_sample_from_ms=stamps[out_first],
                out_of_sample_to_ms=stamps[out_last],
            )
            # Abutting windows share no bar: holdout.assert_disjoint's closed-interval rule.
            assert_disjoint(
                fold.in_sample_from_ms, fold.in_sample_to_ms, fold.out_of_sample_from_ms, fold.out_of_sample_to_ms
            )
            folds.append(fold)
        used = in_sample_bars + folds_possible * out_of_sample_bars
        unused = count - used
        if unused:
            unused_from, unused_to = stamps[used], stamps[-1]
    return FoldPlan(
        in_sample_bars=in_sample_bars,
        out_of_sample_bars=out_of_sample_bars,
        window_bars=count,
        fold_count=folds_possible,
        folds=tuple(folds),
        unused_bars=unused,
        unused_from_ms=unused_from,
        unused_to_ms=unused_to,
        limit=limit,
    )


def fold_plan_refusal(plan: FoldPlan) -> dict | None:
    """Refuse a plan with no fold or more than ``MAX_WALK_FORWARD_FOLDS``, with the arithmetic; else ``None``."""

    in_bars, out_bars, bars = plan.in_sample_bars, plan.out_of_sample_bars, plan.window_bars
    if plan.fold_count == 0:
        return _refusal(
            f"This walk-forward needs at least {in_bars + out_bars} bars in its window ({in_bars} in-sample plus "
            f"{out_bars} out-of-sample), but the window holds {bars}. Widen the window or use fewer bars per fold.",
            CODE_WALK_FORWARD_TOO_SHORT,
        )
    if plan.fold_count > plan.limit:
        rest = bars - in_bars
        return _refusal(
            f"This walk-forward would run {plan.fold_count} folds: the window holds {bars} bars, and after the first "
            f"{in_bars} in-sample bars the other {rest} hold {plan.fold_count} out-of-sample windows of {out_bars} "
            f"bars ({rest} / {out_bars}, rounded down). At most {plan.limit} folds are allowed. Narrow "
            "the window or use more out-of-sample bars per fold.",
            CODE_WALK_FORWARD_TOO_MANY_FOLDS,
        )
    return None


def _overlaps(first: int, last: int, holdout_from_ms: int, holdout_to_ms: int) -> bool:
    try:
        assert_disjoint(first, last, holdout_from_ms, holdout_to_ms)
    except HoldoutOverlap:
        return True
    return False


def plan_overlap(plan: FoldPlan, holdout_from_ms: int, holdout_to_ms: int) -> tuple[int, str] | None:
    """The first fold window that overlaps the holdout, as ``(fold, part)``; ``None`` when every one misses it."""

    for fold in plan.folds:
        for part, first, last in fold.parts():
            if _overlaps(first, last, holdout_from_ms, holdout_to_ms):
                return fold.fold, part
    return None


def plan_overlap_refusal(fold: int, part: str, *, market: str | None) -> dict:
    """``holdout_overlap`` for fold ``fold``'s ``part`` window; ``market`` names the lock, ``None`` declared bounds."""

    where = "in-sample" if part == PART_IN_SAMPLE else "out-of-sample"
    holdout = f"the holdout locked for {market}" if market else "the holdout this request declares"
    return _refusal(
        f"Fold {fold}'s {where} window overlaps {holdout}, which no walk-forward may score. Narrow the window so "
        "that every fold misses the holdout.",
        CODE_HOLDOUT_OVERLAP,
    )


def holdout_guard(
    started: Mapping[str, tuple[int, int]],
    remaining: Sequence[tuple[int, int]],
    holdout_from_ms: int,
    holdout_to_ms: int,
) -> str | None:
    """Why a lock stops the walk-forward before its next out-of-sample run, or ``None``.

    ``started`` maps every window a run has started on (each reached fold's
    in-sample window, each out-of-sample window scored or tried) to its first
    and last bar: a run scores only bars inside its own window, whatever bytes
    it read and however it ends, so these bound every bar any run scored.
    ``remaining`` lists the windows still to score. ``GUARD_SCORED`` when the
    lock covers a bar of a started window, ``GUARD_PLANNED`` when it covers a
    bar a remaining window would score.
    """

    for first, last in started.values():
        if _overlaps(first, last, holdout_from_ms, holdout_to_ms):
            return GUARD_SCORED
    for first, last in remaining:
        if _overlaps(first, last, holdout_from_ms, holdout_to_ms):
            return GUARD_PLANNED
    return None


def holdout_guard_message(reason: str, market: str) -> str:
    """Plain words for a fold whose out-of-sample run a mid-run lock refused (``holdout_guard``)."""

    if reason == GUARD_SCORED:
        return (
            f"The holdout locked for {market} covers bars in windows this walk-forward already ran on: it was locked "
            "while the walk-forward ran. No further out-of-sample window was scored and no reveal was recorded."
        )
    return (
        f"The holdout locked for {market} while this walk-forward ran covers bars its remaining folds would score. "
        "No further out-of-sample window was scored and no reveal was recorded."
    )


GUARD_TRIAL_MESSAGE = (
    "A holdout was locked over bars in windows this walk-forward ran on or would score, so this trial did not run."
)


# ---------------------------------------------------------------------------
# Trials and documents
# ---------------------------------------------------------------------------


def _canonical_sha256(value: dict) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def fold_trial_id(fold: int, trial_id: str) -> str:
    return f"f{fold:02d}-{trial_id}"


def out_of_sample_run_id(fold: int) -> str:
    """The key a fold's out-of-sample run's scored bars are kept under, beside its trials'."""

    return f"f{fold:02d}-out-of-sample"


def fold_trials(pack: dict, payload: dict, fold: FoldWindow) -> list[SweepTrial]:
    """Fold ``fold``'s in-sample trials: M29.9's grid (``plan_trials``), ids and configs named for the fold.

    A trial's ``config_sha256`` hashes what M29.9's does (the variant's
    identity, its values and its costs) and the fold's number and in-sample
    window, so the ledger tells the same variant in two folds apart.
    """

    out: list[SweepTrial] = []
    for trial in plan_trials(pack, payload):
        config = {
            "pack_sha256": trial.pack_sha256,
            "parameters": trial.parameters,
            "fee_bps": trial.fee_bps,
            "slippage_bps": trial.slippage_bps,
            "fold": fold.fold,
            "from_ms": fold.in_sample_from_ms,
            "to_ms": fold.in_sample_to_ms,
        }
        out.append(
            replace(trial, trial_id=fold_trial_id(fold.fold, trial.trial_id), config_sha256=_canonical_sha256(config))
        )
    return out


def out_of_sample_entry(
    status: str,
    *,
    code: str | None = None,
    message: str | None = None,
    run: dict | None = None,
    metrics: dict | None = None,
    coverage: dict | None = None,
) -> dict:
    """A fold's ``out_of_sample_result``: whether its chosen variant was scored after it, and how."""

    return {
        "status": status,
        "code": code,
        "message": message if message is not None else (None if code is None else out_of_sample_message(code)),
        "run_id": run.get("run_id") if isinstance(run, dict) and isinstance(run.get("run_id"), str) else None,
        "run": run,
        "metrics": metrics,
        "coverage": coverage,
    }


def out_of_sample_from(outcome: TrialOutcome) -> dict:
    """The out-of-sample result a fold's run left: scored with its metrics, refused with its code, or cancelled."""

    if outcome.state == "succeeded" and isinstance(outcome.metrics, dict):
        return out_of_sample_entry(
            OUT_OF_SAMPLE_SCORED, run=outcome.run, metrics=outcome.metrics, coverage=outcome.coverage
        )
    if outcome.state == "cancelled":
        return out_of_sample_entry(
            OUT_OF_SAMPLE_NOT_SCORED, code=CODE_TRIAL_CANCELLED, run=outcome.run, coverage=outcome.coverage
        )
    code = outcome.code if _is_text(outcome.code) else "job_failed"
    return out_of_sample_entry(OUT_OF_SAMPLE_REFUSED, code=code, run=outcome.run, coverage=outcome.coverage)


def _window(first: int, last: int, bars: int) -> dict:
    return {"from_ms": first, "to_ms": last, "bars": bars}


def new_walk_forward_document(
    job_id: str, pack: dict, payload: dict, plan: FoldPlan, trials_by_fold: Sequence[Sequence[SweepTrial]]
) -> dict:
    """``walk-forward.json`` before any fold has run: every trial ``not_run``, every out-of-sample run too."""

    metric = payload["selection_metric"]
    folds = []
    for fold, trials in zip(plan.folds, trials_by_fold, strict=True):
        folds.append(
            {
                "fold": fold.fold,
                "in_sample": _window(fold.in_sample_from_ms, fold.in_sample_to_ms, plan.in_sample_bars),
                "out_of_sample": _window(fold.out_of_sample_from_ms, fold.out_of_sample_to_ms, plan.out_of_sample_bars),
                "sweep": new_results_document(job_id, pack, payload, list(trials)),
                "chosen": None,
                "in_sample_metrics": None,
                "out_of_sample_result": out_of_sample_entry(OUT_OF_SAMPLE_NOT_RUN),
                "gap": None,
            }
        )
    return {
        **({"profile": EXPANDED_PROFILE} if payload.get("profile") == EXPANDED_PROFILE else {}),
        "schema_version": WALK_FORWARD_SCHEMA_VERSION,
        "job_id": job_id,
        "basis": WALK_FORWARD_BASIS,
        "labels": list(WALK_FORWARD_LABELS),
        "out_of_sample": {"kind": OUT_OF_SAMPLE_KIND, "label": OUT_OF_SAMPLE_LABEL, "note": OUT_OF_SAMPLE_NOTE},
        "plan": plan.to_dict(),
        "selection": {
            "metric": metric,
            "direction": SELECTION_METRICS[metric],
            "cost_scenario": SELECTION_COST_SCENARIO,
            "rule": SELECTION_RULE,
        },
        "trial_count": sum(len(trials) for trials in trials_by_fold),
        "complete": False,
        "stopped": None,
        "folds": folds,
        "aggregate": None,
        "gap_rule": GAP_RULE,
    }


def record_fold_not_run(
    trials: list[SweepTrial],
    *,
    ledger: dict,
    results: dict,
    not_reached: Callable[[SweepTrial], dict | None],
    code: str,
    message: str | None = None,
) -> None:
    """Record every trial of a fold the walk-forward never reached as ``cancelled``, through ``run_sweep``.

    A cancel reads ``cancelled`` and the time limit ``sweep_time_limit``, in
    M29.9's words; any other ``code`` (a mid-run lock, a lock file that
    cannot be read) is written over them, with ``message`` or the fixed
    words for that code. No trial runs.
    """

    def never(_trial: SweepTrial) -> TrialOutcome:  # pragma: no cover - no trial is reached
        raise AssertionError("a fold the walk-forward never reached runs no trial")

    time_limit = code == CODE_SWEEP_TIME_LIMIT
    run_sweep(
        trials,
        ledger=ledger,
        results=results,
        run_trial=never,
        not_reached=not_reached,
        stop_requested=None if time_limit else (lambda: True),
        deadline_passed=(lambda: True) if time_limit else None,
    )
    if code not in (CODE_TRIAL_CANCELLED, CODE_SWEEP_TIME_LIMIT):
        for trial in trials:
            entry = results["trials"][trial.trial_id]
            entry["code"] = code
            entry["message"] = message or trial_message(code)


# ---------------------------------------------------------------------------
# The gap and the aggregate
# ---------------------------------------------------------------------------

# The metrics a gap and an aggregate are computed for: the selectable ones.
GAP_METRICS: tuple[str, ...] = tuple(SELECTION_METRICS)


def _decimal(value: Any) -> Decimal | None:
    """A receipt metric as an exact Decimal of its shortest spelling; ``None`` when it is not a finite number."""

    if type(value) not in (int, float) or not math.isfinite(value):
        return None
    return Decimal(repr(value))


def _text(value: Decimal | None) -> str | None:
    return None if value is None else format(value, "f")


def _metric(metrics: Any, key: str) -> Decimal | None:
    return _decimal(metrics.get(key)) if isinstance(metrics, dict) else None


def fold_gap(in_sample_metrics: Any, out_of_sample_metrics: Any) -> dict[str, str | None]:
    """Each selectable metric's in-sample value less its out-of-sample value, as exact text; ``None`` where unknown."""

    out: dict[str, str | None] = {}
    with localcontext(RISK_CONTEXT):
        for key in GAP_METRICS:
            first, second = _metric(in_sample_metrics, key), _metric(out_of_sample_metrics, key)
            out[key] = None if first is None or second is None else _text(first - second)
    return out


def aggregate(folds: Sequence[dict]) -> dict:
    """The walk-forward's figures over every fold (see the module docstring), as exact text."""

    scored = [
        fold
        for fold in folds
        if isinstance(fold.get("out_of_sample_result"), dict)
        and fold["out_of_sample_result"].get("status") == OUT_OF_SAMPLE_SCORED
    ]
    metrics: dict[str, dict] = {}
    with localcontext(RISK_CONTEXT):
        for key in GAP_METRICS:
            pairs = [
                (first, second)
                for fold in scored
                if (first := _metric(fold.get("in_sample_metrics"), key)) is not None
                and (second := _metric(fold["out_of_sample_result"].get("metrics"), key)) is not None
            ]
            if not pairs:
                metrics[key] = {"folds": 0, "in_sample_mean": None, "out_of_sample_mean": None, "gap_mean": None}
                continue
            count = Decimal(len(pairs))
            in_mean = sum((first for first, _ in pairs), Decimal(0)) / count
            out_mean = sum((second for _, second in pairs), Decimal(0)) / count
            metrics[key] = {
                "folds": len(pairs),
                "in_sample_mean": _text(in_mean),
                "out_of_sample_mean": _text(out_mean),
                "gap_mean": _text(in_mean - out_mean),
            }
    return {"folds": len(folds), "folds_scored": len(scored), "metrics": metrics, "rule": AGGREGATE_RULE}


# ---------------------------------------------------------------------------
# Reading it back
# ---------------------------------------------------------------------------


def walk_forward_run_records(document: Any) -> list[dict]:
    """The run records a walk-forward holds: each fold's trials', then its out-of-sample run's."""

    folds = document.get("folds") if isinstance(document, dict) else None
    records: list[dict] = []
    for fold in folds if isinstance(folds, list) else []:
        if not isinstance(fold, dict):
            continue
        records.extend(run_records(fold.get("sweep")))
        result = fold.get("out_of_sample_result")
        if isinstance(result, dict) and isinstance(result.get("run"), dict):
            records.append(result["run"])
    return records


def walk_forward_view(ledger: dict, document: dict, *, state: str | None = None) -> dict:
    """What ``GET /api/v1/jobs/{id}/walk-forward`` serves from a walk-forward's two files.

    Every fold in order, each with its windows, the trial it chose, its
    in-sample metrics, its out-of-sample run (labelled, and named
    walk-forward out-of-sample, simulated), its gap, and its in-sample sweep
    as ``GET /api/v1/jobs/{id}/sweep`` would serve it (``sweep_view``, with
    the fold's own ledger records); then the aggregate and the whole ledger.
    Labels are derived here on every read and never written. ``note`` is
    plain words for a job ``state`` the record would otherwise contradict: a
    walk-forward whose job reads cancelled though every fold ran, because the
    cancel came after the last one (``CANCELLED_AFTER_COMPLETE_NOTE``, as
    M29.9 says for a sweep); ``None`` otherwise.
    """

    records = ledger.get("records") if isinstance(ledger.get("records"), list) else []
    folds: list[dict] = []
    for fold in document.get("folds") or []:
        sweep = fold["sweep"]
        trial_ids = set(sweep.get("trials") or {})
        fold_ledger = {"records": [record for record in records if record.get("trial_id") in trial_ids]}
        result = dict(fold["out_of_sample_result"])
        run = result.get("run")
        result["label"] = run_label(run, error_code=result.get("code")) if isinstance(run, dict) else None
        result["kind"] = OUT_OF_SAMPLE_KIND
        result["words"] = OUT_OF_SAMPLE_LABEL
        folds.append(
            {
                "fold": fold["fold"],
                "in_sample": fold["in_sample"],
                "out_of_sample": fold["out_of_sample"],
                "chosen": fold["chosen"],
                "in_sample_metrics": fold["in_sample_metrics"],
                "out_of_sample_result": result,
                "gap": fold["gap"],
                "sweep": sweep_view(fold_ledger, sweep, state=state),
            }
        )
    return {
        **({"profile": document["profile"]} if "profile" in document else {}),
        "basis": document.get("basis"),
        "labels": document.get("labels"),
        "out_of_sample": document.get("out_of_sample"),
        "plan": document.get("plan"),
        "selection": document.get("selection"),
        "trial_count": document.get("trial_count"),
        "complete": document.get("complete") is True,
        "stopped": document.get("stopped"),
        "note": CANCELLED_AFTER_COMPLETE_NOTE if state == "cancelled" and document.get("complete") is True else None,
        "folds": folds,
        "aggregate": document.get("aggregate"),
        "gap_rule": document.get("gap_rule"),
        "ledger": records,
    }


__all__ = [
    "CANCELLED_AFTER_COMPLETE_NOTE",
    "CODE_HOLDOUT_LOCKED_MID_RUN",
    "CODE_HOLDOUT_OVERLAP",
    "CODE_INVALID_WALK_FORWARD",
    "CODE_WALK_FORWARD_DATASET_CHANGED",
    "CODE_WALK_FORWARD_NOT_SAVED",
    "CODE_WALK_FORWARD_TIME_LIMIT",
    "CODE_WALK_FORWARD_TOO_LARGE",
    "CODE_WALK_FORWARD_TOO_MANY_FOLDS",
    "CODE_WALK_FORWARD_TOO_SHORT",
    "EXPANDED_FOLDS",
    "EXPANDED_PROFILE",
    "EXPANDED_TRIALS",
    "GAP_METRICS",
    "GUARD_TRIAL_MESSAGE",
    "MAX_FOLD_BARS",
    "MAX_WALK_FORWARD_FOLDS",
    "OUT_OF_SAMPLE_KIND",
    "OUT_OF_SAMPLE_LABEL",
    "OUT_OF_SAMPLE_NOT_RUN",
    "OUT_OF_SAMPLE_NOT_SCORED",
    "OUT_OF_SAMPLE_REFUSED",
    "OUT_OF_SAMPLE_SCORED",
    "WALK_FORWARD_FILENAME",
    "WALK_FORWARD_PACK_INVALID_MESSAGE",
    "WALK_FORWARD_PACK_UNREADABLE_MESSAGE",
    "WALK_FORWARD_PROGRESS_UNIT",
    "FoldPlan",
    "FoldWindow",
    "aggregate",
    "bar_stamps",
    "fold_gap",
    "fold_plan_refusal",
    "fold_trials",
    "holdout_guard",
    "holdout_guard_message",
    "new_walk_forward_document",
    "out_of_sample_entry",
    "out_of_sample_from",
    "out_of_sample_message",
    "out_of_sample_run_id",
    "plan_folds",
    "plan_overlap",
    "plan_overlap_refusal",
    "record_fold_not_run",
    "walk_forward_message",
    "walk_forward_request_refusal",
    "walk_forward_run_records",
    "walk_forward_size_refusal",
    "walk_forward_view",
]
