"""Saved revisions of one strategy side by side, run on the same conditions (V-09, ADR 0809).

``compare`` reads only what finished research.backtest jobs stored (their
run records, receipts, decision traces and costs side-cars) and the saved
revisions they ran. It never starts a run and never writes.

The result the comparison is asked for sets the conditions: its market and
timeframe, dataset bytes, window and holdout bounds, costs, engine, bar
times and starting cash. Each other saved revision of its strategy with a
run on exactly those conditions that passes every check gets one column,
from its newest such run. Every other revision with a run is left out once.
A run of it on those conditions that finds its saved revision gone, changed
or another strategy's, or a holdout lock over the bars, leaves it out with
that reason at once, since every run of it would fail the same way.
Otherwise it is left out as not checked when a run of it on those
conditions is past the cap below, or else with the reason its newest run
gives. A column is shown only when its run record still hashes to its run
id and names its receipt, the receipt states the record's inputs, the saved
revision's bytes still hash to its id and are the pack the run scored, no
holdout lock covers a bar it scored, and its costs side-car names its
receipt and states its starting cash. The holdout locks are read once more
after the last column, so a lock taken meanwhile hides what it covers too.
A confirmation run is never a column. Columns follow the second each run
was created, newest first after the open result
(``JobManager.revision_runs``): nothing is ranked, and these are backtest
figures, not market performance.

Each column names its revision by when its meta says it was saved and by
where its pack differs from the open result's, field by field: at most
``MAX_DIFFERENCES`` are listed and the rest counted, with both values as
exact JSON text when each fits in ``MAX_VALUE_CHARS``.

The open result and at most ``MAX_COLUMNS - 1`` other runs are checked,
newest first: each check compares the run's bar times with the open
result's, then reads one saved revision and its meta and one costs
side-car. Any further revision run on the same inputs is left out
unchecked. At most ``MAX_LEFT_OUT`` left-out revisions are listed, and
``unlisted`` counts the rest.
"""

from __future__ import annotations

import json
import math
import re
from decimal import Decimal
from pathlib import Path
from typing import NamedTuple

from krellbot.api.jobs import (
    _RECEIPT_RUN_INPUT_KEYS,
    JOB_KIND_RESEARCH_BACKTEST,
    JOB_STATE_SUCCEEDED,
    JOB_STATES_TERMINAL,
    JobManager,
    compute_run_id,
    receipt_canonical_sha256,
)
from krellbot.application.comparison_history import _costs as costs_of_receipt
from krellbot.application.research import holdout_lock_key
from krellbot.application.strategy import StrategyDraftService
from krellbot.backtest.receipt import pack_sha256
from krellbot.research.holdout import HoldoutOverlap, assert_disjoint
from krellbot.research.holdout_locks import HoldoutLockKey, read_holdout_locks
from krellbot.strategy_ir.v1 import strip_editor

SCHEMA_VERSION = "1"
MAX_COLUMNS = 8
MAX_LEFT_OUT = 32
MAX_DIFFERENCES = 3
MAX_PATH_CHARS = 64
MAX_VALUE_CHARS = 64

# Why a revision has no column, and why a result cannot be compared at all.
NOT_A_BACKTEST = "not_a_backtest"
NOT_FINISHED = "not_finished"
NOT_SUCCEEDED = "not_succeeded"
NOT_A_SAVED_REVISION = "not_a_saved_revision"
CONFIRMATION_RUN = "confirmation_run"
OTHER_MARKET = "other_market"
OTHER_DATASET = "other_dataset"
OTHER_WINDOW = "other_window"
OTHER_COSTS = "other_costs"
OTHER_ENGINE = "other_engine"
OTHER_BARS = "other_bars"
OTHER_STARTING_CASH = "other_starting_cash"
REVISION_UNVERIFIED = "revision_unverified"
RUN_UNVERIFIED = "run_unverified"
COSTS_UNAVAILABLE = "costs_unavailable"
COSTS_UNVERIFIED = "costs_unverified"
HOLDOUT_OVERLAP = "holdout_overlap"
HOLDOUT_LOCKS_UNREADABLE = "holdout_locks_unreadable"
NOT_CHECKED = "not_checked"

# The run inputs every column shares, beside the pack, by the reason a difference gives.
_SHARED_INPUTS = (
    (OTHER_MARKET, ("venue", "pair", "tf")),
    (OTHER_DATASET, ("data_manifest_sha256",)),
    (OTHER_WINDOW, ("from_ms", "to_ms", "holdout_from_ms", "holdout_to_ms")),
    (OTHER_COSTS, ("fee_bps", "slippage_bps", "slippage_mult")),
    (OTHER_ENGINE, ("engine_version",)),
)
_PERCENTS = ("total_return_pct", "max_drawdown_pct", "exposure_pct")
_REVISION_ID = re.compile(r"[0-9a-f]{64}")
# A field one pack has and the other has not.
_ABSENT = object()
_SCALARS = (str, int, float, bool, type(None))


class _Refused(Exception):
    """The whole comparison is refused: nothing about any run is answered."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class _Checked(NamedTuple):
    """A run every check passed: its column, and what the comparison still needs of it."""

    column: dict
    starting_cash: str
    lock_key: HoldoutLockKey | None
    pack: dict


def _decimal_text(value: object) -> str | None:
    """A number a receipt states, as exact decimal text (its shortest digits, no exponent), or ``None``."""
    if type(value) not in (int, float) or not math.isfinite(value):
        return None
    return format(Decimal(repr(value)), "f")


def _scored_window(trace: object) -> tuple[int, int] | None:
    """The first and last bar time of a stored decision trace: the bars the run scored."""
    if type(trace) is not list:
        return None
    try:
        first, last = trace[0]["bar_ts"], trace[-1]["bar_ts"]
    except (TypeError, KeyError, IndexError):
        return None
    return (first, last) if type(first) is int and type(last) is int else None


def _same_bars(trace: object, anchor: list) -> bool:
    """Whether a stored trace has the anchor's bar times, bar for bar. Neither trace is copied."""
    if trace is anchor:
        return True
    if type(trace) is not list or len(trace) != len(anchor):
        return False
    try:
        return all(bar["bar_ts"] == mark["bar_ts"] for bar, mark in zip(trace, anchor))
    except (TypeError, KeyError):
        return False


def _is_confirmation(run: dict) -> bool:
    request = run.get("request")
    return "holdout_reveal" in run or (isinstance(request, dict) and request.get("confirmation") is True)


def _difference(row: dict, anchor: dict) -> str | None:
    """Why ``row`` cannot sit beside ``anchor`` from its state and run inputs alone, or ``None``."""
    if row["state"] not in JOB_STATES_TERMINAL:
        return NOT_FINISHED
    if row["state"] != JOB_STATE_SUCCEEDED:
        return NOT_SUCCEEDED
    run = row["run"]
    if _is_confirmation(run):
        return CONFIRMATION_RUN
    inputs, shared = run.get("inputs"), anchor["run"]["inputs"]
    if row["receipt"] is None or not isinstance(inputs, dict):
        # A succeeded run with no stored receipt, or a record with no inputs, cannot be checked.
        return RUN_UNVERIFIED
    for reason, keys in _SHARED_INPUTS:
        if any(inputs.get(key) != shared[key] for key in keys):
            return reason
    return None


def _locks(home: Path) -> dict:
    """The holdout locks as they stand now. Any refusal to read them hides every run."""
    try:
        return read_holdout_locks(home)
    except Exception as exc:
        raise _Refused(HOLDOUT_LOCKS_UNREADABLE) from exc


def _covered(locks: dict, key: HoldoutLockKey | None, window: tuple[int, int]) -> bool:
    """Whether ``key``'s lock covers a bar of ``window``, as ``check_holdout_lock`` decides for a development run."""
    lock = locks.get(key) if key is not None else None
    if lock is None:
        return False
    try:
        assert_disjoint(window[0], window[1], lock.holdout_from_ms, lock.holdout_to_ms)
    except HoldoutOverlap:
        return True
    return False


def _checked(home: Path, jobs: JobManager, service: StrategyDraftService, row: dict, window: tuple[int, int]):
    """``(_Checked, None, False)`` for a run every check passes, else ``(None, reason, shared)``.

    ``shared`` is true when every run of the revision on these conditions
    fails the same way: its saved revision is gone, changed or another
    strategy's, or a holdout lock covers the bars, which have the same pack,
    market and window for all of them. Raises ``_Refused`` when the holdout
    locks cannot be read: then no run may be shown.
    """
    run, receipt = row["run"], row["receipt"]
    try:
        inputs = run["inputs"]
        bound = (
            compute_run_id(**inputs) == run["run_id"]
            and receipt_canonical_sha256(receipt) == run["receipt_canonical_sha256"]
            # The run inputs a receipt states itself must be the record's.
            and all(receipt[name] == inputs[name] for name in _RECEIPT_RUN_INPUT_KEYS if name in receipt)
        )
        metrics = receipt["metrics"]
        figures = {name: _decimal_text(metrics[name]) for name in _PERCENTS}
        trades = metrics["trade_count"]
    except (TypeError, ValueError, KeyError, RecursionError, ArithmeticError):
        bound = False
    if not bound or None in figures.values() or type(trades) is not int or trades < 0:
        return None, RUN_UNVERIFIED, False
    # The run id checks out, so ``inputs`` holds all 13 inputs, each of its own type.
    saved = service.saved_revision(row["revision_id"])
    try:
        pack = strip_editor(saved[0]) if saved is not None else None
        # Every run listed names the open result's strategy (JobManager.revision_runs): this turns on the pack alone.
        ours = pack is not None and pack.get("id") == run["request"]["strategy_id"]
        digest = pack_sha256(pack) if ours else None
    except (TypeError, ValueError, KeyError, RecursionError):
        digest = None
    if digest is None:
        # Gone, changed or another strategy's: no run of this revision can be checked against it.
        return None, REVISION_UNVERIFIED, True
    if digest != inputs["pack_sha256"]:
        # This run scored other bytes than the revision its record names: another run of it may not have.
        return None, REVISION_UNVERIFIED, False
    key = holdout_lock_key(pack, venue=inputs["venue"], pair=inputs["pair"], timeframe=inputs["tf"])
    if _covered(_locks(home), key, window):
        return None, HOLDOUT_OVERLAP, True
    costs = jobs.costs_side_car(row["job_id"])
    if costs is None:
        return None, COSTS_UNAVAILABLE, False
    # Only a costs side-car that names this run's receipt states its starting cash, as comparison history reads it.
    cash, _legs = costs_of_receipt(costs, run["receipt_canonical_sha256"])
    if cash is None:
        return None, COSTS_UNVERIFIED, False
    column = {
        "job_id": row["job_id"],
        "revision_id": row["revision_id"],
        "saved_at": saved[1],
        "run_id": run["run_id"],
        "receipt_canonical_sha256": run["receipt_canonical_sha256"],
        **figures,
        "trade_count": trades,
    }
    return _Checked(column, cash, key, pack), None, False


def _same(mine: object, theirs: object) -> bool:
    """Whether two pack values are the same JSON value: ``1`` and ``1.0``, or ``1`` and ``true``, are not."""
    return (
        isinstance(mine, _SCALARS)
        and isinstance(theirs, _SCALARS)
        and json.dumps(mine, ensure_ascii=False) == json.dumps(theirs, ensure_ascii=False)
    )


def _servable(text: str, limit: int) -> bool:
    """Whether ``text`` fits in ``limit`` characters and can be served as UTF-8: a lone surrogate cannot."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return len(text) <= limit


def _value_text(value: object) -> str | None:
    """A pack value as exact JSON text when it can be served in ``MAX_VALUE_CHARS``, else ``None``."""
    try:
        text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    except (ValueError, RecursionError):
        return None
    return text if _servable(text, MAX_VALUE_CHARS) else None


def _listed(path: str, value: object, this_result: object) -> dict:
    """One difference: its path, and its two values when both fit, each ``None`` where its pack lacks the field."""
    entry: dict = {"path": path}
    texts = [None if item is _ABSENT else _value_text(item) for item in (value, this_result)]
    if all(item is _ABSENT or text is not None for item, text in zip((value, this_result), texts)):
        entry["value"], entry["this_result"] = texts
    return entry


def _differences(this_result: dict, other: dict) -> tuple[list[dict], int]:
    """Where ``other`` differs from the open result's pack, and how many more differences are not listed.

    Walks both packs as Strategies' revision compare does
    (``diffRevisionPacks``): object keys in sorted order joined by ``.``,
    list items by ``[index]``, and a field only one pack has as one
    difference. At most ``MAX_DIFFERENCES`` are listed; one whose path is
    longer than ``MAX_PATH_CHARS``, or cannot be served as text, is counted,
    never cut. No recursion, so any depth a saved pack can have is walked.
    """
    listed: list[dict] = []
    found = 0
    stack: list[tuple[str, object, object]] = [("", this_result, other)]
    while stack:
        path, mine, theirs = stack.pop()
        if isinstance(mine, dict) and isinstance(theirs, dict):
            # Pushed in reverse, so the keys come off the stack in sorted order.
            for key in sorted(mine.keys() | theirs.keys(), reverse=True):
                child = f"{path}.{key}" if path else key
                stack.append((child, mine.get(key, _ABSENT), theirs.get(key, _ABSENT)))
        elif isinstance(mine, list) and isinstance(theirs, list):
            for index in reversed(range(max(len(mine), len(theirs)))):
                stack.append(
                    (
                        f"{path}[{index}]",
                        mine[index] if index < len(mine) else _ABSENT,
                        theirs[index] if index < len(theirs) else _ABSENT,
                    )
                )
        elif not _same(mine, theirs):
            found += 1
            if len(listed) < MAX_DIFFERENCES and _servable(path, MAX_PATH_CHARS):
                listed.append(_listed(path, theirs, mine))
    return listed, found - len(listed)


def compare(home: Path, jobs: JobManager, job_id: str) -> tuple[dict | None, str | None]:
    """``(comparison, None)`` for a result that can be compared, else ``(None, reason)``.

    ``job_id`` names a known job. Reads in this thread and blocks on the
    disk: the API runs it in a worker, one comparison at a time.
    """
    snap = jobs.get(job_id)
    if snap is None or snap.kind != JOB_KIND_RESEARCH_BACKTEST:
        return None, NOT_A_BACKTEST
    if snap.state not in JOB_STATES_TERMINAL:
        return None, NOT_FINISHED
    if snap.state != JOB_STATE_SUCCEEDED:
        return None, NOT_SUCCEEDED
    run, rows = jobs.revision_runs(job_id)
    request = run.get("request") if run is not None else None
    if not isinstance(request, dict):
        return None, RUN_UNVERIFIED
    strategy_id, revision_id = request.get("strategy_id"), request.get("revision_id")
    if not isinstance(strategy_id, str) or not strategy_id or not isinstance(revision_id, str) or not revision_id:
        return None, NOT_A_SAVED_REVISION
    if _is_confirmation(run):
        return None, CONFIRMATION_RUN
    anchor = next((row for row in rows if row["job_id"] == job_id), None)
    window = _scored_window(anchor["trace"]) if anchor is not None else None
    if (
        anchor is None
        or anchor["receipt"] is None
        or window is None
        or not isinstance(anchor["run"].get("inputs"), dict)
    ):
        return None, RUN_UNVERIFIED
    service = StrategyDraftService(home=home)
    try:
        first, reason, _shared = _checked(home, jobs, service, anchor, window)
        if first is None:
            return None, reason
        cash = Decimal(first.starting_cash)
        passed, left, seen = [first], {}, {}
        placed, checks = {revision_id}, 1
        for position, row in enumerate(rows):
            revision = row["revision_id"]
            if revision in placed:
                continue
            if row["run"] is None and (
                _REVISION_ID.fullmatch(revision) is None or service.strategy_id_of(revision) != strategy_id
            ):
                continue
            # Left-out revisions are listed newest first, by where their newest run comes.
            seen.setdefault(revision, position)
            reason = _difference(row, anchor)
            if reason is None and checks >= MAX_COLUMNS:
                # A run past the cap might have passed: its revision is listed as not checked, by this run.
                placed.add(revision)
                left[revision] = (row["job_id"], NOT_CHECKED)
                continue
            if reason is None:
                # Comparing bar times is a pass over a whole trace: it counts as a check.
                checks += 1
                if not _same_bars(row["trace"], anchor["trace"]):
                    reason = OTHER_BARS
            if reason is not None:
                # The newest run's reason stands unless an older run of the revision gets a column.
                left.setdefault(revision, (row["job_id"], reason))
                continue
            checked, reason, shared = _checked(home, jobs, service, row, window)
            if checked is not None and Decimal(checked.starting_cash) != cash:
                checked, reason = None, OTHER_STARTING_CASH
            if checked is None and not shared:
                # As above: an older run of the revision on these conditions may still pass every check.
                left.setdefault(revision, (row["job_id"], reason))
                continue
            placed.add(revision)
            if checked is None:
                # Every run of it on these conditions fails this way, so none of them spends another check.
                left[revision] = (row["job_id"], reason)
            else:
                left.pop(revision, None)
                passed.append(checked)
        # Once more after the last column: a lock taken while the columns were read hides what it covers.
        locks = _locks(home)
        if _covered(locks, first.lock_key, window):
            return None, HOLDOUT_OVERLAP
        shown = [first]
        for checked in passed[1:]:
            if _covered(locks, checked.lock_key, window):
                left[checked.column["revision_id"]] = (checked.column["job_id"], HOLDOUT_OVERLAP)
            else:
                shown.append(checked)
    except _Refused as refused:
        return None, refused.reason
    columns = []
    for checked in shown:
        differences, more = ([], 0) if checked is first else _differences(first.pack, checked.pack)
        columns.append({**checked.column, "differences": differences, "differences_unlisted": more})
    conditions = {key: anchor["run"]["inputs"][key] for _reason, keys in _SHARED_INPUTS for key in keys}
    conditions["slippage_mult"] = _decimal_text(conditions["slippage_mult"])
    conditions.update(
        first_bar_ms=window[0],
        last_bar_ms=window[1],
        bar_count=len(anchor["trace"]),
        starting_cash=first.starting_cash,
    )
    listed = [
        {"revision_id": rev, "job_id": job, "reason": why}
        for rev, (job, why) in sorted(left.items(), key=lambda item: seen[item[0]])
    ]
    return {
        "schema_version": SCHEMA_VERSION,
        "job_id": job_id,
        "basis": "backtest",
        "strategy_id": strategy_id,
        "conditions": conditions,
        "columns": columns,
        "left_out": listed[:MAX_LEFT_OUT],
        "unlisted": max(len(listed) - MAX_LEFT_OUT, 0),
    }, None
