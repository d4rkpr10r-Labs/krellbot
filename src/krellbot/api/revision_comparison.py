"""Saved revisions of one strategy side by side, run on the same conditions (V-09, ADR 0809).

``compare`` reads only what finished research.backtest jobs stored (their
run records, receipts, decision traces and per-bar equity files, ADR 0814)
and the saved revisions they ran. It never starts a run and never writes.

The result the comparison is asked for sets the conditions: its market and
timeframe, dataset bytes, window and holdout bounds, costs, engine, bar
times and starting cash. Every other saved revision of its strategy with a
run on exactly those conditions gets one column, from its newest such run;
every other revision is left out with a reason. A column is shown only when
the saved revision's bytes still hash to its id and are the pack the run
scored, no holdout lock covers a bar it scored, its run record still hashes
to its run id and names its receipt, the receipt states the record's
inputs, and its per-bar equity file is sealed and bound to the run. A
confirmation run is never a column. Columns follow the order the runs were
made, newest first after the open result: nothing is ranked, and these are
backtest figures, not market performance.

The open result and at most ``MAX_COLUMNS - 1`` other runs are checked,
newest first: each check compares the run's bar times with the open
result's, then reads one saved revision and one equity file. Any further
revision run on the same inputs is left out unchecked. At most
``MAX_LEFT_OUT`` left-out revisions are listed, and ``unlisted`` counts the
rest.
"""

from __future__ import annotations

import math
import re
from decimal import Decimal
from pathlib import Path

from krellbot.api.jobs import (
    JOB_ERROR_EQUITY_UNREADABLE,
    JOB_KIND_RESEARCH_BACKTEST,
    JOB_STATE_SUCCEEDED,
    JOB_STATES_TERMINAL,
    JobManager,
    compute_run_id,
    receipt_canonical_sha256,
)
from krellbot.application.research import holdout_lock_key
from krellbot.application.strategy import StrategyDraftService
from krellbot.backtest.receipt import pack_sha256
from krellbot.research.holdout_locks import LockedHoldoutOverlap, check_holdout_lock
from krellbot.strategy_ir.v1 import strip_editor

SCHEMA_VERSION = "1"
MAX_COLUMNS = 8
MAX_LEFT_OUT = 32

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
EQUITY_UNAVAILABLE = "equity_unavailable"
EQUITY_UNREADABLE = "equity_unreadable"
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
# The run inputs a receipt states itself (``jobs._RECEIPT_RUN_INPUT_KEYS``).
_RECEIPT_INPUTS = (
    "pack_sha256",
    "data_manifest_sha256",
    "engine_version",
    "fee_bps",
    "slippage_bps",
    "slippage_mult",
    "venue",
    "pair",
    "tf",
)
_PERCENTS = ("total_return_pct", "max_drawdown_pct", "exposure_pct")
_REVISION_ID = re.compile(r"[0-9a-f]{64}")


class _Refused(Exception):
    """The whole comparison is refused: nothing about any run is answered."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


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
    if row["state"] != JOB_STATE_SUCCEEDED or row["receipt"] is None:
        return NOT_SUCCEEDED
    run = row["run"]
    if _is_confirmation(run):
        return CONFIRMATION_RUN
    inputs, shared = run.get("inputs"), anchor["run"]["inputs"]
    if not isinstance(inputs, dict):
        return RUN_UNVERIFIED
    for reason, keys in _SHARED_INPUTS:
        if any(inputs.get(key) != shared[key] for key in keys):
            return reason
    return None


def _checked(home: Path, jobs: JobManager, service: StrategyDraftService, row: dict, window: tuple[int, int]):
    """``(column, None)`` for a run every check passes, else ``(None, reason)``.

    The column's ``starting_cash``, ``first_bar_ms``, ``last_bar_ms`` and
    ``bar_count`` come from its sealed per-bar equity file; the caller
    compares and drops them. Raises ``_Refused`` when the holdout locks
    cannot be read: then no run may be shown.
    """
    run, receipt = row["run"], row["receipt"]
    try:
        inputs = run["inputs"]
        bound = (
            compute_run_id(**inputs) == run["run_id"]
            and receipt_canonical_sha256(receipt) == run["receipt_canonical_sha256"]
            and all(receipt[name] == inputs[name] for name in _RECEIPT_INPUTS if name in receipt)
        )
        metrics = receipt["metrics"]
        figures = {name: _decimal_text(metrics[name]) for name in _PERCENTS}
        trades = metrics["trade_count"]
    except (TypeError, ValueError, KeyError, RecursionError, ArithmeticError):
        bound = False
    if not bound or None in figures.values() or type(trades) is not int or trades < 0:
        return None, RUN_UNVERIFIED
    # The run id checks out, so ``inputs`` holds all 13 inputs, each of its own type.
    pack = service.saved_pack(row["revision_id"])
    try:
        saved = (
            pack is not None
            and pack.get("id") == run["request"]["strategy_id"]
            and pack_sha256(strip_editor(pack)) == inputs["pack_sha256"]
        )
    except (TypeError, ValueError, KeyError, RecursionError):
        saved = False
    if not saved:
        return None, REVISION_UNVERIFIED
    key = holdout_lock_key(pack, venue=inputs["venue"], pair=inputs["pair"], timeframe=inputs["tf"])
    if key is not None:
        try:
            check_holdout_lock(
                home, key, declared=None, scored_from_ms=window[0], scored_to_ms=window[1], confirmation=False
            )
        except LockedHoldoutOverlap:
            return None, HOLDOUT_OVERLAP
        except Exception as exc:
            # Any other refusal of the locks hides every run.
            raise _Refused(HOLDOUT_LOCKS_UNREADABLE) from exc
    series, code = jobs.equity_for(row["job_id"])
    if series is None:
        return None, EQUITY_UNREADABLE if code == JOB_ERROR_EQUITY_UNREADABLE else EQUITY_UNAVAILABLE
    marks = series["rows"]
    column = {
        "job_id": row["job_id"],
        "revision_id": row["revision_id"],
        "run_id": run["run_id"],
        "receipt_canonical_sha256": run["receipt_canonical_sha256"],
        "final_equity": marks[-1][1],
        **figures,
        "trade_count": trades,
        "starting_cash": marks[0][1],
        "first_bar_ms": marks[0][0],
        "last_bar_ms": marks[-1][0],
        "bar_count": len(marks),
    }
    return column, None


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
    record = jobs.run_for(job_id)
    run = record["run"] if record is not None else None
    if not isinstance(run, dict) or not isinstance(run.get("request"), dict):
        return None, RUN_UNVERIFIED
    strategy_id, revision_id = run["request"].get("strategy_id"), run["request"].get("revision_id")
    if not isinstance(strategy_id, str) or not strategy_id or not isinstance(revision_id, str) or not revision_id:
        return None, NOT_A_SAVED_REVISION
    if _is_confirmation(run):
        return None, CONFIRMATION_RUN
    rows = jobs.revision_runs(strategy_id)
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
        first, reason = _checked(home, jobs, service, anchor, window)
        if first is None:
            return None, reason
        cash = Decimal(first["starting_cash"])
        columns, left = [first], {}
        placed, checked = {revision_id}, 1
        for row in rows:
            revision = row["revision_id"]
            if revision in placed:
                continue
            if row["run"] is None and (
                _REVISION_ID.fullmatch(revision) is None or service.strategy_id_of(revision) != strategy_id
            ):
                continue
            reason = _difference(row, anchor)
            if reason is None and checked >= MAX_COLUMNS:
                placed.add(revision)
                left[revision] = (row["job_id"], NOT_CHECKED)
                continue
            if reason is None:
                # Comparing bar times is a pass over a whole trace: it counts as a check.
                checked += 1
                if not _same_bars(row["trace"], anchor["trace"]):
                    reason = OTHER_BARS
            if reason is not None:
                # The newest run's reason stands unless an older run of the revision matches.
                left.setdefault(revision, (row["job_id"], reason))
                continue
            column, reason = _checked(home, jobs, service, row, window)
            if column is not None and Decimal(column["starting_cash"]) != cash:
                # Starting cash is one of the conditions: an older run of the revision may still match.
                left.setdefault(revision, (row["job_id"], OTHER_STARTING_CASH))
                continue
            placed.add(revision)
            if column is None:
                left[revision] = (row["job_id"], reason)
            else:
                left.pop(revision, None)
                columns.append(column)
    except _Refused as refused:
        return None, refused.reason
    conditions = {key: anchor["run"]["inputs"][key] for _reason, keys in _SHARED_INPUTS for key in keys}
    conditions["slippage_mult"] = _decimal_text(conditions["slippage_mult"])
    for key in ("first_bar_ms", "last_bar_ms", "bar_count", "starting_cash"):
        conditions[key] = first[key]
    for column in columns:
        for key in ("starting_cash", "first_bar_ms", "last_bar_ms", "bar_count"):
            del column[key]
    listed = [{"revision_id": rev, "job_id": job, "reason": why} for rev, (job, why) in left.items()]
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
